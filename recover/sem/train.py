"""SEM training pipeline on Apple silicon (MLX LoRA; no CUDA GPU needed). Free: no API calls.

    python -m recover.sem.train sft-data --name sft_abstain --target abstain        # write chat JSONL from dataset v2
    python -m recover.sem.train sft --name sft_abstain --iters 1000                  # LoRA fine-tune on those targets
    python -m recover.sem.train rft --name sem --init sft_abstain --rounds 3         # SEM: execution-reward training
    python -m recover.sem.train rft --name sem_noabst --init sft_gold --no-abstain   # ablation: no in-program abstain

Targets: `gold` (reads the hidden coin flip behind undetermined statements: a guesser's target) and `abstain`
(determined constraints plus abstain rules on undetermined parts). The shared requirement-event rule is never part of a
target; it is added to every program at execution (systems.REQ_RULE), as for every baseline.

SEM (rft) is expert iteration with an execution reward: for each round, sample K programs per training conversation
from the current adapter (batched), execute them on that conversation's `reward` events (labels are free), score each
with the same per-event cost the evaluation uses (failures, silent re-solve failures, LLM calls) plus a dual-updated
penalty on false approvals, keep the best program per conversation if it beats always-retrieve, and continue LoRA from
the previous adapter. `sel` and `eval` events are never used here.

Runs live in data/sem/runs/<name>/ (git-ignored): data/, adapters/, rounds/, run.json. All steps are resumable.
"""
import argparse
import json
import random
import re
import subprocess
import sys
import time

from recover import config
from recover.sem import catalog, costmodel, dataset, dsl, solver, systems
from recover.sem.calibrate import B, V

RUNS = config.DATA_DIR / "sem" / "runs"
DEFAULT_MODEL = "mlx-community/Qwen2.5-Coder-1.5B-Instruct-4bit"   # main; 3B for confirmation
MLX_LM_VERSION = "0.32.2"
PRIOR = None


def _prior():
    global PRIOR
    PRIOR = PRIOR or costmodel.priors()
    return PRIOR


# -- compact prompt and target ----------------------------------------------------------------------------------------

HEAD = ('Write the JSON program for this booking: the HARD constraints that must stay true after any change, and '
        'abstain rules for events you cannot judge. Output only {"constraints":[EXPR,...],"abstain":[EVENT,...]}.\n'
        'EXPR ops: const time nights n_travelers attr booked + - * / min max <= < >= > == != and or not implies '
        'contains; flight attrs and booked name the traveler, e.g. ["attr","flight","arr","Ana"]. '
        'EVENT ops: event_kind event_touches event_on_booked. Preferences are not constraints; for '
        '"ideally X but Y works" the limit is Y.')


def catalog_line(ex):
    if ex["domain"] == "calendar":
        return ('Catalog: meeting(day,start,end); busy table rows (person,day,start,end); '
                'op ["no_overlap","busy","person",NAME] = the meeting avoids that person\'s busy rows.')
    cat = catalog.catalog(ex.get("catalog_side", "train"))
    part = {"flights": "flight", "hotels": "hotel", "restaurants": "dinner"}
    return "Catalog: " + "; ".join(f"{part[t]}({','.join(cols)})" for t, cols in cat.items())


def compact_prompt(ex):
    s = ex["spec"]
    conv = "\n".join(f"[{m['session']}] {m['speaker']}: {m['text']}" for m in ex["conversation"])
    return (f"{HEAD}\n{catalog_line(ex)}\nTrip: travelers {', '.join(s['travelers'])}; parts {', '.join(s['parts'])}; "
            f"nights {s['nights']}.\nConversation:\n{conv}\nProgram:")


def target_text(program, abstain=True):
    rules = [a["when"] for a in program.get("abstain", []) if a.get("id") != systems.REQ_RULE["id"]] if abstain else []
    return json.dumps({"constraints": [c["expr"] for c in program["constraints"]], "abstain": rules},
                      separators=(",", ":"))


def parse(text, ex, abstain=True):
    """Program from model output: each constraint and rule is type-checked on its own; invalid ones are dropped (and
    counted). The shared requirement-event rule is added. Returns (program or None, n_dropped)."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None, -1
    try:
        raw = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None, -1
    if not isinstance(raw, dict):
        return None, -1
    cons, rules, dropped = [], [], 0
    for i, c in enumerate(raw.get("constraints") or []):
        expr = c.get("expr") if isinstance(c, dict) else c
        try:
            if dsl.typecheck(expr, "world") not in ("bool", "any"):
                raise dsl.DSLError("not boolean")
            cons.append({"id": f"g{i}", "req": None, "expr": expr})
        except (dsl.DSLError, TypeError, AttributeError, KeyError, IndexError):
            dropped += 1
    for i, a in enumerate((raw.get("abstain") or []) if abstain else []):
        when = a.get("when") if isinstance(a, dict) else a
        try:
            dsl.typecheck(when, "event")
            rules.append({"id": f"a{i}", "when": when})
        except (dsl.DSLError, TypeError, AttributeError, KeyError, IndexError):
            dropped += 1
    if not cons:
        return None, dropped
    s = ex["spec"]
    prog = {"travelers": s["travelers"], "parts": s["parts"], "nights": s["nights"], "requirements": [],
            "constraints": cons[:dsl.MAX_CONSTRAINTS], "abstain": [systems.REQ_RULE, *rules][:dsl.MAX_ABSTAIN]}
    return dsl.validate(prog), dropped


# -- execution reward -------------------------------------------------------------------------------------------------

def context(ex, set_name):
    """(tables, worlds, events, labels) for one example's event set; cached on the example."""
    key = f"_ctx_{set_name}"
    if key not in ex:
        tables = dataset.tables_for(ex)
        evs = ex["events"].get(set_name, [])
        ex[key] = (tables, [dataset.world_after(ex, tables, e["event"]) for e in evs], [e["event"] for e in evs],
                   [e["y"] for e in evs])
    return ex[key]


def repair(ex, program, tables, event):
    """(status, changed) of the program-side re-solve after the event (the hidden checker decides validity)."""
    from recover.sem import checker
    world = dataset.world_after(ex, tables, event)
    plan = solver.solve(program, world["tables"])
    if plan is None:
        return costmodel.REPAIR_NONE, 0
    if ex["domain"] == "travel":
        s2, t2 = __import__("recover.sem.events", fromlist=["apply_event"]).apply_event(ex["spec"], tables, event)
        ok = checker.check(plan, s2, t2)["valid"]
    else:                                   # external / calendar: the gold program is the checker
        ok = dsl.verdict(dict(ex["gold_program"], abstain=[]), dict(world, plan=plan)) == V
    return (costmodel.REPAIR_VALID if ok else costmodel.REPAIR_INVALID), int(plan != ex["spec"]["plan"])


def program_cost(ex, program, set_name="reward", lam_fa=0.0):
    """Mean per-event total cost (in units of c0) of a program on an event set, plus a penalty on false approvals.
    None program = compile failure = abstain on everything (retrieve)."""
    p = _prior()
    tables, worlds, evs, ys = context(ex, set_name)
    total, fa = 0.0, 0
    for w, e, y in zip(worlds, evs, ys):
        d = dsl.verdict(program, w, e) if program is not None else -1
        rep = repair(ex, program, tables, e) if d == B else (costmodel.REPAIR_NONE, 0)
        total += costmodel.event_cost(d, y, rep, p, "fail_on_broken")[3]
        fa += int(d == V and y == 0)
    n = max(len(evs), 1)
    return total / n / p["c0"] + lam_fa * fa / n, fa / n


# -- data, SFT and RFT ------------------------------------------------------------------------------------------------

def run_dir(name):
    d = RUNS / name
    (d / "data").mkdir(parents=True, exist_ok=True)
    return d


def _examples(split, domains, small):
    rows = dataset.load_split(split, small)
    return [r for r in rows if r["domain"] in domains]


def cmd_sft_data(a):
    d = run_dir(a.name)
    domains = {"travel"} | ({"calendar"} if a.with_calendar else set())
    splits = {"train": ["train"] + (["cal_train"] if a.with_calendar else []),
              "valid": ["dev"] + (["cal_dev"] if a.with_calendar else [])}
    for out, names in splits.items():
        rows = []
        for sp in names:
            for ex in _examples(sp, domains | {"calendar"}, a.small):
                prog = ex["abstain_program"] if a.target == "abstain" else ex["gold_program"]
                rows.append({"messages": [{"role": "user", "content": compact_prompt(ex)},
                                          {"role": "assistant", "content": target_text(prog, a.target == "abstain")}]})
        random.Random(0).shuffle(rows)
        if out == "valid":
            rows = rows[:100]
        (d / "data" / f"{out}.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n")
        print(out, len(rows))
    _save_meta(d, {"sft_data": vars(a)})


def _save_meta(d, upd):
    p = d / "run.json"
    meta = json.loads(p.read_text()) if p.exists() else {}
    meta.update(upd)
    p.write_text(json.dumps(meta, indent=1, default=str))


def lora(model, data_dir, adapter_dir, iters, lr, batch=4, layers=16, resume=None, seq=1024, save_every=100):
    cmd = [sys.executable, "-m", "mlx_lm", "lora", "--model", model, "--train", "--data", str(data_dir),
           "--mask-prompt", "--iters", str(iters), "--batch-size", str(batch), "--num-layers", str(layers),
           "--learning-rate", str(lr), "--max-seq-length", str(seq), "--grad-checkpoint",
           "--steps-per-report", "10", "--steps-per-eval", str(max(50, iters // 4)), "--val-batches", "10",
           "--save-every", str(save_every), "--adapter-path", str(adapter_dir)]
    if resume:
        cmd += ["--resume-adapter-file", str(resume)]
    t0 = time.time()
    log_path = adapter_dir.parent / f"{adapter_dir.name}.log"
    with open(log_path, "w") as log:
        rc = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT).returncode
    return {"returncode": rc, "seconds": round(time.time() - t0, 1), "log": str(log_path), "cmd": cmd}


def cmd_sft(a):
    d = run_dir(a.name)
    adapters = d / "adapters"
    resume = adapters / "adapters.safetensors" if a.resume and (adapters / "adapters.safetensors").exists() else None
    info = lora(a.model, d / "data", adapters, a.iters, a.lr, a.batch, a.layers, resume)
    _save_meta(d, {"model": a.model, "sft": {**vars(a), **info}})
    print(json.dumps(info))


def sample_programs(model_id, adapter, prompts, k, temp, batch=8, max_tokens=400):
    """k samples per prompt with MLX batched generation; returns list of k-lists of texts."""
    from mlx_lm import batch_generate, load
    from mlx_lm.sample_utils import make_sampler
    model, tok = load(model_id, adapter_path=str(adapter) if adapter else None)
    flat = [p for p in prompts for _ in range(k)]
    toks = [tok.apply_chat_template([{"role": "user", "content": p}], add_generation_prompt=True) for p in flat]
    texts = []
    for i in range(0, len(toks), batch):
        texts += batch_generate(model, tok, toks[i:i + batch], max_tokens=max_tokens,
                                sampler=make_sampler(temp=temp)).texts
    return [texts[i * k:(i + 1) * k] for i in range(len(prompts))]


def cmd_rft(a):
    d = run_dir(a.name)
    init = RUNS / a.init / "adapters" / "adapters.safetensors"
    if not init.exists():
        raise SystemExit(f"no SFT adapter at {init}; run `sft --name {a.init}` first")
    train = _examples("train", {"travel"}, a.small)
    rng = random.Random(a.seed)
    rng.shuffle(train)
    lam = a.lam
    state = json.loads((d / "rft_state.json").read_text()) if (d / "rft_state.json").exists() else {"round": 0}
    adapter = RUNS / a.name / f"round{state['round']}" / "adapters.safetensors" if state["round"] else init
    for r in range(state["round"] + 1, a.rounds + 1):
        batch = train[((r - 1) * a.n_conv) % len(train):][:a.n_conv] or train[:a.n_conv]
        t0 = time.time()
        samples = sample_programs(a.model, adapter.parent, [compact_prompt(ex) for ex in batch], a.k, a.temp)
        keep, stats = [], {"fa": [], "cost": [], "usable": 0, "kept": 0}
        for ex, texts in zip(batch, samples):
            base, _ = program_cost(ex, None)              # always-retrieve on these events
            scored = []
            for t in texts:
                prog, _ = parse(t, ex, abstain=not a.no_abstain)
                if prog is None:
                    continue
                stats["usable"] += 1
                c, fa = program_cost(ex, prog, "reward", lam)
                scored.append((c, fa, prog))
            if not scored:
                continue
            c, fa, prog = min(scored, key=lambda x: x[0])
            stats["fa"].append(fa)
            stats["cost"].append(c)
            if c < base:
                keep.append({"messages": [{"role": "user", "content": compact_prompt(ex)},
                                          {"role": "assistant", "content": target_text(prog, not a.no_abstain)}]})
        stats["kept"] = len(keep)
        rdir = d / f"round{r}"
        (rdir / "data").mkdir(parents=True, exist_ok=True)
        bs = max(1, min(4, len(keep)))
        valid = (keep * 20)[:max(bs, min(20, len(keep)))]
        (rdir / "data" / "train.jsonl").write_text("\n".join(json.dumps(x) for x in keep) + "\n")
        (rdir / "data" / "valid.jsonl").write_text("\n".join(json.dumps(x) for x in valid) + "\n")
        info = {"returncode": None}
        if keep:
            info = lora(a.model, rdir / "data", rdir, max(10, len(keep) * a.epochs // bs), a.lr, bs, a.layers,
                        resume=adapter)
            if info["returncode"] == 0 and (rdir / "adapters.safetensors").exists():
                adapter = rdir / "adapters.safetensors"          # advance only after a successful update
        fa_rate = sum(stats["fa"]) / max(len(stats["fa"]), 1)
        lam = max(0.0, lam + a.dual_step * (fa_rate - a.delta))     # dual ascent toward FA <= delta
        rec = {"round": r, "seconds": round(time.time() - t0, 1), "conversations": len(batch), "k": a.k,
               "usable_programs": stats["usable"], "kept": stats["kept"], "best_fa_rate": fa_rate,
               "mean_best_cost_c0": sum(stats["cost"]) / max(len(stats["cost"]), 1), "lambda_next": lam,
               "lora": {k: v for k, v in info.items() if k != "cmd"}}
        with open(d / "rounds.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")
        (d / "rft_state.json").write_text(json.dumps({"round": r, "lambda": lam}))
        print(json.dumps(rec), flush=True)
    _save_meta(d, {"model": a.model, "rft": vars(a), "final_adapter": str(adapter)})


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.train")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sft-data")
    s.add_argument("--name", required=True)
    s.add_argument("--target", choices=("gold", "abstain"), required=True)
    s.add_argument("--with-calendar", action="store_true")
    s.add_argument("--small", action="store_true")
    s.set_defaults(fn=cmd_sft_data)
    f = sub.add_parser("sft")
    f.add_argument("--name", required=True)
    f.add_argument("--model", default=DEFAULT_MODEL)
    f.add_argument("--iters", type=int, default=1000)
    f.add_argument("--lr", type=float, default=1e-4)
    f.add_argument("--batch", type=int, default=4)
    f.add_argument("--layers", type=int, default=16)
    f.add_argument("--resume", action="store_true")
    f.set_defaults(fn=cmd_sft)
    r = sub.add_parser("rft")
    r.add_argument("--name", required=True)
    r.add_argument("--init", required=True, help="SFT run whose adapter starts training")
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--rounds", type=int, default=3)
    r.add_argument("--k", type=int, default=4)
    r.add_argument("--n-conv", type=int, default=300)
    r.add_argument("--temp", type=float, default=0.8)
    r.add_argument("--epochs", type=int, default=2)
    r.add_argument("--lr", type=float, default=5e-5)
    r.add_argument("--layers", type=int, default=16)
    r.add_argument("--lam", type=float, default=2.0, help="initial extra penalty per false approval (units of c0)")
    r.add_argument("--dual-step", type=float, default=20.0)
    r.add_argument("--delta", type=float, default=0.05)
    r.add_argument("--no-abstain", action="store_true", help="ablation: abstain rules stripped from samples/targets")
    r.add_argument("--seed", type=int, default=0)
    r.add_argument("--small", action="store_true")
    r.set_defaults(fn=cmd_rft)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
