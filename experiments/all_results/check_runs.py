"""Recompute headline numbers from runs/*.csv and compare them with the published result files. Free; seconds.
    .venv/bin/python experiments/all_results/check_runs.py
"""
import csv, json
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXP = HERE.parent
rows = lambda name: list(csv.DictReader(open(HERE / "runs" / f"{name}.csv")))
yes = lambda v: v in ("t", "True", "true")
mean = lambda v: sum(v) / len(v)
load = lambda p: json.loads((EXP / p).read_text())
fails = 0


def check(name, got, want, tol=6e-4):
    global fails
    ok = abs(got - want) <= tol
    fails += not ok
    print(f"{'ok  ' if ok else 'DIFF'} {name}: from rows {got:.4f}, published {want:.4f}")


def by_action(name, split, score_rep=None):
    """Passes 1-2 score LLM actions on replicate 2 only (replicate 1 is for the oracle's choice); pass 4 averages both."""
    per = defaultdict(lambda: defaultdict(list))
    for r in rows(name):
        if r["split"] == split and (score_rep is None or r["rep"] == score_rep or r["action"] in ("continue", "existing_team")):
            per[r["action"]][r["change_id"]].append(yes(r["success"]))
    return {a: mean([mean(v) for v in c.values()]) for a, c in per.items()}


r1, r2 = load("results_first_pass.json"), load("results_second_pass.json")
NAMES = {"always_continue": "continue", "always_retrieve_validate": "retrieve_validate",
         "always_revise_validate": "revise_validate", "existing_team": "existing_team"}
for label, name, split, pub in [("pass 1", "pass1_flights_recovery", "heldout", r1["systems"]),
                                ("pass 2", "pass2_flights_recovery", "final", r2["systems"]),
                                ("pass 4 restaurants", "pass4_restaurants_recovery", "final", load("pass4/dinner/results.json")["systems"]),
                                ("pass 4 trips", "pass4_trips_recovery", "final", load("pass4/trip/results.json")["systems"])]:
    got = by_action(name, split, "2" if label in ("pass 1", "pass 2") else None)
    for s, a in NAMES.items():
        check(f"{label} success, {s}", got[a], pub[s]["success"])
p5 = load("pass5/results.json")["arms"]
for arm, name in [("fixed", "pass5_fixed_schema"), ("schema", "pass5_schema_agent_v2")]:
    check(f"pass 5 valid first plans, {arm}", mean([yes(r["valid"]) for r in rows(name + "_first_plans")]),
          p5[arm]["summary"]["initial_valid"])
p6 = load("pass6/analysis_final_claude_final.json")["systems"]
for s in p6:
    for part in ("known", "new_limits", "new_parts"):
        v = [yes(r["valid"]) for r in rows("pass6_final_first_plans") if r["system"] == s and r["set"] == part]
        check(f"pass 6 valid first plans, {s}, {part}", mean(v), p6[s]["valid"][part]["mean"])
rec = load("pass6/recovery_final_claude_final.json")["systems"]
for s in rec:
    for a in ("continue", "retrieve_validate", "revise_validate"):
        n = sum(yes(r["success"]) for r in rows("pass6_final_recovery") if r["system"] == s and r["action"] == a)
        check(f"pass 6 recovery successes, {s}, {a}", n, rec[s]["always_" + a])
print("all match" if not fails else f"{fails} differences")
raise SystemExit(bool(fails))
