"""SEM test pipeline (free; MLX for generation, CPU for scoring).

    python -m recover.sem.evaluate generate --run sem --splits dev,calib,test_id,ood_route --k 5
    python -m recover.sem.evaluate score --run sem
    python -m recover.sem.evaluate compare --runs sem,sft_abstain,sem_noabst,sft_gold --split test_id

`generate` writes k programs per example (compact prompt, temperature 0.7, batched, resumable) to
data/sem/runs/<run>/eval/<split>.jsonl, using the run's final adapter (or the base model for --base).
`score` parses them, executes each program on every example's `eval` events (and `sel` events for the hindsight
reference), and reports for every system on every test split:
  P(V/B/A), FA = P(y=0|V), MV = P(V|y=0), UI, zero-call recovery, silent failures, success, per-event total cost
  (units of c0, fail_on_broken split), with cluster-bootstrap intervals;
certification on `calib` (conversation-level linearized LTT, betting; delta = 5%, alpha = 0.05; B3's threshold path
ordered by dev p-value); and the realized FA/MV of every certified system on test_id (the empirical check of the
certificate). Results: experiments/sem/v2_results/<run>.json; per-conversation costs for `compare` stay in the run dir.

Systems: single (sample 0), majority (k), unanimity (k), syntactic abstention, B3 (post-hoc event classifier fit on
dev, on top of `single`; the H-SEM falsifier arm when applied to a no-abstention run), always-retrieve (A), always-V,
always-resolve, random (majority's rates), and two references that read the hidden spec: gold and abstain-oracle.
"""
import argparse
import json

import numpy as np

from recover import config
from recover.sem import calibrate as cal
from recover.sem import costmodel, dataset, dsl, systems, train
from recover.sem.calibrate import A, B, V

OUT = config.ROOT / "experiments" / "sem" / "v2_results"
DELTA, ALPHA, N_MIN = 0.05, 0.05, 60
TEST_SPLITS = ("test_id", "ood_route", "ood_lang", "ood_kind", "ood_attr", "ood_event", "tp3", "test_para", "cal_test")


# -- generation -------------------------------------------------------------------------------------------------------

def cmd_generate(a):
    d = train.RUNS / a.run
    meta = json.loads((d / "run.json").read_text()) if (d / "run.json").exists() else {}
    model = a.model or meta.get("model", train.DEFAULT_MODEL)
    adapter = None
    if not a.base:
        final = meta.get("final_adapter") or str(d / "adapters" / "adapters.safetensors")
        adapter = __import__("pathlib").Path(final).parent
        if not (adapter / "adapters.safetensors").exists():
            raise SystemExit(f"no adapter for run {a.run}; use --base for the untrained model")
    (d / "eval").mkdir(parents=True, exist_ok=True)
    for split in a.splits.split(","):
        try:
            rows = dataset.load_split(split, a.small)
        except FileNotFoundError:
            print(split, "missing; skipped")
            continue
        path = d / "eval" / f"{split}.jsonl"
        done = {json.loads(l)["id"] for l in path.read_text().splitlines()} if path.exists() else set()
        todo = [ex for ex in rows if ex["id"] not in done][:a.limit or None]
        for i in range(0, len(todo), a.chunk):
            chunk = todo[i:i + a.chunk]
            outs = train.sample_programs(model, adapter, [train.compact_prompt(ex) for ex in chunk], a.k, a.temp,
                                         batch=a.batch)
            with open(path, "a") as f:
                for ex, texts in zip(chunk, outs):
                    f.write(json.dumps({"id": ex["id"], "texts": texts}) + "\n")
            print(split, f"{min(i + a.chunk, len(todo))}/{len(todo)}", flush=True)
    meta.setdefault("eval_generation", []).append({"model": model, "adapter": str(adapter), **vars(a)})
    (d / "run.json").write_text(json.dumps(meta, indent=1, default=str))


# -- scoring ----------------------------------------------------------------------------------------------------------

def _load(run, split, small, abstain=True):
    path = train.RUNS / run / "eval" / f"{split}.jsonl"
    if not path.exists():
        return []
    texts = {json.loads(l)["id"]: json.loads(l)["texts"] for l in path.read_text().splitlines() if l.strip()}
    out = []
    for ex in dataset.load_split(split, small):
        if ex["id"] in texts:
            ex["programs"] = [train.parse(t, ex, abstain)[0] for t in texts[ex["id"]]]
            out.append(ex)
    return out


def _vm(programs, ex, set_name):
    tables, worlds, evs, _ = train.context(ex, set_name)
    return np.array([[A] * len(evs) if p is None else [dsl.verdict(p, w, e) for w, e in zip(worlds, evs)]
                     for p in programs], dtype=int)


def _repairs(ex, program):
    tables, _, evs, _ = train.context(ex, "eval")
    if program is None:
        return [(costmodel.REPAIR_NONE, 0)] * len(evs)
    return [train.repair(ex, program, tables, e) for e in evs]


def decisions(ex):
    """Event-level decisions and repair program for every system on one example (eval events)."""
    progs = ex["programs"]
    vm = _vm(progs, ex, "eval")
    _, worlds, evs, ys = train.context(ex, "eval")
    gold, oracle = dsl.validate(ex["gold_program"]), dsl.validate(ex["abstain_program"])
    p0 = progs[0]
    d = {"single": vm[0], "majority": systems.vote_decide(vm, 0.6, 0.6),
         "unanimity": systems.vote_decide(vm, 1.0, 1.0),
         "syntactic": np.where(systems.syntactic_abstain(p0, worlds, evs), A, vm[0]) if p0 else np.full(len(evs), A),
         "always_A": np.full(len(evs), A), "always_V": np.full(len(evs), V), "always_resolve": np.full(len(evs), B),
         "ref_gold": _vm([gold], ex, "eval")[0], "ref_abstain_oracle": _vm([oracle], ex, "eval")[0]}
    if "sel" in ex["events"]:
        sel = _vm(progs, ex, "sel")
        _, _, _, sy = train.context(ex, "sel")
        sy = np.array(sy)
        score = 50 * ((sel == V) & (sy == 0)).sum(1) + ((sel != V) & (sy == 1)).sum(1)
        pick = int(np.argmin(score))
        d["ref_hindsight_selection"] = vm[pick]
    else:
        pick = 0
    rep_prog = {"ref_gold": gold, "ref_abstain_oracle": oracle, "ref_hindsight_selection": progs[pick]}
    bundle = {"conversation": ex["conversation"], "programs": [p0 or gold], "spec_view": ex["spec"], "events": evs,
              "plan": ex["spec"]["plan"]}
    d["_X"] = systems.event_features(bundle, range(len(evs)), vm[0]) if ex["domain"] == "travel" else None
    return d, rep_prog, np.array(ys)


def _stack(examples):
    dec, reps, ys, cids, X = {}, {}, [], [], []
    for ci, ex in enumerate(examples):
        d, rep_prog, y = decisions(ex)
        cache = {}
        for name, v in d.items():
            if name == "_X":
                continue
            dec.setdefault(name, []).append(v)
            prog = rep_prog.get(name, ex["programs"][0])
            if id(prog) not in cache:
                cache[id(prog)] = _repairs(ex, prog)
            reps.setdefault(name, []).extend(cache[id(prog)])
        X.append(d["_X"])
        ys.append(y)
        cids += [ci] * len(y)
    dec = {k: np.concatenate(v) for k, v in dec.items()}
    rng = np.random.default_rng(len(cids))
    rates = np.array([(dec["majority"] == x).mean() for x in (V, B, A)])
    dec["random"] = rng.choice([V, B, A], size=len(cids), p=rates / rates.sum())
    reps["random"] = reps["single"]
    Xs = np.vstack(X) if all(x is not None for x in X) and X else None
    return dec, {k: np.array(v, dtype=int) for k, v in reps.items()}, np.concatenate(ys), np.array(cids), Xs


def _cost_per_event(d, y, rep):
    p = costmodel.priors()
    return np.array([costmodel.event_cost(di, yi, tuple(ri), p, "fail_on_broken")[3] / p["c0"]
                     for di, yi, ri in zip(d, y, rep)])


def _metrics(d, y, rep, cids):
    cost = _cost_per_event(d, y, rep)
    n0, n1 = max((y == 0).sum(), 1), max((y == 1).sum(), 1)
    conv_cost = np.bincount(cids, weights=cost) / np.bincount(cids)
    lo, hi = cal.cluster_bootstrap(cids, lambda idx: float(cost[idx].mean()), n_boot=500)
    return {"P_V": float((d == V).mean()), "P_B": float((d == B).mean()), "P_A": float((d == A).mean()),
            "FA": float(((d == V) & (y == 0)).sum() / (d == V).sum()) if (d == V).any() else None,
            "MV": float(((d == V) & (y == 0)).sum() / n0), "UI": float(((d == B) & (y == 1)).sum() / n1),
            "zero_call_recovery": float((((d == V) & (y == 1)) | ((d == B) & (rep[:, 0] == costmodel.REPAIR_VALID))).mean()),
            "silent_failures": float(((d == B) & (rep[:, 0] == costmodel.REPAIR_INVALID)).mean()),
            "cost_c0_per_event": float(cost.mean()), "cost_CI95": [lo, hi],
            "n_events": int(len(y)), "n_conversations": int(cids.max() + 1)}, conv_cost


FIXED = ("single", "majority", "unanimity", "syntactic", "ref_gold", "ref_abstain_oracle")
B3_PATH = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1.01]


def _b3(dec, clf, X, t):
    return np.where((dec["single"] == V) & (clf(X) > t), A, dec["single"]) if X is not None else dec["single"]


def cmd_score(a):
    abst = not a.no_abstain
    dev = _load(a.run, "dev", a.small, abst)
    calib = _load(a.run, "calib", a.small, abst)
    if not calib:
        raise SystemExit("generate programs for calib first")
    res = {"run": a.run, "delta": DELTA, "alpha": ALPHA, "estimand": "pooled ratio (primary, betting)",
           "splits": {}, "certification": {}}
    # B3: post-hoc event classifier fit on dev, threshold path ordered by dev p-value, certified on calib
    clf, path = None, B3_PATH
    if dev:
        ddec, _, dy, dc, dX = _stack(dev)
        if dX is not None:
            clf = systems.fit_risk_classifier(dX, dy)

            def dev_p(t):
                _, c, _ = cal.conversation_counts(dc, _b3(ddec, clf, dX, t), dy)
                return cal.threshold_pvalue(c, 20, DELTA, DELTA, None, 1, "betting", ALPHA)
            path = sorted(B3_PATH, key=dev_p)
    cdec, creps, cy, cc, cX = _stack(calib)
    certified = {}
    for name in FIXED:
        _, c, _ = cal.conversation_counts(cc, cdec[name], cy)
        p = cal.threshold_pvalue(c, 20, DELTA, DELTA, None, N_MIN, "betting", ALPHA)
        certified[name] = {"param": "fixed" if p <= ALPHA else None, "p": float(p)}
    if clf is not None:
        prefix, ps = cal.certify(path, lambda t: _b3(cdec, clf, cX, t), cc, cy, 20, DELTA, DELTA, None, N_MIN,
                                 "betting", ALPHA)
        best = max(prefix, key=lambda t: int((_b3(cdec, clf, cX, t) == V).sum())) if prefix else None
        certified["B3"] = {"param": best, "p": [float(x) for x in ps], "path": path}
    res["certification"] = certified
    conv_costs = {}
    for split in TEST_SPLITS + ("calib",):
        exs = calib if split == "calib" else _load(a.run, split, a.small, abst)
        if not exs:
            continue
        dec, reps, y, cids, X = _stack(exs)
        if clf is not None and X is not None:
            t = certified["B3"]["param"]
            dec["B3"] = _b3(dec, clf, X, t if t is not None else path[0])
            reps["B3"] = reps["single"]
        out = {}
        for name, d in dec.items():
            cert = certified.get(name, {}).get("param") is not None if name in certified else None
            deployable = not name.startswith("ref_")       # references read the hidden spec: always reported raw
            used = d if (cert or cert is None or not deployable) else np.where(d == V, A, d)   # uncertified: never V
            m, conv_cost = _metrics(used, y, reps[name], cids)
            m["certified"] = cert
            if cert is not None:
                m["raw_FA"] = float(((d == V) & (y == 0)).sum() / max((d == V).sum(), 1))
                m["raw_MV"] = float(((d == V) & (y == 0)).sum() / max((y == 0).sum(), 1))
            out[name] = m
            conv_costs.setdefault(split, {})[name] = {"ids": [exs[i]["id"] for i in range(len(exs))],
                                                      "cost": conv_cost.tolist()}
        res["splits"][split] = out
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"{a.run}.json").write_text(json.dumps(res, indent=1, default=float))
    (train.RUNS / a.run / "conv_costs.json").write_text(json.dumps(conv_costs))
    for split, out in res["splits"].items():
        print(f"== {split}")
        for name, m in sorted(out.items(), key=lambda kv: kv[1]["cost_c0_per_event"]):
            fa = "-" if m["FA"] is None else f"{m['FA']:.3f}"
            print(f"  {name:24s} cost {m['cost_c0_per_event']:.3f} [{m['cost_CI95'][0]:.3f},{m['cost_CI95'][1]:.3f}] "
                  f"P_V {m['P_V']:.2f} FA {fa} MV {m['MV']:.3f} cert {m['certified']}")


def cmd_compare(a):
    """Paired cluster-bootstrap differences between runs (same conversations) for one system per run."""
    runs = a.runs.split(",")
    costs = {}
    for r in runs:
        cc = json.loads((train.RUNS / r / "conv_costs.json").read_text())[a.split]
        system = a.system if a.system in cc else "single"
        costs[r] = dict(zip(cc[system]["ids"], cc[system]["cost"]))
    ids = sorted(set.intersection(*(set(v) for v in costs.values())))
    rng = np.random.default_rng(0)
    idx = rng.integers(0, len(ids), (4000, len(ids)))
    out = {"split": a.split, "system": a.system, "n_conversations": len(ids), "pairs": {}}
    base = runs[0]
    for r in runs[1:]:
        diff = np.array([costs[base][i] - costs[r][i] for i in ids])
        bs = diff[idx].mean(1)
        out["pairs"][f"{base} - {r}"] = [float(diff.mean()), float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"compare_{a.split}_{'_'.join(runs)}.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.evaluate")
    sub = ap.add_subparsers(dest="cmd", required=True)
    g = sub.add_parser("generate")
    g.add_argument("--run", required=True)
    g.add_argument("--model")
    g.add_argument("--base", action="store_true", help="untrained model (no adapter)")
    g.add_argument("--splits", default="dev,calib,test_id")
    g.add_argument("--k", type=int, default=5)
    g.add_argument("--temp", type=float, default=0.7)
    g.add_argument("--batch", type=int, default=8)
    g.add_argument("--chunk", type=int, default=16)
    g.add_argument("--limit", type=int, default=0)
    g.add_argument("--small", action="store_true")
    g.set_defaults(fn=cmd_generate)
    s = sub.add_parser("score")
    s.add_argument("--run", required=True)
    s.add_argument("--no-abstain", action="store_true", help="strip abstain rules (ablation runs)")
    s.add_argument("--small", action="store_true")
    s.set_defaults(fn=cmd_score)
    c = sub.add_parser("compare")
    c.add_argument("--runs", required=True)
    c.add_argument("--split", default="test_id")
    c.add_argument("--system", default="single")
    c.set_defaults(fn=cmd_compare)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
