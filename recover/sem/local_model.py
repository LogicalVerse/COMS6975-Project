"""Local model (MLX) for SEM at $0: throughput benchmark and the DSL-generation pilot.

    python -m recover.sem.local_model bench [--model ID]          # generation tok/s and <=20 LoRA steps (no training run)
    python -m recover.sem.local_model pilot --n 60 --k 3          # real DSL programs for the headroom diagnostics

The generator sees only the rendered conversation, the trip intro and the public catalog of its side; never the
hidden spec. Programs are parsed as JSON and validated by dsl.validate; invalid output counts against the model.
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from recover import config
from recover.sem import catalog, domain, dsl

OUT = config.ROOT / "experiments" / "sem"
DEFAULT_MODEL = "mlx-community/Qwen2.5-Coder-3B-Instruct-4bit"

GRAMMAR = """You write a JSON program that checks whether a booked travel plan still meets every traveler's HARD
requirements after something changes. Output ONLY one JSON object:
{"constraints": [{"id": "...", "expr": EXPR}], "abstain": [{"id": "...", "when": EVENT_EXPR}]}
EXPR is a JSON list in prefix form, built only from:
  ["const", value]  ["time", "HH:MM"]  ["nights"]  ["n_travelers"]
  ["attr", "flight", column, traveler]   ["attr", "hotel", column]   ["attr", "dinner", column]
  ["booked", "flight", traveler]  ["booked", "hotel"]  ["booked", "dinner"]
  ["+", a, b]  ["-", a, b]  ["*", a, b]  ["/", a, b]  ["<=", a, b]  ["<", a, b]  [">=", a, b]  [">", a, b]
  ["==", a, b]  ["!=", a, b]  ["and", a, b, ...]  ["or", a, b, ...]  ["not", a]  ["contains", list, "text"]
EVENT_EXPR (when the program should NOT be trusted for an event): ["event_kind", kind]  ["event_touches", part]
  ["event_touches", part, column]  ["or", ...]  ["and", ...]  ["not", ...]
Rules: a requirement is HARD only if stated firmly; for "ideally X, but Y works" the hard limit is Y; preferences
("would be nice", "if possible") are not constraints. A traveler's total = own flight price + hotel price * nights /
number of travelers + dinner cost, over the parts they name. Always include booked checks for every booked part.
Flight attributes and flight booked checks always name the traveler, e.g. ["booked", "flight", "Ana"] and
["attr", "flight", "arr", "Ana"]; times are compared as ["<=", ["attr", "flight", "arr", "Ana"], ["time", "18:00"]]."""
ABSTAIN_NOTE = """Also add abstain rules for events your constraints cannot judge reliably: any requirement you were
unsure how to read (hedged wording, relayed by someone else, revised later) -> abstain when an event touches that
part; and abstain on events of kind req_deadline, req_budget, req_pet, req_new_traveler."""
NO_ABSTAIN_NOTE = """Leave "abstain" as an empty list."""


def catalog_text(side):
    cat = catalog.catalog(side)
    lines = []
    for table, cols in cat.items():
        part = {v: k for k, v in catalog.PART_TABLE.items()}[table]
        lines.append(f"{part} ({table}): " + "; ".join(f"{c} [{v['type']}]: {v['description']}" for c, v in cols.items()))
    return "\n".join(lines)


def example_block(example_spec):
    prog = domain.gold_program(example_spec)
    shown = {"constraints": [{"id": c["id"], "expr": c["expr"]} for c in prog["constraints"]], "abstain": []}
    return (f"EXAMPLE CONVERSATION:\n{domain.conversation_text(example_spec['conversation'])}\n"
            f"EXAMPLE PROGRAM:\n{json.dumps(shown)}")


def prompt(spec, side, example_spec, abstain):
    trip = (f"Travelers: {', '.join(spec['travelers'])}. Booked parts: {', '.join(spec['parts'])}. "
            f"Nights: {spec['nights']}.")
    return (f"{GRAMMAR}\n{ABSTAIN_NOTE if abstain else NO_ABSTAIN_NOTE}\n\nCATALOG (columns you may read):\n"
            f"{catalog_text(side)}\n\n{example_block(example_spec)}\n\nNOW THE REAL TRIP. {trip}\nCONVERSATION:\n"
            f"{domain.conversation_text(spec['conversation'])}\nPROGRAM:")


def parse_program(text, spec):
    """Extract the first JSON object and validate it constraint by constraint: invalid constraints or abstain rules are
    dropped and counted (a real model error that stays in the data). Returns (program or None, error summary)."""
    m = re.search(r"\{.*\}", text, re.DOTALL)
    if not m:
        return None, "no json"
    try:
        raw = json.loads(m.group(0))
    except json.JSONDecodeError as err:
        return None, f"json: {err.msg}"
    if not isinstance(raw, dict):
        return None, "not an object"
    keep_c, keep_a, dropped = [], [], []
    for i, c in enumerate(raw.get("constraints") or []):
        try:
            if dsl.typecheck(c["expr"], "world") not in ("bool", "any"):
                raise dsl.DSLError("not boolean")
            keep_c.append({"id": str(c.get("id", f"g{i}")), "req": None, "expr": c["expr"]})
        except (dsl.DSLError, KeyError, TypeError, AttributeError) as err:
            dropped.append(f"constraint: {err}")
    for i, a in enumerate(raw.get("abstain") or []):
        try:
            dsl.typecheck(a["when"], "event")
            keep_a.append({"id": str(a.get("id", f"a{i}")), "when": a["when"]})
        except (dsl.DSLError, KeyError, TypeError, AttributeError) as err:
            dropped.append(f"abstain: {err}")
    prog = {"travelers": spec["travelers"], "parts": spec["parts"], "nights": spec["nights"], "requirements": [],
            "constraints": keep_c[:dsl.MAX_CONSTRAINTS], "abstain": keep_a[:dsl.MAX_ABSTAIN]}
    return dsl.validate(prog), ("; ".join(dropped) or None)


def load(model_id):
    from mlx_lm import load as mlx_load
    return mlx_load(model_id)


def generate(model, tok, text, max_tokens=700, temp=0.0, seed=0):
    import mlx.core as mx
    from mlx_lm import generate as mlx_generate
    from mlx_lm.sample_utils import make_sampler
    mx.random.seed(seed)
    msgs = [{"role": "user", "content": text}]
    p = tok.apply_chat_template(msgs, add_generation_prompt=True, tokenize=False)
    t0 = time.time()
    out = mlx_generate(model, tok, prompt=p, max_tokens=max_tokens, sampler=make_sampler(temp=temp))
    dt = time.time() - t0
    return out, {"prompt_tokens": len(tok.encode(p)), "output_tokens": len(tok.encode(out)), "seconds": dt}


def cmd_bench(args):
    from recover.sem import headroom
    model, tok = load(args.model)
    data = headroom.build_dataset(seed=0)
    ex = data["train"][0]["spec"]
    stats = []
    for c in data["dev"][:4]:
        _, st = generate(model, tok, prompt(c["spec"], "train", ex, abstain=True), max_tokens=500)
        stats.append(st)
    gen_tps = sum(s["output_tokens"] for s in stats) / sum(s["seconds"] for s in stats)
    lora = lora_steps(args.model, steps=args.lora_steps)
    out = {"model": args.model, "device": "Apple M4, 16 GB", "generation": stats,
           "generation_tokens_per_second": round(gen_tps, 1),
           "mean_prompt_tokens": round(sum(s["prompt_tokens"] for s in stats) / len(stats)),
           "mean_output_tokens": round(sum(s["output_tokens"] for s in stats) / len(stats)),
           "lora_benchmark": lora, "note": "benchmark only; no training run was performed"}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "local_throughput.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: v for k, v in out.items() if k != "generation"}, indent=1))


def lora_steps(model_id, steps=20):
    """Time <= `steps` LoRA iterations on a toy chat dataset (in a temp dir), via the mlx_lm CLI."""
    with tempfile.TemporaryDirectory() as d:
        rows = [{"messages": [{"role": "user", "content": "Write a JSON program."},
                              {"role": "assistant", "content": json.dumps({"constraints": [], "abstain": []}) * 8}]}
                for _ in range(16)]
        for name in ("train", "valid"):
            Path(d, f"{name}.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
        cmd = [sys.executable, "-m", "mlx_lm", "lora", "--model", model_id, "--train", "--data", d,
               "--iters", str(steps), "--batch-size", "1", "--num-layers", "8", "--adapter-path",
               str(Path(d, "adapters")), "--steps-per-report", "5", "--val-batches", "1"]
        t0 = time.time()
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        dt = time.time() - t0
        tail = (proc.stdout + proc.stderr)[-1500:]
        its = re.findall(r"It/sec ([0-9.]+)", tail)
        return {"steps": steps, "wall_seconds": round(dt, 1), "returncode": proc.returncode,
                "reported_it_per_sec": [float(x) for x in its], "log_tail": tail[-600:]}


def cmd_pilot(args):
    """Generate k programs per conversation (both prompt variants) for pilot conversations; save raw + parsed."""
    from recover.sem import headroom
    model, tok = load(args.model)
    data = headroom.build_dataset(seed=0)
    ex = data["train"][0]["spec"]
    picks = {"train": data["train"][1:1 + args.n_train], "calib": data["calib"][:args.n], "final": data["final"][:args.n]}
    out = {"model": args.model, "k": args.k, "conversations": []}
    t0 = time.time()
    for part, convs in picks.items():
        side = "final" if part == "final" else "train"
        for c in convs:
            s = c["spec"]
            rec = {"conv_id": s["conv_id"], "part": part, "variants": {}}
            for variant in ("plain", "abstain"):
                samples = []
                for j in range(args.k):
                    text, st = generate(model, tok, prompt(s, side, ex, abstain=variant == "abstain"),
                                        max_tokens=700, temp=0.0 if j == 0 else 0.7, seed=j)
                    prog, err = parse_program(text, s)
                    samples.append({"raw": text, "program": prog, "error": err, **st})
                rec["variants"][variant] = samples
            out["conversations"].append(rec)
            ok = sum(x["program"] is not None for v in rec["variants"].values() for x in v)
            print(f"{part} {s['conv_id']} valid {ok}/{2 * args.k}  elapsed {time.time() - t0:.0f}s", flush=True)
            (OUT / "local_pilot_programs.json").write_text(json.dumps(out))
    print("written", OUT / "local_pilot_programs.json")


EXTRACT_KINDS = {   # B4 "complete schema": every public catalog kind (no slot for attributes new on the final side)
    "arrive_by": "latest arrival time of the traveler's flight (HH:MM)",
    "depart_after": "earliest departure time of the traveler's flight (HH:MM)",
    "flight_price_max": "maximum price of the traveler's flight (USD)",
    "total_budget": "maximum total for the traveler over the named parts (USD); give scope",
    "night_price_max": "maximum hotel price per night (USD)", "room_type": "required room type",
    "house_rule": "activity the hotel must ALLOW (pets, smoking, parties, children, visitors)",
    "rule_require": "activity the hotel must FORBID (e.g. smoking)",
    "cuisine_avoid": "cuisine the dinner place must not serve", "cuisine_include": "cuisine the dinner place must serve",
    "dinner_cost_max": "maximum dinner cost per person (USD)", "restaurant_rating_min": "minimum restaurant rating",
    "same_flight": "traveler must be on the same flight as another traveler (value = that traveler)",
    "other": "anything else (describe in value)",
}
EXTRACT_PROMPT = """Extract every traveler requirement from the conversation as a JSON list. Each item:
{"kind": one of the kinds below, "who": traveler name, "strength": "firm" | "flexible" | "preference",
 "value": the stated (preferred) value, "limit": the fallback value for "flexible" ("ideally X, but Y works": value X,
 limit Y) or null, "scope": list of parts for total_budget else null, "source": the message id (e.g. "m3"),
 "earlier_value": a value stated earlier and later revised, or null}
Times as "HH:MM"; money as numbers. Kinds:
"""


def extract_prompt(spec):
    kinds = "\n".join(f"  {k}: {v}" for k, v in EXTRACT_KINDS.items())
    conv = "\n".join(f"{m['id']} [Session {m['session']}] {m['speaker']}: {m['text']}" for m in spec["conversation"])
    return (f"{EXTRACT_PROMPT}{kinds}\nTravelers: {', '.join(spec['travelers'])}. Parts: {', '.join(spec['parts'])}."
            f"\nCONVERSATION:\n{conv}\nJSON LIST:")


def _num(v, kind):
    from recover.tasks.spec import to_min
    if v is None:
        return None
    if kind in ("arrive_by", "depart_after"):
        return to_min(str(v)) if re.match(r"^\d{1,2}:\d{2}", str(v)) else None
    try:
        return float(str(v).replace("$", "").replace(",", "")) if "." in str(v) else int(str(v).replace("$", "").replace(",", ""))
    except ValueError:
        return None


def parse_records(text, spec):
    """Validated requirement records (as errors.extract produces) from model output; invalid items are dropped."""
    from recover.sem.domain import KINDS
    m = re.search(r"\[.*\]", text, re.DOTALL)
    if not m:
        return [], ["no json list"]
    try:
        items = json.loads(m.group(0))
    except json.JSONDecodeError as err:
        return [], [f"json: {err.msg}"]
    about = {msg["id"]: msg["about"] for msg in spec["conversation"]}
    recs, dropped, other = [], [], False
    for i, it in enumerate(items if isinstance(items, list) else []):
        if not isinstance(it, dict):
            dropped.append("not an object")
            continue
        kind, who, strength = it.get("kind"), it.get("who"), it.get("strength")
        if kind == "other":
            other = True
            continue
        if kind not in KINDS or kind == "hotel_rating_min" or who not in spec["travelers"] or \
                strength not in ("firm", "flexible", "preference"):
            dropped.append(f"bad item {kind}/{who}/{strength}")
            continue
        numeric = KINDS[kind][2]
        value = _num(it.get("value"), kind) if numeric else it.get("value")
        limit = _num(it.get("limit"), kind) if numeric else it.get("limit")
        if value is None or (kind == "same_flight" and value not in spec["travelers"]):
            dropped.append(f"bad value for {kind}")
            continue
        scope = [p for p in (it.get("scope") or spec["parts"]) if p in spec["parts"]] if kind == "total_budget" else None
        if kind == "total_budget" and not scope:
            dropped.append("total_budget with no booked part in scope")
            continue
        src = about.get(str(it.get("source")), None) or f"x{i}"
        recs.append({"id": src, "source_req": src, "kind": kind, "who": who, "strength": strength, "value": value,
                     "limit": limit, "scope": scope, "relayed_by": None,
                     "revised_from": _num(it.get("earlier_value"), kind) if numeric else None, "error": "model"})
    return recs, dropped + (["other requirement"] if other else [])


def cmd_extract(args):
    """One record extraction per pilot conversation (for B2/B4/B5/B6 on real outputs)."""
    from recover.sem import headroom
    model, tok = load(args.model)
    data = headroom.build_dataset(seed=0)
    pilot = json.loads((OUT / "local_pilot_programs.json").read_text())
    by_id = {c["spec"]["conv_id"]: c for part in data.values() for c in part}
    out = {"model": args.model, "conversations": []}
    for rec in pilot["conversations"]:
        s = by_id[rec["conv_id"]]["spec"]
        text, st = generate(model, tok, extract_prompt(s), max_tokens=700)
        recs, notes = parse_records(text, s)
        out["conversations"].append({"conv_id": rec["conv_id"], "raw": text, "records": recs, "notes": notes, **st})
        print(rec["part"], rec["conv_id"], "records", len(recs), "notes", notes[:2], flush=True)
        (OUT / "local_pilot_extractions.json").write_text(json.dumps(out))


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.local_model")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("bench")
    b.add_argument("--model", default=DEFAULT_MODEL)
    b.add_argument("--lora-steps", type=int, default=20)
    b.set_defaults(fn=cmd_bench)
    p = sub.add_parser("pilot")
    p.add_argument("--model", default=DEFAULT_MODEL)
    p.add_argument("--n", type=int, default=30, help="conversations per calib/final partition")
    p.add_argument("--n-train", type=int, default=30)
    p.add_argument("--k", type=int, default=3)
    p.set_defaults(fn=cmd_pilot)
    x = sub.add_parser("extract")
    x.add_argument("--model", default=DEFAULT_MODEL)
    x.set_defaults(fn=cmd_extract)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
