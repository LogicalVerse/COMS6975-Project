"""Headroom pilot on DEVELOPMENT tasks only: is there action-selection signal worth learning before building acquisition?

For each dev history: one checkpoint (harness.run_project). For each change from that checkpoint: every first action and
the existing workflow (R replicates each), a gold-memory diagnostic arm (workers given every relevant hard limit), and
the coordinator baselines (full history, living spec, pre-declared dependency rule). Extra replicates on a change subset
chosen by change type, never by outcome, estimate replay noise. The analysis reads only stored outcomes.

  python experiments/pilot_headroom.py plan --tasks 21                      # no API calls: run counts + cost projection
  python experiments/pilot_headroom.py run --tasks 21 --max-usd 5           # hard-capped on the ledger
  python experiments/pilot_headroom.py analyze                             # writes experiments/pilot/*.json|csv

The go/no-go rule below was written before any pilot outcome existed; `analyze` applies it mechanically.
"""
import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from recover import config
from recover.data.travelplanner import is_dev
from recover.eval.metrics import cluster_bootstrap_diff
from recover.ledger import get_ledger
from recover.memory.encoder import gold_records
from recover.memory.store import Store
from recover.runtime import harness
from recover.runtime.actions import memory_requirements
from recover.tasks import checker
from recover.tasks.generator import generate_changes, spec_after
from recover.tasks.spec import to_min

OUT = Path(__file__).resolve().parent / "pilot"
ACTS = (*config.ACTIONS, "existing_team")
LLM_ACTS = ("retrieve_validate", "revise_validate", "existing_team")
COORDS = ("full_history", "living_spec", "dependency_rule", "dependency_rule_retrieve")
MEMORY_SYSTEMS = {"dependency_rule", "dependency_rule_retrieve"}

# Measured unit costs, pass-2 portion of the shared ledger (pass-2 totals minus pass-1 totals), gpt-4o-mini at
# config.PRICES: replay $10.25 / 2,120 replays; existing team $0.69 / ~267 runs; initial $0.53 / 298 runs;
# encoder $0.128 / 298 histories; coordinator $0.0597 / 776 calls (778 expected, so call accounting closes).
UNIT_USD = {"initial": 0.00177, "encoder": 0.00043, "replay": 0.00484, "existing_team": 0.0026, "coordinator": 0.000077}
CHANGES_PER_HISTORY = 279 / 160    # pass-2 train

PREDECLARED = {
    "written": "2026-11-06, before any pilot outcome",
    "scope": "train-split routes with is_dev(route) only; final-side and held-out routes are never loaded",
    "decision_metric": "full-task success (hidden checker: every hard constraint), the proposal's default",
    "secondary_metric": "J = 1 - U + 0.25 * USD / c0, c0 = median initial-run USD of the pilot checkpoints",
    "strong_cheap_baseline": "better in-sample success of always_retrieve_validate and dependency_rule (ties: cheaper); "
                             "choosing it in-sample favours the baseline, i.e. biases against GO",
    "best_tested_action": "per change, highest rep-1 success among continue/retrieve/revise (ties: cheaper), scored on "
                          "rep 2 (cross-fit); the in-sample version is reported as an optimistic bound",
    "go_if_all": ["cross-fit headroom (best tested - baseline) on success: 95% task-cluster lower bound > 0.03",
                  ">= 10% of correction-requiring changes: baseline action fails on every rep while another action "
                  "succeeds on every rep"],
    "go_if_J_primary": "only if the humans choose J as the primary endpoint (Stage 4 decision 3): 95% lower bound of "
                       "J(cheap baseline) - J(best tested by J, cross-fit) > 0.05, where the J baseline is the lower-J of "
                       "always_retrieve_validate and dependency_rule in-sample",
    "pilot_rule": "unchanged (existing team < 5 successes -> constraint satisfaction), not applied retroactively",
}


# -- selection and planning -----------------------------------------------------------------------------------------

def dev_scenarios(store, n_tasks):
    by_task = defaultdict(list)
    for s in store.get_scenarios("train"):
        if is_dev(s.route):
            by_task[s.task_id].append(s)
    tasks = sorted(by_task)[:n_tasks]
    return [s for t in tasks for s in sorted(by_task[t], key=lambda s: s.scenario_id)]


def plan_cost(n_tasks, reps, extra_changes, extra_reps):
    histories = 2 * n_tasks
    changes = histories * CHANGES_PER_HISTORY
    u = UNIT_USD
    per_change = (2 * reps * u["replay"] + reps * u["existing_team"] + 2 * u["replay"]   # actions + gold arm
                  + 2 * u["coordinator"])
    usd = (histories * (u["initial"] + u["encoder"] + 2 * u["coordinator"]) + changes * per_change
           + extra_changes * 2 * extra_reps * u["replay"])
    return {"tasks": n_tasks, "histories": histories, "changes_est": round(changes, 1),
            "llm_replays_est": round(changes * (3 * reps + 2) + extra_changes * 2 * extra_reps),
            "usd_est": round(usd, 2), "suggested_cap_usd": round(1.4 * usd + 0.5), "unit_usd": u}


def with_memory(ckpt, records):
    """DIAGNOSTIC: the same checkpoint with memory replaced (gold limits). A different checkpoint id, never a method."""
    c = {**ckpt, "memory": {"records": records, "version": harness._sha(records)}}
    c["checkpoint_id"] = harness._sha({k: v for k, v in c.items() if k != "checkpoint_id"})[:16]
    return c


# -- running --------------------------------------------------------------------------------------------------------

def run_history(store, s, reps, project_usd):
    ckpt = harness.run_project(store, s, budget_usd=project_usd)
    if not ckpt["initial"]["valid"]:
        return []
    gold = with_memory(ckpt, [{**r, "session": 2} for r in gold_records(s)])
    coords = [harness.full_history_coordinator(s), harness.living_spec_coordinator(s), harness.dependency_rule,
              harness.dependency_rule_retrieve]
    done = {(d["system"], d["change_id"]) for d in store.get_decisions()}
    changes = generate_changes(s, ckpt["plan"])
    for ch in changes:
        store.put_change(ch)
        for a in ACTS:
            for rep in ([1] if a == "continue" else range(1, reps + 1)):
                harness.run_branch(store, ckpt, s, ch, a, rep)
        for a in ("retrieve_validate", "revise_validate"):
            harness.run_branch(store, gold, s, ch, a, 1)
        for coord in coords:
            if (coord.__name__, ch.change_id) not in done:
                harness.run_coordinated(store, ckpt, s, ch, coord)
    if coords[1].doc is not None:
        store.put_decision({"key": f"spec_doc|{ckpt['project_id']}", "system": "spec_doc",
                            "change_id": s.scenario_id, "action": None, "usd": coords[1].doc_usd,
                            "rationale": coords[1].doc})
    return changes


def run_extra(store, scenarios, n_changes, reps, extra_reps, workers=1):
    """Extra replicates on changes picked round-robin by change type in id order (never by outcome)."""
    ckpts = {c["scenario_id"]: c for c in store.get_checkpoints()}
    scen = {s.scenario_id: s for s in scenarios}
    by_type = defaultdict(list)
    for ch in store.get_changes():
        if ch.scenario_id in scen and ch.scenario_id in ckpts:
            by_type[ch.change_type].append(ch)
    picked, queues = [], [sorted(v, key=lambda c: c.change_id) for _, v in sorted(by_type.items())]
    while len(picked) < n_changes and any(queues):
        for q in queues:
            if q and len(picked) < n_changes:
                picked.append(q.pop(0))
    jobs = [(ch, a, rep) for ch in picked for a in ("retrieve_validate", "revise_validate")
            for rep in range(reps + 1, reps + extra_reps + 1)]
    from recover.pipeline import _parallel
    _parallel(jobs, lambda j: harness.run_branch(store, ckpts[j[0].scenario_id], scen[j[0].scenario_id], *j),
              workers, "pilot:extra")
    return picked


# -- analysis -------------------------------------------------------------------------------------------------------

def _requirements(events):
    """Last parseable REQUIREMENTS line the team wrote or was given, and who wrote it."""
    found = (None, None)
    for e in events:
        if e["kind"] in ("turn", "broadcast"):
            for m in re.finditer(r"REQUIREMENTS:\s*(\{.*\})", e["data"]["text"]):
                try:
                    found = (json.loads(m.group(1)), e["data"]["actor"])
                except json.JSONDecodeError:
                    pass
    return found


def _accepts(req, constraint, flight, plan, name):
    """Would a stated requirement entry accept this flight for this constraint?"""
    if req is None:
        return True
    if constraint == "budget":
        return req.get("max_price") is None or flight["Price"] <= float(req["max_price"])
    if constraint == "deadline":
        return not req.get("latest_arrival") or to_min(flight["ArrTime"]) <= to_min(str(req["latest_arrival"]).zfill(5))
    if constraint == "same_flight":
        return not req.get("same_flight_as") or plan.get(name) == plan.get(str(req["same_flight_as"]).lower())
    return True


def classify(row, s, ch, ckpt, events):
    """Failure category for an unsuccessful branch, and whether the error crossed an agent handoff."""
    if row["action"] == "continue":
        return "no_action:change_invalidated_plan", False
    ends = [e["data"]["text"] for e in events if e["kind"] == "end" and e["data"]["actor"] != "harness"]
    if not row["completed"]:
        path = row.get("path") or []
        return f"did_not_finish:{ends[-1] if ends else 'unknown'}", len(path) != len(set(path))   # loop = handoff
    table = checker.load_table(ch.table_path)
    failing = [(n, k) for n, k, ok in checker.check_plan(row["plan"], spec_after(s, ch), table)["detail"] if not ok]
    plan = {k.lower(): v for k, v in row["plan"].items()}
    checks = [e["data"]["text"] for e in events if e["kind"] == "tool_result" and "CHECKS" in e["data"]["text"]]
    unassigned = [n for n, k in failing if k == "assigned"]
    if any(n.lower() not in plan for n in unassigned):
        return "format:traveler_missing_from_plan", False
    if unassigned:   # e.g. kept a cancelled flight; crosses a handoff if the verifier approved it or never checked
        return "plan_uses_unavailable_flight", not checks or "ALL CHECKS PASS" in checks[-1]
    reqs, writer = _requirements(events)
    lower = lambda d: {k.lower(): v for k, v in (d or {}).items()}
    mem = lower(memory_requirements([t.name for t in s.travelers], ckpt["memory"]["records"], ch)) \
        if row["action"] != "existing_team" else None
    wrong = [(n, k) for n, k in failing
             if _accepts(lower(reqs).get(n.lower()), k, table[plan[n.lower()]], plan, n.lower())]
    if wrong:
        n, k = wrong[0]
        origin = "memory" if mem is not None and _accepts(mem.get(n.lower()), k, table[plan[n.lower()]], plan,
                                                          n.lower()) else "agents"
        return f"wrong_requirement:{k}:{origin}", writer not in (None, "Verifier Agent")
    if checks and "ALL CHECKS PASS" in checks[-1]:
        return "verifier_passed_invalid_plan", True
    if checks:
        return "submitted_after_failed_check", False
    return "submitted_unverified", True


def _boot(tasks, a, b):
    return {k: round(v, 4) for k, v in cluster_bootstrap_diff(tasks, a, b).items()}


def analyze(store):
    ckpts = {c["checkpoint_id"]: c for c in store.get_checkpoints()}
    by_scen = {c["scenario_id"]: c for c in ckpts.values()}
    scen = {s.scenario_id: s for s in store.get_scenarios("train")}
    assert all(is_dev(scen[sid].route) for sid in by_scen), "pilot store contains non-dev histories"
    changes = {ch.change_id: ch for ch in store.get_changes() if ch.scenario_id in by_scen}
    rows = [o["data"] for o in store.get_outcomes() if o["data"].get("kind") == "branch"]
    cell, gold, errors = defaultdict(dict), defaultdict(dict), Counter()
    for r in rows:
        if r["status"] != "ok":
            errors[f"{r['action']}:{r['status']}:{r.get('error', '')[:60]}"] += 1
            continue
        (cell if r["checkpoint_id"] in ckpts else gold)[(r["change_id"], r["action"])][r["rep"]] = r
    C = sorted(c for c in changes if all(1 in cell[(c, a)] for a in ACTS))
    incomplete = sorted(set(changes) - set(C))
    dec = {(d["system"], d["change_id"]): d for d in store.get_decisions()}
    c0 = float(np.median([c["initial"]["usd"] for c in ckpts.values()] or [1.0])) or 1.0
    n_changes = Counter(changes[c].scenario_id for c in C)
    mem_usd = {c: by_scen[changes[c].scenario_id]["budget"].get("encoder_usd", 0.0) / n_changes[changes[c].scenario_id]
               for c in C}
    doc_usd = {c: dec.get(("spec_doc", changes[c].scenario_id), {}).get("usd", 0.0) / n_changes[changes[c].scenario_id]
               for c in C}
    tasks = [scen[changes[c].scenario_id].task_id for c in C]
    valid = np.array([bool(changes[c].plan_valid_after) for c in C])

    def outcome(c, a, rep=None):
        rr = [cell[(c, a)][rep]] if rep else list(cell[(c, a)].values())
        return float(np.mean([r["success"] for r in rr])), float(np.mean([r["usd"] for r in rr]))

    def system(choose, name, rep=None):
        S, U = [], []
        for c in C:
            a = choose(c)
            succ, usd = outcome(c, a, rep if (rep and rep in cell[(c, a)]) else None)
            d = dec.get((name, c), {}).get("usd", 0.0) if name in COORDS else 0.0
            usd += d + (doc_usd[c] if name == "living_spec" else 0.0)
            usd += mem_usd[c] if (name in MEMORY_SYSTEMS or a in ("retrieve_validate", "revise_validate")) else 0.0
            S.append(succ), U.append(usd)
        S, U = np.array(S), np.array(U)
        return {"success": S, "usd": U, "J": 1 - S + config.LAMBDA * U / c0}

    def best(c, rep, key):
        score = {a: outcome(c, a, rep if rep in cell[(c, a)] else None) for a in config.ACTIONS}
        if key == "success":
            return max(config.ACTIONS, key=lambda a: (score[a][0], -score[a][1]))
        return min(config.ACTIONS, key=lambda a: 1 - score[a][0] + config.LAMBDA * score[a][1] / c0)

    systems = {f"always_{a}": system(lambda c, a=a: a, a) for a in ACTS}
    for name in COORDS:
        if all((name, c) in dec for c in C):
            systems[name] = system(lambda c, n=name: dec[(n, c)]["action"], name)
    for key in ("success", "J"):
        systems[f"best_tested_{key}_in_sample"] = system(lambda c, k=key: best(c, None, k), "oracle")
        systems[f"best_tested_{key}_cross_fit"] = system(lambda c, k=key: best(c, 1, k), "oracle", rep=2)
    summary = {k: {m: round(float(v[m].mean()), 4) for m in ("success", "usd", "J")} for k, v in systems.items()}

    base_name = max(("always_retrieve_validate", "dependency_rule"),
                    key=lambda k: (summary.get(k, {"success": -1})["success"], -summary.get(k, {"usd": 0})["usd"]))
    base = systems[base_name]
    base_J_name = min(("always_retrieve_validate", "dependency_rule"), key=lambda k: summary.get(k, {"J": 9})["J"])
    headroom = {
        "baseline": base_name,
        "success_cross_fit": _boot(tasks, systems["best_tested_success_cross_fit"]["success"], base["success"]),
        "success_in_sample_optimistic": _boot(tasks, systems["best_tested_success_in_sample"]["success"], base["success"]),
        "baseline_J": base_J_name,
        "J_cross_fit": _boot(tasks, systems[base_J_name]["J"], systems["best_tested_J_cross_fit"]["J"]),
        "J_in_sample_optimistic": _boot(tasks, systems[base_J_name]["J"], systems["best_tested_J_in_sample"]["J"]),
    }

    # step 8: do different correct answers need different actions?
    def solves(c, a):
        return all(r["success"] for r in cell[(c, a)].values())

    def fails(c, a):
        return not any(r["success"] for r in cell[(c, a)].values())

    base_act = {c: ("retrieve_validate" if base_name == "always_retrieve_validate" else dec[("dependency_rule", c)]["action"])
                for c in C}
    need = Counter()
    for c, v in zip(C, valid):
        ok = tuple(a for a in config.ACTIONS if solves(c, a))
        need[("harmless" if v else "needs_correction", "+".join(ok) or "none")] += 1
    corr = [c for c, v in zip(C, valid) if not v]
    base_beaten = [c for c in corr if fails(c, base_act[c]) and any(solves(c, a) for a in config.ACTIONS if a != base_act[c])]

    # replay noise
    def noise(cells):
        p = [np.mean([r["success"] for r in v.values()]) for v in cells]
        n = [len(v) for v in cells]
        usd = [np.std([r["usd"] for r in v.values()]) / max(np.mean([r["usd"] for r in v.values()]), 1e-12) for v in cells]
        return {"cells": len(cells), "reps_per_cell": dict(Counter(n)),
                "disagreeing_cells": round(float(np.mean([0 < x < 1 for x in p])), 4) if p else None,
                "within_cell_success_var": round(float(np.mean([x * (1 - x) * k / (k - 1) for x, k in zip(p, n)])), 4) if p else None,
                "between_cell_success_var": round(float(np.var(p)), 4) if p else None,
                "usd_cv_mean": round(float(np.mean(usd)), 3) if usd else None}
    multi = [cell[(c, a)] for c in C for a in LLM_ACTS if len(cell[(c, a)]) >= 2]
    extra = [v for v in multi if len(v) > 2]

    # failures
    failures, examples = Counter(), defaultdict(list)
    crossing = Counter()
    for c in C:
        s, ch = scen[changes[c].scenario_id], changes[c]
        for a in ACTS:
            for r in cell[(c, a)].values():
                if r["success"]:
                    continue
                cat, crosses = classify(r, s, ch, by_scen[s.scenario_id], store.get_run_events(r["run_id"]))
                failures[cat] += 1
                crossing[cat] += crosses
                if len(examples[cat]) < 2:
                    examples[cat].append({"change": c, "kind": ch.change_type, "action": a, "rep": r["rep"],
                                          "change_text": ch.text, "plan_before": by_scen[s.scenario_id]["plan"],
                                          "plan_after": r["plan"], "path": r.get("path"),
                                          "output": (r.get("output") or "")[:200]})

    gold_rate = {a: round(float(np.mean([r["success"] for c in C for r in gold[(c, a)].values()])), 4)
                 for a in ("retrieve_validate", "revise_validate") if any(gold[(c, a)] for c in C)}
    enc_rate = {a: round(float(np.mean([cell[(c, a)][1]["success"] for c in C if gold[(c, a)]])), 4) for a in gold_rate}

    def cost(a):
        rr = [r for c in C for r in cell[(c, a)].values()]
        return {k: round(float(np.mean([r.get(k, 0) for r in rr])), 5) for k in
                ("usd", "tokens", "calls", "tool_calls", "tool_errors", "seconds")} | {"runs": len(rr)}
    coord_usd = {n: round(float(np.mean([dec[(n, c)]["usd"] for c in C if (n, c) in dec] or [0])), 6)
                 for n in ("full_history", "living_spec")}
    unparsed = {n: sum((dec.get((n, c), {}).get("rationale") or "").startswith("[unparsed]") for c in C)
                for n in ("full_history", "living_spec")}

    per_change = []
    for i, c in enumerate(C):
        ch = changes[c]
        per_change.append({"change_id": c, "task_id": tasks[i], "change_type": ch.change_type, "probe": ch.probe,
                           "plan_valid_after": ch.plan_valid_after,
                           **{f"succ_{a}": round(outcome(c, a)[0], 3) for a in ACTS},
                           **{f"reps_{a}": len(cell[(c, a)]) for a in LLM_ACTS},
                           **{f"usd_{a}": round(outcome(c, a)[1], 5) for a in LLM_ACTS},
                           **{f"dec_{n}": dec.get((n, c), {}).get("action") for n in COORDS},
                           **{f"gold_{a}": round(float(np.mean([r["success"] for r in gold[(c, a)].values()])), 3)
                              if gold[(c, a)] else None for a in ("retrieve_validate", "revise_validate")}})
    per_task = []
    for t in sorted(set(tasks)):
        idx = [i for i, x in enumerate(tasks) if x == t]
        hs = [c for c in ckpts.values() if scen[c["scenario_id"]].task_id == t]
        per_task.append({"task_id": t, "route": scen[hs[0]["scenario_id"]].route, "histories": len(hs),
                         "initial_valid": sum(c["initial"]["valid"] for c in hs), "changes": len(idx),
                         "harmless": int(valid[idx].sum()),
                         **{k: round(float(systems[k]["success"][idx].mean()), 3) for k in
                            ("always_continue", "always_retrieve_validate", "always_revise_validate",
                             "always_existing_team", "dependency_rule", "full_history", "living_spec",
                             "best_tested_success_cross_fit") if k in systems}})

    retrieve_near_optimal = summary["always_retrieve_validate"]["success"] >= \
        summary["best_tested_success_in_sample"]["success"] - 0.02
    go = (headroom["success_cross_fit"]["lo"] > 0.03 and len(corr) > 0 and len(base_beaten) / len(corr) >= 0.10)
    report = {
        "predeclared": PREDECLARED, "c0_usd": c0,
        "counts": {"histories": len(ckpts), "initial_valid": sum(c["initial"]["valid"] for c in ckpts.values()),
                   "changes": len(changes), "complete_changes": len(C), "incomplete_changes": incomplete,
                   "harmless": int(valid.sum()), "needs_correction": int((~valid).sum()), "tasks": len(set(tasks))},
        "systems": summary,
        "systems_by_group": {g: {k: round(float(v["success"][m].mean()), 4) for k, v in systems.items()}
                             for g, m in (("harmless", valid), ("needs_correction", ~valid)) if m.any()},
        "headroom": headroom,
        "action_need": {f"{g}|{k}": n for (g, k), n in sorted(need.items())},
        "baseline_beaten_on_correction": {"n": len(base_beaten), "of": len(corr), "examples": base_beaten[:5]},
        "full_information": {"gold_memory": gold_rate, "encoder_memory_same_changes_rep1": enc_rate,
                             "initial_plans_valid": f"{sum(c['initial']['valid'] for c in ckpts.values())}/{len(ckpts)}"},
        "replay_noise": {"all_multi_rep_cells": noise(multi), "extra_rep_subset": noise(extra)},
        "failures": {k: {"n": n, "crosses_handoff": crossing[k], "examples": examples[k]} for k, n in failures.most_common()},
        "errors": dict(errors),
        "cost": {"per_action": {a: cost(a) for a in LLM_ACTS},
                 "per_initial_run_usd": round(float(np.mean([c["initial"]["usd"] for c in ckpts.values()])), 5),
                 "encoder_usd_per_history": round(float(np.mean([c["budget"].get("encoder_usd", 0) for c in ckpts.values()])), 6),
                 "coordinator_decision_usd": coord_usd, "coordinator_unparsed": unparsed,
                 "ledger": get_ledger().summary()},
        "verdict": {"retrieve_validate_near_optimal_on_success": bool(retrieve_near_optimal),
                    "go_learned_acquisition": bool(go),
                    "go_if_J_primary": bool(headroom["J_cross_fit"]["lo"] > 0.05)},
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "pilot_headroom.json").write_text(json.dumps(report, indent=1, default=str))
    for name, table in (("pilot_changes.csv", per_change), ("pilot_tasks.csv", per_task)):
        if table:
            with open(OUT / name, "w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=list(table[0]))
                w.writeheader()
                w.writerows(table)
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("plan", "run", "analyze"))
    ap.add_argument("--tasks", type=int, default=21, help="dev source tasks (2 histories each)")
    ap.add_argument("--reps", type=int, default=2)
    ap.add_argument("--extra-changes", type=int, default=24)
    ap.add_argument("--extra-reps", type=int, default=4)
    ap.add_argument("--project-usd", type=float, default=0.25, help="per-history cap; branches resume with the rest")
    ap.add_argument("--max-usd", type=float, help="hard cap for THIS invocation (required for run)")
    ap.add_argument("--workers", type=int, default=6)
    args = ap.parse_args(argv)
    store = Store()
    if args.cmd == "plan":
        n = len({s.task_id for s in dev_scenarios(store, args.tasks)}) or args.tasks
        print(json.dumps(plan_cost(n, args.reps, args.extra_changes, args.extra_reps), indent=1))
        return
    if args.cmd == "run":
        if args.max_usd is None:
            raise SystemExit("--max-usd is required: the pilot never runs without an explicit cap")
        ledger = get_ledger()
        ledger.cap_usd = min(ledger.cap_usd, ledger.spent_usd + args.max_usd)
        scenarios = dev_scenarios(store, args.tasks)
        if not scenarios:
            raise SystemExit("no dev scenarios in the store; run `python -m recover.pipeline data` first")
        (OUT).mkdir(parents=True, exist_ok=True)
        (OUT / "predeclared.json").write_text(json.dumps(PREDECLARED, indent=1))
        print(json.dumps(plan_cost(len({s.task_id for s in scenarios}), args.reps, args.extra_changes, args.extra_reps)))
        from recover.pipeline import _parallel
        _parallel(scenarios, lambda s: run_history(store, s, args.reps, args.project_usd), args.workers, "pilot")
        run_extra(store, scenarios, args.extra_changes, args.reps, args.extra_reps, args.workers)
    report = analyze(store)
    print(json.dumps({k: report[k] for k in ("counts", "systems", "headroom", "verdict")}, indent=1, default=str))


if __name__ == "__main__":
    main()
