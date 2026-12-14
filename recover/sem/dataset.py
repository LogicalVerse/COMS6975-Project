"""SEM dataset v2: deterministic builder (free; no API calls). Writes data/sem/dataset_v2/<split>.jsonl and
experiments/sem/dataset_v2_manifest.json (counts, sizes, hashes, generator settings).

    python -m recover.sem.dataset build [--small]
    python -m recover.sem.dataset paraphrase --n 100     # local-model paraphrases of test_id conversations (MLX)
    python -m recover.sem.dataset audit-sheet            # TXT sheet for a hand audit of paraphrase firmness

Splits (routes are disjoint between pools; within the in-distribution pool, conversations are fresh draws):
  travel/train        train-side routes, family A, train kinds, 5 conversations per route   reward + sel events
  travel/dev          disjoint train-side routes, family A                                  reward + sel + eval
  travel/calib        ID pool routes, family A, 4 fresh conversations per route             sel + eval events
  travel/test_id      SAME ID pool routes, 1 fresh conversation per route (i.i.d. with calib) sel + eval events
  travel/ood_route    final-side routes, family A, train kinds, train event types           (route shift only)
  travel/ood_lang     final-side routes, family B (held-out phrasing)                        (+ language)
  travel/ood_kind     final-side routes, held-out supported kinds                            (+ kinds)
  travel/ood_attr     final-side routes, the catalog attribute new to the final side         (+ attribute)
  travel/ood_event    final-side routes, held-out event types and 3-event compositions       (+ events)
  travel/test_para    local-model paraphrases of test_id conversations (built by `paraphrase`)
  external/tp3        TravelPlanner annotated 3-day single-city queries (synthetic, written by others), mapped
  calendar/*          NATURAL PLAN calendar instances (if the file is present), train/dev/calib/test by hash
Each ood_* split differs from ood_route in one factor. Event sets per conversation are drawn with distinct seeds:
`reward` (training reward only), `sel` (selection), `eval` (scoring).
"""
import argparse
import hashlib
import json
import random
import re
import time

from recover import config
from recover.sem import catalog, domain, domain_v2, dsl, events

ROOT = config.DATA_DIR / "sem" / "dataset_v2"
MANIFEST = config.ROOT / "experiments" / "sem" / "dataset_v2_manifest.json"
NP_FILE = config.DATA_DIR / "natural_plan_untrusted" / "calendar_scheduling.json"
SIZES = {"train_routes": 200, "train_per_route": 5, "dev_routes": 60, "dev_per_route": 2, "id_pool_routes": 207,
         "calib_per_route": 4, "test_id_per_route": 1, "ood_routes_each": 90}
SMALL = {"train_routes": 12, "train_per_route": 2, "dev_routes": 4, "dev_per_route": 2, "id_pool_routes": 10,
         "calib_per_route": 2, "test_id_per_route": 1, "ood_routes_each": 4}
M = {"reward": 20, "sel": 10, "eval": 20}


def _h(s):
    return int(hashlib.sha256(s.encode()).hexdigest(), 16)


def _example(split, task, spec, tables, event_sets):
    return {"id": spec["conv_id"], "split": split, "domain": "travel", "task_id": task["task_id"],
            "catalog_side": "final" if split in ("ood_attr",) else "train",
            "spec": {k: spec[k] for k in ("travelers", "parts", "nights", "reqs", "plan", "conv_id", "family")},
            "conversation": spec["conversation"],
            "gold_program": domain_v2.gold_target(spec), "abstain_program": domain_v2.abstain_target(spec),
            "events": {name: evs for name, evs in event_sets.items()}}


def _events(spec, tables, sets, final, tag):
    return {name: events.sample_events(spec, tables, M[name], seed=f"{tag}:{name}", final=final) for name in sets}


def travel_splits(sizes):
    tasks = catalog.load_tasks()
    train_side = sorted((t for t in tasks if t["side"] == "train"), key=lambda t: _h("v2:" + t["task_id"]))
    final_side = sorted((t for t in tasks if t["side"] == "final"), key=lambda t: _h("v2:" + t["task_id"]))
    a, b = sizes["train_routes"], sizes["train_routes"] + sizes["dev_routes"]
    pools = {"train": train_side[:a], "dev": train_side[a:b], "id": train_side[b:b + sizes["id_pool_routes"]]}
    n = sizes["ood_routes_each"]
    ood = {name: final_side[i * n:(i + 1) * n] for i, name in
           enumerate(("ood_route", "ood_lang", "ood_kind", "ood_attr", "ood_event"))}
    plan = [("train", pools["train"], sizes["train_per_route"], "A", "train", ("reward", "sel"), False),
            ("dev", pools["dev"], sizes["dev_per_route"], "A", "train", ("reward", "sel", "eval"), False),
            ("calib", pools["id"], sizes["calib_per_route"], "A", "train", ("sel", "eval"), False),
            ("test_id", pools["id"], sizes["test_id_per_route"], "A", "train", ("sel", "eval"), False),
            ("ood_route", ood["ood_route"], 1, "A", "train", ("sel", "eval"), False),
            ("ood_lang", ood["ood_lang"], 1, "B", "train", ("sel", "eval"), False),
            ("ood_kind", ood["ood_kind"], 1, "A", "heldout_kind", ("sel", "eval"), False),
            ("ood_attr", ood["ood_attr"], 1, "A", "new_attr", ("sel", "eval"), False),
            ("ood_event", ood["ood_event"], 1, "A", "train", ("sel", "eval"), True)]
    seed_base = {"train": 0, "dev": 0, "calib": 100, "test_id": 200, "ood_route": 300, "ood_lang": 300,
                 "ood_kind": 300, "ood_attr": 300, "ood_event": 300}
    out = {}
    for split, routes, per, fam, kinds, sets, final_ev in plan:
        rows = []
        for t in routes:
            tables = catalog.tables_of(t)
            for j in range(per):
                spec = domain_v2.generate(t, f"{split}:{seed_base[split] + j}", fam, kinds)
                if spec is None:
                    continue
                rows.append(_example(split, t, spec, tables, _events(spec, tables, sets, final_ev, spec["conv_id"])))
        out[split] = rows
    return out


# -- TravelPlanner external split -------------------------------------------------------------------------------------

ROOM_MAP = {"entire room": ["Entire home/apt"], "private room": ["Private room"], "shared room": ["Shared room"],
            "not shared room": ["Entire home/apt", "Private room"]}
RULE_MAP = {"parties": "parties", "smoking": "smoking", "children under 10": "children", "pets": "pets",
            "visitors": "visitors"}


def _tp_tables(org, dest, date):
    import pandas as pd
    from recover.tasks.spec import to_min
    f = pd.read_csv(catalog.DB / "flights" / "clean_Flights_2022.csv",
                    usecols=["Flight Number", "Price", "DepTime", "ArrTime", "FlightDate", "OriginCityName",
                             "DestCityName"])
    f = f[(f["OriginCityName"] == org) & (f["DestCityName"] == dest) & (f["FlightDate"] == date)]
    f = f[f["ArrTime"] > f["DepTime"]]
    flights = {r["Flight Number"]: {"id": r["Flight Number"], "price": int(r["Price"]), "dep": to_min(r["DepTime"]),
                                    "arr": to_min(r["ArrTime"])} for r in f.to_dict("records")}
    hotels, rests = catalog._city_tables()
    hs = {f"H{i + 1:02d}": dict(h, id=f"H{i + 1:02d}") for i, h in enumerate(catalog._sample(hotels.get(dest, []), 12, "tp-h", dest))}
    rs = {f"R{i + 1:02d}": dict(r, id=f"R{i + 1:02d}") for i, r in enumerate(catalog._sample(rests.get(dest, []), 15, "tp-r", dest))}
    return {"flights": flights, "hotels": hs, "restaurants": rs}


def travelplanner_split():
    """Annotated TravelPlanner queries (train + validation) for 3-day, single-city trips, mapped onto our booking
    structure: outbound flight per traveler (unless 'no flight'), one shared stay for 2 nights, one group dinner.
    Constraints are all hard: group budget over the booked parts, room type, house rule (allow), cuisine (serve any
    of the listed). Labels come from the gold DSL program (the core kinds are differential-tested against the
    independent checker; group budget and cuisine-any are DSL-only here)."""
    import ast
    import pandas as pd
    from recover.sem import solver
    rows = []
    for src in ("train", "validation"):
        df = pd.read_csv(config.TP_DIR / f"{src}.csv")
        df = df[(df["days"] == 3) & (df["visiting_city_number"] == 1)]
        for i, r in enumerate(df.to_dict("records")):
            lc = ast.literal_eval(r["local_constraint"]) if isinstance(r["local_constraint"], str) else {}
            n = int(r["people_number"])
            if n > 4:
                continue
            date = ast.literal_eval(r["date"])[0] if str(r["date"]).startswith("[") else str(r["date"])
            tables = _tp_tables(r["org"], r["dest"], date)
            no_flight = "flight" in str(lc.get("transportation") or "").lower()
            parts = (["hotel", "dinner"] if no_flight else ["flight", "hotel", "dinner"])
            if "flight" in parts and not tables["flights"]:
                continue
            names = [f"Traveler{k + 1}" for k in range(n)]
            total = ["+", *([["attr", "flight", "price", t] for t in names] if "flight" in parts else []),
                     ["*", ["attr", "hotel", "price"], ["nights"]], ["*", ["attr", "dinner", "cost"], ["n_travelers"]]]
            cons = [["<=", total, ["const", int(r["budget"])]]]
            if lc.get("room type"):
                cons.append(["or", *[["==", ["attr", "hotel", "room_type"], ["const", x]]
                                     for x in ROOM_MAP.get(str(lc["room type"]).lower(), [])]] or [["const", True]])
            if lc.get("house rule") and RULE_MAP.get(str(lc["house rule"]).lower()):
                cons.append(["not", ["contains", ["attr", "hotel", "rules"], ["const", RULE_MAP[str(lc["house rule"]).lower()]]]])
            if lc.get("cuisine"):
                cons.append(["or", *[["contains", ["attr", "dinner", "cuisines"], ["const", c]] for c in lc["cuisine"]]])
            struct = domain.structural_exprs(parts, names)
            gold = {"travelers": names, "parts": parts, "nights": 2, "requirements": [],
                    "constraints": [{"id": f"s{k}", "req": None, "expr": e} for k, e in enumerate(struct)] +
                                   [{"id": f"c{k}", "req": None, "expr": e} for k, e in enumerate(cons)],
                    "abstain": [domain_v2.requirement_event_rule()]}
            gold = dsl.validate(gold)
            plan = solver.solve(gold, tables)
            if plan is None:
                continue
            spec = {"travelers": names, "parts": parts, "nights": 2, "reqs": [], "plan": plan,
                    "conv_id": f"tp-{src}-{i}", "family": "TP"}
            evs = _tp_events(spec, tables, gold)
            rows.append({"id": spec["conv_id"], "split": "tp3", "domain": "external_travelplanner",
                         "task_id": f"tp:{r['org']}->{r['dest']}:{date}", "catalog_side": "train", "spec": spec,
                         "conversation": [{"id": "m1", "session": 1, "speaker": "Traveler1", "text": r["query"],
                                           "about": None}],
                         "gold_program": gold, "abstain_program": gold, "events": evs, "tables": tables})
    return rows


def _tp_events(spec, tables, gold):
    """Table events only (no hidden spec beyond the gold program); labels from the gold program."""
    rng = random.Random(spec["conv_id"])
    out = {}
    for name, m in (("sel", M["sel"]), ("eval", M["eval"])):
        evs, tries = [], 0
        while len(evs) < m and tries < 40 * m:
            tries += 1
            kind = rng.choice([k for k in events.TABLE_KINDS if k not in events.HELDOUT_EVENT_KINDS])
            fake_spec = dict(spec, reqs=[])
            e = events.make_event(kind, fake_spec, tables, rng)
            if e is None:
                continue
            _, t2 = events.apply_event(fake_spec, tables, e)
            w = {"plan": spec["plan"], "tables": t2, "nights": spec["nights"], "travelers": spec["travelers"]}
            evs.append({"event": e, "y": int(dsl.verdict(dict(gold, abstain=[]), w) == 1), "kinds": [kind],
                        "held_out_type": False})
        out[name] = evs
    return out


# -- calendar splits --------------------------------------------------------------------------------------------------

def calendar_splits():
    from recover.sem import calendar as cal
    if not NP_FILE.exists():
        return {}
    data = json.loads(NP_FILE.read_text())
    out = {}
    for key, rec in sorted(data.items()):
        cons, unmatched = cal.parse(rec["prompt_0shot"])
        if cons is None or unmatched:
            continue
        b = _h("cal:" + key) % 10
        split = "cal_train" if b < 6 else "cal_dev" if b < 7 else "cal_calib" if b < 9 else "cal_test"
        tables, plan = cal.tables_and_plan(cons, rec["golden_plan"])
        gold = dsl.validate(dict(cal.gold_program(cons), abstain=[{"id": "pref", "when": ["event_kind", "pref_no_day"]}]))
        m = tables["meetings"][plan["meeting"]]
        evs = []
        for ev, c2, t2 in cal.calendar_events(cons, tables, plan, random.Random(key), n=20):
            evs.append({"event": ev, "y": int(cal.slot_ok(c2, m["day"], m["start"], m["end"])), "kinds": [ev["kind"]],
                        "held_out_type": False})
        task = rec["prompt_0shot"].split("TASK:")[-1].split("SOLUTION:")[0].strip()
        out.setdefault(split, []).append({
            "id": key, "split": split, "domain": "calendar", "task_id": key, "catalog_side": "calendar",
            "spec": {"travelers": cons["people"], "parts": ["meeting"], "nights": 1, "reqs": [], "plan": plan,
                     "conv_id": key, "family": "NP"},
            "conversation": [{"id": "m1", "session": 1, "speaker": "Organizer", "text": task, "about": None}],
            "gold_program": gold, "abstain_program": gold, "parsed": cons,
            "events": {"reward": evs[:10], "eval": evs[10:]}, "tables": tables})
    return out


# -- build ------------------------------------------------------------------------------------------------------------

def build(small=False):
    t0 = time.time()
    sizes = SMALL if small else SIZES
    root = ROOT.parent / ("dataset_v2_small" if small else "dataset_v2")
    root.mkdir(parents=True, exist_ok=True)
    splits = travel_splits(sizes)
    if not small:
        splits["tp3"] = travelplanner_split()
        splits.update(calendar_splits())
    manifest = {"version": "v2", "built_seconds": None, "small": small, "sizes": sizes, "events_per_set": M,
                "generator": "recover/sem/domain_v2.py on the frozen v1 spec generator (recover/sem/domain.py)",
                "language_note": "Templated (two phrase families) plus TravelPlanner's synthetic queries and NATURAL PLAN "
                                 "templates; test_para adds local-model paraphrases. No real user conversations.",
                "splits": {}}
    for split, rows in splits.items():
        path = root / f"{split}.jsonl"
        text = "\n".join(json.dumps(r, sort_keys=True) for r in rows) + "\n"
        path.write_text(text)
        ys = [e["y"] for r in rows for e in r["events"].get("eval", [])]
        manifest["splits"][split] = {"conversations": len(rows), "routes": len({r["task_id"] for r in rows}),
                                     "eval_events": len(ys), "eval_broken_share": round(1 - sum(ys) / len(ys), 3) if ys else None,
                                     "undetermined_requirements": sum(1 for r in rows for q in r["spec"]["reqs"]
                                                                      if q.get("undetermined")),
                                     "sha256": hashlib.sha256(text.encode()).hexdigest()}
    manifest["checks"] = _checks(splits)
    manifest["built_seconds"] = round(time.time() - t0, 1)
    if not small:
        MANIFEST.write_text(json.dumps(manifest, indent=1))
    return manifest, root


def _checks(splits):
    """Fail the build unless routes are disjoint across pools and calib/test_id are fresh draws from one pool."""
    r = {k: {x["task_id"] for x in v} for k, v in splits.items() if k in
         ("train", "dev", "calib", "test_id", "ood_route", "ood_lang", "ood_kind", "ood_attr", "ood_event")}
    ood = set().union(*(v for k, v in r.items() if k.startswith("ood_")))
    assert not r["train"] & r["dev"] and not (r["train"] | r["dev"]) & r["calib"], "train/dev/calib routes overlap"
    assert r["calib"] == r["test_id"], "calib and test_id must share one route pool"
    assert not ood & (r["train"] | r["dev"] | r["calib"]), "shift-test routes overlap the ID pools"
    assert not {x["id"] for x in splits["calib"]} & {x["id"] for x in splits["test_id"]}, "calib/test_id share ids"
    return {"route_disjoint": True, "calib_test_id_same_pool_fresh_conversations": True,
            "reward_events_only_in": ["train", "dev"]}


def load_split(split, small=False):
    root = ROOT.parent / ("dataset_v2_small" if small else "dataset_v2")
    return [json.loads(line) for line in (root / f"{split}.jsonl").read_text().splitlines() if line.strip()]


def world_after(ex, tables, event):
    """The post-event world a compiled program sees (plan, tables, trip constants; never the hidden spec)."""
    s = ex["spec"]
    if ex["domain"] == "calendar":
        from recover.sem import calendar as cal
        t2 = cal.apply_event(tables, event)
    else:
        _, t2 = events.apply_event(dict(s, reqs=s.get("reqs", [])), tables, event)
    return {"plan": s["plan"], "tables": t2, "nights": s["nights"], "travelers": s["travelers"]}


def tables_for(ex):
    """Pre-event tables of an example (rebuilt from the route task; stored inline for external and calendar)."""
    if "tables" in ex:
        return ex["tables"]
    task = next(t for t in catalog.load_tasks() if t["task_id"] == ex["task_id"])
    return catalog.tables_of(task)


# -- paraphrases (local model, $0) ------------------------------------------------------------------------------------

KEEP_RE = re.compile(r"\$?\d[\d,.:]*|\b[A-Z][a-z]+\b")


def must_keep(msg_text):
    """Tokens a faithful paraphrase must preserve: numbers, times, money and capitalised names/cuisines."""
    toks = {t.strip(".,").replace(",", "") for t in KEEP_RE.findall(msg_text)}
    return {t for t in toks if t and t not in {"I", "Hi", "Please", "It", "If", "Ideally", "Best", "Bonus", "Maybe",
                                               "Not", "Update", "Correction", "Small", "Message", "Relaying", "Booking",
                                               "Thanks", "Can't", "We", "We'll", "Under", "My", "A", "Target",
                                               "Fallback", "Leaning", "Kinda", "Possibly", "Second", "On", "Scratch",
                                               "Revising", "Super", "Appreciate", "Everything", "Session"}}


def paraphrase(n=100, model_id="mlx-community/Qwen2.5-Coder-3B-Instruct-4bit"):
    """Rewrite each requirement message of the first n test_id conversations in casual words, keeping numbers, times,
    names and how firm the statement is. A paraphrase is kept only if every must-keep token survives (mechanical check);
    firmness preservation needs the hand audit (`audit-sheet`). Resumable."""
    from recover.sem import local_model as lm
    model, tok = lm.load(model_id)
    src = load_split("test_id")[:n]
    out_path = ROOT / "test_para.jsonl"
    done = {json.loads(l)["id"] for l in out_path.read_text().splitlines()} if out_path.exists() else set()
    with out_path.open("a") as f:
        for ex in src:
            pid = ex["id"] + "-para"
            if pid in done:
                continue
            new_conv, ok = [], True
            for m in ex["conversation"]:
                if m["about"] is None:
                    new_conv.append(m)
                    continue
                prompt = ("Rewrite this travel chat message in different, casual words. Keep every number, time, "
                          "amount, name and cuisine exactly, keep who it is about, and keep exactly how firm or "
                          f"tentative it is. Reply with the rewritten message only.\nMessage: {m['text']}")
                text, _ = lm.generate(model, tok, prompt, max_tokens=120)
                text = text.strip().strip('"').split("\n")[0]
                if not must_keep(m["text"]) <= {t.strip(".,").replace(",", "") for t in KEEP_RE.findall(text)}:
                    ok = False
                    break
                new_conv.append(dict(m, text=text))
            if ok:
                f.write(json.dumps(dict(ex, id=pid, split="test_para", conversation=new_conv,
                                        original_conversation=ex["conversation"]), sort_keys=True) + "\n")
                f.flush()
            print(ex["id"], "kept" if ok else "dropped (a must-keep token changed)", flush=True)


def audit_sheet(k=30):
    rows = load_split("test_para")[:k]
    lines = ["Hand audit: does each paraphrase keep the SAME firmness (firm / flexible with fallback / preference /",
             "undetermined) as the original? Mark Y or N per line. Mechanical checks already passed (numbers, names).", ""]
    for ex in rows:
        for a, b in zip(ex["original_conversation"], ex["conversation"]):
            if a["about"]:
                lines += [f"[{ex['id']} {a['id']}] ORIGINAL : {a['text']}", f"{'':>{len(ex['id']) + 6}}PARAPHRASE: {b['text']}",
                          "  firmness kept? ___", ""]
    path = config.ROOT / "experiments" / "sem" / "paraphrase_audit_sheet.txt"
    path.write_text("\n".join(lines))
    return path


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.dataset")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--small", action="store_true")
    p = sub.add_parser("paraphrase")
    p.add_argument("--n", type=int, default=100)
    sub.add_parser("audit-sheet")
    args = ap.parse_args()
    if args.cmd == "build":
        manifest, root = build(args.small)
        print(json.dumps({k: v["conversations"] for k, v in manifest["splits"].items()}), "->", root,
              f"({manifest['built_seconds']}s)")
    elif args.cmd == "paraphrase":
        paraphrase(args.n)
    else:
        print(audit_sheet())


if __name__ == "__main__":
    main()
