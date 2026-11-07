"""End-to-end pipeline. Every stage is resumable: finished work is detected in the store and skipped.

    python -m recover.pipeline data                  # TravelPlanner -> scenarios (both splits)
    python -m recover.pipeline initial  --split train   # team plans each history from scratch (+ checkpoints)
    python -m recover.pipeline encode   --split train   # memory records from sessions 1-2
    python -m recover.pipeline changes  --split train   # change events + compact working state at each change
    python -m recover.pipeline bank     --split train   # replay every action x replicate from each checkpoint
    python -m recover.pipeline baselines                # final split: existing team runs + LLM coordinators
    python -m recover.pipeline fidelity                 # restore mid-run checkpoints and compare outcomes
    python -m recover.pipeline memory2  --split train   # gold-memory diagnostic working states
    python -m recover.pipeline tune                     # train-only gates; pick hyperparameters on the dev split
    python -m recover.pipeline freeze                   # fingerprint everything; unlocks the final split
    python -m recover.pipeline final                    # the sealed, one-time final analysis
    python -m recover.pipeline status                   # spend and progress
"""
import argparse
import json
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

from recover import config, freeze
from recover.ledger import BudgetExceeded, get_ledger
from recover.memory.store import Store


def _parallel(jobs, fn, workers, label):
    done = failed = 0
    stop = False
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(fn, job): job for job in jobs}
        for fut in as_completed(futures):
            try:
                fut.result()
                done += 1
            except BudgetExceeded as e:
                if not stop:
                    print(f"[{label}] STOPPED: {e}")
                stop = True
                for f in futures:
                    f.cancel()
            except Exception:
                failed += 1
                job = futures[fut]
                desc = getattr(job, "scenario_id", None) or (
                    [getattr(x, "change_id", getattr(x, "scenario_id", x)) for x in job if not isinstance(x, dict)]
                    if isinstance(job, tuple) else job)
                print(f"[{label}] job {desc} failed: {traceback.format_exc(limit=2).strip().splitlines()[-1]}")
            if (done + failed) % 10 == 0:
                print(f"[{label}] {done + failed}/{len(jobs)} (failed {failed})  spent ${get_ledger().spent_usd:.3f}",
                      flush=True)
    print(f"[{label}] finished: {done} ok, {failed} failed, spent so far ${get_ledger().spent_usd:.3f}")


def stage_data(store, args):
    from recover.data import travelplanner as tp
    from recover.tasks.generator import generate_scenarios
    tp.download()
    all_tasks = tp.load_tasks()
    if config.DATA_SOURCE == "database":
        # Routes used by the earlier passes (or in the query files) are excluded, so every task here is unseen.
        tp.download_database()
        tasks = tp.load_database_tasks(exclude_routes={t.route for t in all_tasks})
        splits = tp.make_database_splits(tasks, args.tasks or config.N_TASKS_PER_SPLIT, config.N_FINAL_TASKS)
        for split, scenarios in generate_scenarios(splits).items():
            for s in scenarios:
                store.put_scenario(s)
            print(f"{split}: {len(scenarios)} histories from {len(splits[split])} database tasks")
        return
    splits = tp.make_splits(all_tasks, n_per_split=args.tasks or config.N_TASKS_PER_SPLIT, n_final=config.N_FINAL_TASKS)
    burned = {t.route for t in splits.pop("heldout")}   # first-pass held-out routes are never used again
    if burned & {t.route for t in splits["final"]}:
        raise RuntimeError("final split overlaps the burned held-out routes")
    for split, scenarios in generate_scenarios(splits).items():
        for s in scenarios:
            store.put_scenario(s)
        print(f"{split}: {len(scenarios)} histories from {len(splits[split])} tasks")


def _scenarios(store, args):
    if args.split == "final":
        freeze.require_frozen()
    sc = store.get_scenarios(args.split)
    if args.limit:
        pairs = sorted({s.pair_id for s in sc})[:args.limit]
        sc = [s for s in sc if s.pair_id in pairs]
    return sc


def _initial_runs(store):
    return {r["scenario_id"]: r for r in store.get_runs("initial")}


def stage_initial(store, args):
    from recover.runtime.actions import run_initial
    done = _initial_runs(store)
    todo = [s for s in _scenarios(store, args) if s.scenario_id not in done]
    _parallel(todo, lambda s: store.put_run(run_initial(s)), args.workers, "initial")


def stage_encode(store, args):
    from recover.memory.encoder import encode_scenario
    runs = _initial_runs(store)
    todo = [s for s in _scenarios(store, args)
            if runs.get(s.scenario_id, {}).get("valid") and not store.get_records(s.scenario_id)]
    _parallel(todo, lambda s: encode_scenario(store, s), args.workers, "encode")


def stage_changes(store, args):
    from recover.memory.state import compute_predicates, observe_change
    from recover.tasks import checker
    from recover.tasks.generator import generate_changes
    runs = _initial_runs(store)
    n = 0
    for s in _scenarios(store, args):
        run = runs.get(s.scenario_id)
        if not run or not run["valid"] or store.get_changes(s.scenario_id):
            continue
        records = store.get_records(s.scenario_id)
        for ch in generate_changes(s, run["plan"]):
            store.put_change(ch)
            preds = compute_predicates(records, run["plan"], checker.load_table(s.table_path), observe_change(ch))
            store.put_working_state(ch.change_id, s.scenario_id, preds, config.config_hash())
            n += 1
    print(f"changes: {n} new change events")


def stage_memory2(store, args):
    """Gold (hidden-spec) working states: a diagnostic upper bound on encoding, stored as '<change_id>|gold'."""
    from recover.memory.encoder import gold_records
    from recover.memory.state import compute_predicates, observe_change
    from recover.tasks import checker
    runs = _initial_runs(store)
    for s in _scenarios(store, args):
        if not runs.get(s.scenario_id, {}).get("valid"):
            continue
        table0, gold = checker.load_table(s.table_path), gold_records(s)
        for ch in store.get_changes(s.scenario_id):
            preds = compute_predicates(gold, runs[s.scenario_id]["plan"], table0, observe_change(ch))
            store.put_working_state(f"{ch.change_id}|gold", s.scenario_id, preds, config.config_hash())


ABLATIONS = {   # variant -> (team file, worker context, model override, held-out pairs)
    "summarized": ("flight_team.json", "summarized", None, 12),
    "role_scoped": ("flight_team.json", "role_scoped", None, 12),
    "solo": ("solo_agent.json", "full", None, 12),
    "gpt-4o": ("flight_team.json", "full", "gpt-4o", 5),
}


def stage_ablations(store, args):
    """Matched ablations on the first N held-out pairs. Context and model variants restore the SAME checkpoints as
    the main bank (so contexts are identical); the solo arm plans from scratch with one agent, then recovers.
    Rows are stored with action names like 'revise_validate@summarized' and never enter the main bank."""
    import os
    from recover.runtime.actions import replay_key, run_action, run_initial
    from recover.runtime.mas import load_team, TEAM_PATH
    variants = args.variant.split(",") if args.variant else list(ABLATIONS)
    args.split = "final"
    for variant in variants:
        team_file, context, model, pairs = ABLATIONS[variant]
        if model:
            os.environ["METAAGENT_MODEL"] = model
        spec = load_team(os.path.join(os.path.dirname(TEAM_PATH), team_file))
        args.limit = pairs
        scen = _scenarios(store, args)
        runs = _initial_runs(store)
        label = f"@{variant}"
        if variant == "solo":
            done = {r["scenario_id"] for r in store.get_runs("initial@solo")}
            _parallel([s for s in scen if s.scenario_id not in done],
                      lambda s: store.put_run(run_initial(s, spec, run_prefix="initial@solo")), args.workers, "solo:initial")
            solo_runs = {r["scenario_id"]: r for r in store.get_runs("initial@solo")}
        jobs = []
        for s in scen:
            if not runs.get(s.scenario_id, {}).get("valid"):
                continue
            base = runs[s.scenario_id]
            if variant == "solo":
                if not solo_runs.get(s.scenario_id, {}).get("valid") or solo_runs[s.scenario_id]["plan"] != base["plan"]:
                    continue   # recovery is only comparable from the same plan (changes target that plan)
                base = solo_runs[s.scenario_id]
            for ch in store.get_changes(s.scenario_id):
                for a in ("retrieve_validate", "revise_validate"):
                    if not store.has_replay(replay_key(ch.change_id, a, 1, spec, label)):
                        jobs.append((s, base, ch, a))
        entry = {"retrieve_validate": "1", "revise_validate": "1"} if variant == "solo" else None
        print(f"ablation {variant}: {len(jobs)} replays")
        _parallel(jobs, lambda j: store.put_replay(run_action(store, j[0], j[1], j[2], j[3], 1, spec, entry=entry,
                                                              label=label, context=context)),
                  args.workers, f"ablation:{variant}")
        os.environ.pop("METAAGENT_MODEL", None) if model else None
        os.environ.setdefault("METAAGENT_MODEL", config.MODEL)


def stage_bank(store, args):
    from recover.runtime.actions import replay_key, run_action
    from recover.runtime.mas import load_team
    spec = load_team()
    runs = _initial_runs(store)
    actions = args.actions.split(",") if args.actions else list(config.ACTIONS)
    jobs = []
    for s in _scenarios(store, args):
        run = runs.get(s.scenario_id)
        if not run or not run["valid"]:
            continue
        for ch in store.get_changes(s.scenario_id):
            for a in actions:
                for rep in ([1] if a == "continue" else range(1, (args.reps or config.REPLICATES) + 1)):
                    if not store.has_replay(replay_key(ch.change_id, a, rep, spec)):
                        jobs.append((s, run, ch, a, rep))
    print(f"bank: {len(jobs)} replays to run")
    records = {s.scenario_id: store.get_records(s.scenario_id) for s, *_ in jobs}
    _parallel(jobs, lambda j: store.put_replay(run_action(store, j[0], j[1], j[2], j[3], j[4], spec,
                                                          records[j[0].scenario_id])),
              args.workers, "bank")


def stage_baselines(store, args):
    from recover.eval import coordinators as co
    from recover.runtime.actions import replay_key, run_action
    from recover.runtime.mas import load_team
    spec = load_team()
    args.split = "final"
    runs = _initial_runs(store)
    scen = [s for s in _scenarios(store, args) if runs.get(s.scenario_id, {}).get("valid")]
    have = {d["key"] for d in store.get_decisions()}
    team_jobs, coord_jobs = [], []
    for s in scen:
        for ch in store.get_changes(s.scenario_id):
            if not store.has_replay(replay_key(ch.change_id, "existing_team", 1, spec)):
                team_jobs.append((s, runs[s.scenario_id], ch))
            if f"full_history|{ch.change_id}" not in have:
                coord_jobs.append(("full_history", s, ch))
        if f"spec_doc|{s.scenario_id}" not in have:
            coord_jobs.append(("spec_doc", s, None))

    def coord(job):
        system, s, ch = job
        if system == "full_history":
            action, usd, reason = co.full_history_decide(s, runs[s.scenario_id]["plan"], ch)
            store.put_decision({"key": f"full_history|{ch.change_id}", "system": "full_history",
                                "change_id": ch.change_id, "action": action, "usd": usd, "rationale": reason})
        else:
            doc, usd = co.build_living_spec(s)
            store.put_decision({"key": f"spec_doc|{s.scenario_id}", "system": "spec_doc", "change_id": None,
                                "action": None, "usd": usd, "rationale": doc})
            for ch in store.get_changes(s.scenario_id):
                action, d_usd, reason = co.living_spec_decide(doc, runs[s.scenario_id]["plan"], ch, s.table_path)
                store.put_decision({"key": f"living_spec|{ch.change_id}", "system": "living_spec",
                                    "change_id": ch.change_id, "action": action, "usd": d_usd, "rationale": reason})

    _parallel(coord_jobs, coord, args.workers, "coordinators")
    _parallel(team_jobs, lambda j: store.put_replay(run_action(store, j[0], j[1], j[2], "existing_team", 1, spec)),
              args.workers, "existing_team")


def stage_fidelity(store, args):
    """Restore the mid-run checkpoint (at the Planner) twice and finish the run; compare with the original."""
    from recover.runtime.mas import CheckpointableMAS, load_team, parse_plan
    from recover.tasks import checker
    spec = load_team()
    args.split = "train"
    runs = _initial_runs(store)
    scen = [s for s in _scenarios(store, args) if runs.get(s.scenario_id, {}).get("mid_snapshot")][:args.n]
    out_path = config.DATA_DIR / "results" / "fidelity.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    results = json.loads(out_path.read_text()) if out_path.exists() else {}

    def job(s):
        run = runs[s.scenario_id]
        res = []
        for rep in (1, 2):
            snap = run["mid_snapshot"]
            mas = CheckpointableMAS.restore(spec, snap)
            with get_ledger().track(f"fidelity:{s.scenario_id}:r{rep}", "fidelity"):
                r = mas.run(snap["next_state"], max_transitions=10, transitions=snap["transitions"])
            plan = parse_plan(r.output, [t.name for t in s.travelers]) if r.completed else {}
            score = checker.check_plan(plan, s.travelers, checker.load_table(s.table_path))
            res.append({"valid": score["success"], "plan": plan})
        results[s.scenario_id] = {"original_valid": run["valid"], "original_plan": run["plan"], "restored": res}

    _parallel([s for s in scen if s.scenario_id not in results], job, args.workers, "fidelity")
    out_path.write_text(json.dumps(results, indent=1))


def stage_tune(store, args):
    from recover.analysis import run_tuning
    run_tuning(store)


def stage_freeze(store, args):
    print(json.dumps(freeze.freeze(args.note), indent=2))


def stage_final(store, args):
    from recover.analysis import run_final
    run_final(store, seeds=args.seeds)


def stage_status(store, args):
    led = get_ledger()
    print(json.dumps(led.summary(), indent=1))
    runs = store.get_runs("initial")
    print(f"initial runs: {len(runs)} ({sum(r['valid'] for r in runs)} valid); changes: {len(store.get_changes())}; "
          f"replays: {len(store.get_replays())}; decisions: {len(store.get_decisions())}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("stage", choices=["data", "initial", "encode", "changes", "bank", "baselines", "fidelity",
                                     "memory2", "ablations", "tune", "freeze", "final", "status"])
    p.add_argument("--split", default="train", choices=["train", "final"])
    p.add_argument("--note", default="", help="freeze: free-text note stored in the manifest")
    p.add_argument("--limit", type=int, default=None, help="only the first N pairs (tasks) of the split")
    p.add_argument("--tasks", type=int, default=None, help="tasks per split for the data stage")
    p.add_argument("--workers", type=int, default=8)
    p.add_argument("--actions", default=None)
    p.add_argument("--reps", type=int, default=None)
    p.add_argument("--n", type=int, default=10, help="checkpoints for the fidelity stage")
    p.add_argument("--seeds", type=int, default=config.ACQ_SEEDS)
    p.add_argument("--variant", default=None, help="ablations: comma-separated subset of " + ",".join(ABLATIONS))
    args = p.parse_args(argv)
    get_ledger()
    store = Store()
    globals()[f"stage_{args.stage}"](store, args)


if __name__ == "__main__":
    sys.exit(main())
