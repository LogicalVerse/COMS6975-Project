"""Pass 6 analysis ($0): valid first plans per system and set, paired differences with a cluster bootstrap over routes,
the pre-declared stop rule, and the recovery summary.

Pre-declared (approach3_dynamic_schema.txt section 7):
  primary     valid first plans, E minus B, on New limits + New parts, 95% bootstrap over routes
  stop rule   after development, continue only if (a) the generated catalog's attribute recall against the reference
              is >= 0.90 on the attributes development requests use, and (b) E beats B on development (point
              estimate of E - B above zero; the interval is reported, not used)

  PYTHONPATH=$PWD .venv/bin/python -m recover.dyn.analyze --label dev1 --side dev
"""
import argparse
import json
import random

from recover import config
from recover.dyn import world as W

OUT = config.ROOT / "experiments" / "pass6"
RUNS = W.CACHE / "runs"
BOOT = 10_000
SEED = 6
HEADLINE_SETS = ("new_limits", "new_parts")
MIN_ATTR_RECALL = 0.90


def load_rows(label, system, side, suffix=""):
    path = RUNS / f"{label}_{system}_{side}{suffix}.jsonl"
    if not path.exists():
        return []
    rows = {}
    for line in path.read_text().splitlines():
        r = json.loads(line)
        rows[r["request_id"]] = r          # a later line for the same request (a resumed run) wins
    return list(rows.values())


def route_of(request_id):
    return request_id.split("-")[0] + "-" + request_id.split("-")[1]


def bootstrap(values_by_route, n=BOOT, seed=SEED):
    """Mean over requests and a 95% percentile interval, resampling routes (clusters) with replacement."""
    routes = sorted(values_by_route)
    flat = [v for r in routes for v in values_by_route[r]]
    if not flat:
        return {"n": 0, "mean": None, "ci95": None}
    rng = random.Random(seed)
    means = []
    for _ in range(n):
        pick = [v for r in (rng.choice(routes) for _ in routes) for v in values_by_route[r]]
        means.append(sum(pick) / len(pick))
    means.sort()
    return {"n": len(flat), "routes": len(routes), "mean": round(sum(flat) / len(flat), 4),
            "ci95": [round(means[int(0.025 * n)], 4), round(means[int(0.975 * n) - 1], 4)]}


def valid_by_route(rows, sets):
    out = {}
    for r in rows:
        if r["set"] in sets:
            out.setdefault(route_of(r["request_id"]), []).append(1.0 if r.get("status") == "ok" and r.get("valid") else 0.0)
    return out


def paired(rows_x, rows_y, sets):
    """x - y on requests both systems ran (errors and budget stops count as invalid plans)."""
    y = {r["request_id"]: r for r in rows_y}
    out = {}
    for r in rows_x:
        if r["set"] in sets and r["request_id"] in y:
            vx = 1.0 if r.get("status") == "ok" and r.get("valid") else 0.0
            o = y[r["request_id"]]
            vy = 1.0 if o.get("status") == "ok" and o.get("valid") else 0.0
            out.setdefault(route_of(r["request_id"]), []).append(vx - vy)
    return out


def attr_recall_on_used(side):
    """Generated-catalog attribute recall on the (table, column) pairs the side's hidden limits use."""
    path = OUT / "catalog_generated.json"
    if not path.exists():
        return None
    from recover.dyn import recovery as RC
    from recover.dyn import requests as Q
    gen = json.loads(path.read_text())["catalog"]
    reqs = json.loads((W.CACHE / f"requests_{side}.json").read_text())
    used = {(Q.TABLE_OF[x["part"]], RC.COLUMN.get((x["part"], x["attribute"]), x["attribute"]))
            for rs in reqs.values() for r in rs for t in r["travelers"] for x in t["limits"]}
    used = {(t, "Name" if c == "name" else c) for t, c in used}
    have = {(p.get("table"), a.get("column")) for p in gen.get("parts", []) for a in p.get("attributes") or []}
    return {"used": len(used), "recall": round(sum(k in have for k in used) / len(used), 3),
            "missing": sorted(f"{t}.{c}" for t, c in used if (t, c) not in have)}


def analyze(label, side, systems, pairs):
    rows = {s: load_rows(label, s, side) for s in systems}
    out = {"label": label, "side": side, "bootstrap": {"resamples": BOOT, "seed": SEED, "unit": "route"}, "systems": {}}
    for s, rs in rows.items():
        if not rs:
            continue
        sets = sorted({r["set"] for r in rs})
        out["systems"][s] = {"n": len(rs), "errors": sum(r.get("status") != "ok" for r in rs),
                             "flagged_code": sum(r.get("flagged", 0) for r in rs),
                             "usd": round(sum(r.get("team_usd", 0) + r.get("reader_usd", 0) for r in rs), 4),
                             "valid": {st: bootstrap(valid_by_route(rs, {st})) for st in sets},
                             "valid_headline": bootstrap(valid_by_route(rs, set(HEADLINE_SETS))),
                             "overbooked": sum(bool(r.get("overbooked")) for r in rs),
                             "no_plan": sum(not r.get("plan") for r in rs)}
        if any("reading_exact" in r for r in rs):
            out["systems"][s]["reading_exact"] = {st: sum(bool(r.get("reading_exact")) for r in rs if r["set"] == st)
                                                  for st in sets}
    out["paired"] = {}
    for x, y in pairs:
        if rows.get(x) and rows.get(y):
            out["paired"][f"{x}-{y}"] = {"headline": bootstrap(paired(rows[x], rows[y], set(HEADLINE_SETS))),
                                         **{st: bootstrap(paired(rows[x], rows[y], {st}))
                                            for st in ("known", "new_limits", "new_parts")}}
    if side == "dev":
        rec = attr_recall_on_used(side)
        dev_sets = {"known", "new_limits"}
        e_b = bootstrap(paired(rows.get("E", []), rows.get("B", []), dev_sets)) if rows.get("E") and rows.get("B") else None
        out["stop_rule"] = {
            "a_attr_recall": rec, "a_pass": None if rec is None else rec["recall"] >= MIN_ATTR_RECALL,
            "b_E_minus_B_dev": e_b, "b_pass": None if not e_b or e_b["mean"] is None else e_b["mean"] > 0,
            "decision": ("continue" if rec and e_b and rec["recall"] >= MIN_ATTR_RECALL and e_b["mean"] > 0 else
                         "stop" if rec is not None and e_b is not None else "not evaluable yet (needs E and B on dev)")}
    rec_path = OUT / f"recovery_{label}_{side}.json"
    if rec_path.exists():
        out["recovery"] = json.loads(rec_path.read_text()).get("systems", {})
    path = OUT / f"analysis_{label}_{side}.json"
    path.write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pass 6 analysis ($0).")
    ap.add_argument("--label", required=True)
    ap.add_argument("--side", choices=["dev", "final"], required=True)
    ap.add_argument("--systems", default="A,B,C,D,E,E0,G")
    ap.add_argument("--pairs", default="E-B,E-D,E-E0,D-B,B-A")
    a = ap.parse_args(argv)
    pairs = [tuple(p.split("-")) for p in a.pairs.split(",") if "-" in p]
    analyze(a.label, a.side, [s.strip() for s in a.systems.split(",")], pairs)


if __name__ == "__main__":
    main()
