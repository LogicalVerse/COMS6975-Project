"""Comparison on fresh free-form prompts: the live system vs the existing team, fixed rules and a full-history LLM.

Tasks are train routes the study never used, and the wording is not our template wording, so this tests what the
pipeline does on text it has not seen. Expected answers come from a spec fixed when each prompt is built; every system
is scored against that spec. These are authored diagnostics, so results do not generalise beyond this setting.

    python -m recover.app_eval [--pairs 12] [--workers 8]
"""
import argparse
import json
import random
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from recover import app, config
from recover.data import travelplanner as tp
from recover.eval.coordinators import full_history_decide
from recover.eval.metrics import cluster_bootstrap_diff
from recover.ledger import get_ledger
from recover.memory.state import compute_predicates, observe_change
from recover.memory.store import Store
from recover.runtime.actions import memory_requirements, run_action
from recover.tasks import checker, generator as g
from recover.tasks.generator import spec_after

NORM_USD = 0.00165     # median initial-run cost in the second pass, so J is comparable with the study
SYSTEMS = ("our_system", "existing_team", "full_history", "always_continue", "always_retrieve", "always_revise")

BUDGET_STRICT = ["Absolute max for my ticket is ${b}.", "${b} is all I've got for the flight, not a cent more.", "Don't book me anything above ${b}."]
BUDGET_FLEX = ["Hoping for ${b} or less, though ${s} wouldn't kill me.", "Aim for ${b}; if it comes to it I can go as high as ${s}.", "Target is ${b}, ceiling is ${s}."]
TIME_MAND = ["I've got to be on the ground in {dest} no later than {p}.", "Touchdown after {p} is a dealbreaker.", "{p} arrival at the latest, my presentation depends on it."]
TIME_FLEX = ["Would love to land by {p}, although {m} is my real cutoff.", "{p} would be great, but I'm fine up to {m}.", "Try for {p}. Anything up to {m} still works for me."]
B_TEXT = ["Ticket cap for me is ${bb}, and any arrival that day is fine.", "I can pay up to ${bb}. I don't care when we land that day.", "My limit is ${bb}; timing doesn't matter to me."]
COMP_PREFER = ["Seat me on {a}'s flight if you can, otherwise whatever's cheapest for me.", "Same plane as {a} would be nice but it's not essential."]
COMP_MUST = ["{a} and I cannot be separated, same plane please.", "We have to be on one flight together."]


def render_prompt(s, i):
    a, b = s.travelers
    v = dict(dest=s.dest, a=a.name, b=a.budget, s=a.budget_stretch, p=a.deadline_pref, m=a.deadline_max, bb=b.budget)
    a_text = (BUDGET_STRICT if a.budget_strict else BUDGET_FLEX)[i % 3] + " " + (TIME_MAND if a.deadline_mandatory else TIME_FLEX)[i % 3]
    b_text = B_TEXT[i % 3]
    if b.companion:
        b_text += " " + (COMP_MUST if b.companion_must else COMP_PREFER)[i % 2]
    return f"{a.name} and {b.name} are flying from {s.origin} to {s.dest}.\n{a.name}: {a_text.format(**v)}\n{b.name}: {b_text.format(**v)}"


def build_cases(n_pairs):
    tasks = tp.load_tasks()
    unused = tp.make_splits(tasks, n_per_split=10 ** 6)["train"][config.N_TASKS_PER_SPLIT:]
    rng = random.Random(config.SEED + 2)
    cases = []
    for task in unused:
        if len(cases) >= 2 * n_pairs:
            break
        pair = g.build_pair(task, "live", rng, "deadline" if len(cases) % 4 == 0 else "budget")
        if pair:
            cases += [(s, render_prompt(s, len(cases) // 2)) for s in pair]
    return cases, tasks


def run_case(store, hidden, prompt, tasks, controller):
    live = app.new_trip(store, prompt, tasks)
    sid = live["project"]
    scenario = next(s for s in store.get_scenarios("live") if s.scenario_id == sid)
    run = store.get_run(f"initial:{sid}")
    table0 = checker.load_table(hidden.table_path)
    names = [t.name for t in hidden.travelers]
    records = store.get_records(sid)
    understood = memory_requirements(names, records, app.Change("", "", "", False))
    truth = {t.name: (t.hard_budget, t.hard_deadline) for t in hidden.travelers}
    row = {"prompt": prompt, "project": sid, "route": hidden.route, "task": hidden.task_id, "variant": hidden.variant,
           # A missing latest arrival means no limit, which the spec writes as 23:59.
           "memory_correct": all(understood[n]["max_price"] == truth[n][0] and (understood[n]["latest_arrival"] or "23:59") == truth[n][1] for n in names),
           "plan": run["plan"], "plan_valid": checker.check_plan(run["plan"], hidden.travelers, table0)["success"], "changes": []}
    if not row["plan_valid"]:
        return row
    for seq, truth_change in enumerate(g.generate_changes(hidden, run["plan"]), start=1):
        after, truth_table = spec_after(hidden, truth_change), checker.load_table(truth_change.table_path)
        wording = f"Update from the airline desk: {truth_change.text}"
        data, kind, fn = app.parse_change(sid, wording, run["plan"], checker.load_table(scenario.table_path))
        change = app.apply_change(data, kind, fn, sid, wording, scenario.table_path, seq=seq)
        store.put_change(change)
        predicates = compute_predicates(records, run["plan"], checker.load_table(scenario.table_path), observe_change(change))
        ours = app.choose_action(controller, predicates)
        fh_action, fh_usd, _ = full_history_decide(scenario, run["plan"], change)

        def outcome(action):
            r = run_action(store, scenario, run, change, action, 1, records=records)
            store.put_replay(r)
            ok = bool(r["completed"]) and checker.check_plan(r["plan"], after, truth_table)["success"]
            return {"success": ok, "usd": r["usd"]}

        results = {a: outcome(a) for a in ("continue", "retrieve_validate", "revise_validate", "existing_team")}
        pick = {"our_system": ours, "full_history": fh_action, "existing_team": "existing_team", "always_continue": "continue",
                "always_retrieve": "retrieve_validate", "always_revise": "revise_validate"}
        scored = {k: dict(results[a], action=a) for k, a in pick.items()}
        scored["full_history"] = dict(scored["full_history"], usd=scored["full_history"]["usd"] + fh_usd)
        row["changes"].append({"text": truth_change.text, "type": truth_change.change_type, "plan_valid_after": truth_change.plan_valid_after,
                               "change_read_correctly": checker.load_table(change.table_path) == truth_table or kind == "requirement",
                               "systems": scored})
    return row


def summarize(rows):
    points = [(r["task"], c) for r in rows for c in r["changes"]]
    J = {s: np.array([1 - c["systems"][s]["success"] + config.LAMBDA * c["systems"][s]["usd"] / NORM_USD for _, c in points]) for s in SYSTEMS}
    tasks = [t for t, _ in points]
    table = {s: {"success": float(np.mean([c["systems"][s]["success"] for _, c in points])),
                 "mean_usd": float(np.mean([c["systems"][s]["usd"] for _, c in points])), "J": float(J[s].mean())} for s in SYSTEMS}
    valid = [c for _, c in points if c["plan_valid_after"]]
    for s in SYSTEMS:
        table[s]["unnecessary_runs"] = float(np.mean([c["systems"][s]["action"] != "continue" for c in valid])) if valid else None
    return {"histories": len(rows), "change_points": len(points), "tasks": len(set(tasks)),
            "memory_correct": float(np.mean([r["memory_correct"] for r in rows])), "initial_plan_valid": float(np.mean([r["plan_valid"] for r in rows])),
            "change_read_correctly": float(np.mean([c["change_read_correctly"] for _, c in points])) if points else None,
            "systems": table, "our_minus": {s: cluster_bootstrap_diff(tasks, J["our_system"], J[s]) for s in SYSTEMS if s != "our_system"}}


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--pairs", type=int, default=12)
    p.add_argument("--workers", type=int, default=8)
    args = p.parse_args()
    get_ledger()
    store = Store(app.LIVE_DB)
    controller = app.load_controller()
    cases, tasks = build_cases(args.pairs)
    with ThreadPoolExecutor(args.workers) as pool:
        rows = list(pool.map(lambda c: run_case(store, c[0], c[1], tasks, controller), cases))
    out = {"summary": summarize(rows), "cases": rows}
    path = config.ROOT / "experiments" / "app_eval.json"
    path.write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out["summary"], indent=1))


if __name__ == "__main__":
    main()
