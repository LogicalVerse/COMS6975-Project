"""Analysis. `run_tuning` reads train data only; `run_final` is the sealed, one-time evaluation on the final split."""
import json
import statistics
from collections import Counter
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from recover import config, freeze
from recover.data.travelplanner import is_dev
from recover.eval.metrics import (REPORT_REP, cluster_bootstrap_diff, evaluate, oracle_actions,
                                  two_way_bootstrap_diff)
from recover.learn.acquisition import STRATEGIES, Simulator
from recover.learn.bank import build_bank, subset
from recover.learn.models import fit_controllers
from recover.memory.state import PREDICATES

RESULTS = config.DATA_DIR / "results"
SOURCES = ("encoder", "gold")   # encoder = frozen encoder (primary); gold = hidden-spec memory (diagnostic only)
CONTROLLERS = ("flat", "flat_k", "mealy")
GRID = {"TREE_MAX_DEPTH": (3, 4, 6), "TREE_MIN_LEAF": (1, 3, 5)}
MEALY_GRID = (0.001, 0.0025, 0.005, 0.01, 0.02)


def _rate(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")


def _outcome_rule(store):
    """Predeclared: below MIN_PILOT_SUCCESSES existing-team pilot successes, use constraint satisfaction."""
    team = [r for r in store.get_replays() if r["action"] == "existing_team" and store_split(store, r["scenario_id"]) == "train"]
    return bool(team) and sum(r["success"] for r in team) < config.MIN_PILOT_SUCCESSES, sum(r["success"] for r in team)


def store_split(store, scenario_id, _cache={}):
    if scenario_id not in _cache:
        for s in store.get_scenarios():
            _cache[s.scenario_id] = s.split
    return _cache.get(scenario_id)


def competence(store, runs, split):
    rs = [runs[s.scenario_id] for s in store.get_scenarios(split) if s.scenario_id in runs]
    return {"ran": len(rs), "valid_initial_plan": _rate(r["valid"] for r in rs),
            "median_initial_usd": statistics.median([r["usd"] for r in rs]) if rs else None}


def fidelity():
    path = RESULTS / "fidelity.json"
    if not path.exists():
        return None
    f = json.loads(path.read_text())
    restored = [r for v in f.values() for r in v["restored"]]
    return {"checkpoints": len(f), "original_valid": _rate(v["original_valid"] for v in f.values()),
            "restored_valid": _rate(r["valid"] for r in restored),
            "restored_same_plan_as_original": _rate(r["plan"] == v["original_plan"] for v in f.values() for r in v["restored"]),
            "restored_reps_agree": _rate(v["restored"][0]["plan"] == v["restored"][1]["plan"] for v in f.values())}


def headroom(bank):
    orc = oracle_actions(bank)
    n = range(len(orc))
    fixed = {a: float(np.mean([bank.J(c, a, REPORT_REP) for c in n])) for a in config.ACTIONS}
    best = min(fixed, key=fixed.get)
    return {"contexts": len(orc), "oracle_action_mix": dict(Counter(orc)), "fixed_action_J": fixed, "best_fixed_action": best,
            "gap_best_fixed_minus_oracle": cluster_bootstrap_diff(bank.task_ids, [bank.J(c, best, REPORT_REP) for c in n],
                                                                  [bank.J(c, a, REPORT_REP) for c, a in enumerate(orc)]),
            "success_by_action": {a: _rate(bank.outcome(c, a, REPORT_REP)["success"] for c in n) for a in config.ACTIONS},
            "completed_by_action": {a: _rate(bank.outcome(c, a, REPORT_REP).get("completed", True) for c in n) for a in config.ACTIONS},
            "replicate_agreement": _rate(bank.outcome(c, a, 1)["success"] == bank.outcome(c, a, 2)["success"]
                                         for c in n for a in ("retrieve_validate", "revise_validate")),
            "valid_after_rate": _rate(bank.valid_after)}


def encoder_audit(store, split):
    from collections import defaultdict
    from recover.memory.encoder import audit
    acc = defaultdict(list)
    missing = 0
    for x in store.get_scenarios(split):
        recs = store.get_records(x.scenario_id)
        if not recs:
            missing += 1
            continue
        for k, ok in audit(x, recs).items():
            acc[f"{k.split(':')[1]}({'A' if k.split(':')[0] == x.travelers[0].name else 'B'})"].append(ok)
    return {"histories_without_records": missing, "accuracy": {k: _rate(v) for k, v in sorted(acc.items())}}


# --- tuning (train data only) -----------------------------------------------------------------------------------

def _split_dev(train):
    dev_tasks = {t for t in set(train.task_ids) if is_dev(train.meta["routes"][t])}
    pool = [c for c, t in enumerate(train.task_ids) if t not in dev_tasks]
    dev = [c for c, t in enumerate(train.task_ids) if t in dev_tasks]
    return subset(train, pool), subset(train, dev)


def run_tuning(store, n_fits=5):
    """Pick tree and Mealy hyperparameters: fit on the train pool, score on dev. Touches no final-split data."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
    use_sat, pilot = _outcome_rule(store)
    train = build_bank(store, "train", runs, use_sat)
    pool, dev = _split_dev(train)
    print(f"train {len(train.change_ids)} contexts -> pool {len(pool.change_ids)}, dev {len(dev.change_ids)}")

    def dev_J(name):
        return float(np.mean([evaluate(dev, fit_controllers(pool, pool.nodes(), seed=s)[name].act(dev.X))["summary"]["J"]
                              for s in range(n_fits)]))

    scores = {}
    for depth in GRID["TREE_MAX_DEPTH"]:
        for leaf in GRID["TREE_MIN_LEAF"]:
            config.TREE_MAX_DEPTH, config.TREE_MIN_LEAF = depth, leaf
            scores[(depth, leaf)] = dev_J("flat")
    depth, leaf = min(scores, key=scores.get)
    config.TREE_MAX_DEPTH, config.TREE_MIN_LEAF = depth, leaf
    gains = {}
    for gain in MEALY_GRID:
        config.MEALY_MIN_GAIN = gain
        gains[gain] = dev_J("mealy")
    best_gain = min(gains, key=gains.get)
    config.MEALY_MIN_GAIN = best_gain
    tuned = {"TREE_MAX_DEPTH": depth, "TREE_MIN_LEAF": leaf, "MEALY_MIN_GAIN": best_gain}
    config.TUNED_PATH.write_text(json.dumps(tuned, indent=2))
    report = {"outcome": "satisfaction" if use_sat else "success", "existing_team_pilot_successes": pilot, "tuned": tuned,
              "dev_scores_flat": {str(k): v for k, v in scores.items()}, "dev_scores_mealy": {str(k): v for k, v in gains.items()},
              "competence_train": competence(store, runs, "train"), "fidelity": fidelity(),
              "headroom_train": headroom(train), "encoder_audit_train": encoder_audit(store, "train")}
    (RESULTS / "tuning.json").write_text(json.dumps(report, indent=1, default=float))
    print(json.dumps(report, indent=1, default=float))
    return report


# --- final evaluation ---------------------------------------------------------------------------------------------

def baseline_systems(store, final, use_sat):
    systems = {}
    for a in config.ACTIONS:
        systems[f"always_{a}"] = evaluate(final, [a] * len(final.change_ids))
    systems["oracle"] = evaluate(final, oracle_actions(final))
    dec = {d["key"]: d for d in store.get_decisions()}
    sid_of = {c.change_id: c.scenario_id for c in store.get_changes()}
    per_scen = Counter(sid_of[c] for c in final.change_ids)
    for system in ("full_history", "living_spec"):
        keys = [f"{system}|{c}" for c in final.change_ids]
        if all(k in dec for k in keys):
            extra = [dec[k]["usd"] for k in keys]
            if system == "living_spec":
                extra = [e + dec[f"spec_doc|{sid_of[c]}"]["usd"] / per_scen[sid_of[c]] for e, c in zip(extra, final.change_ids)]
            systems[system] = evaluate(final, [dec[k]["action"] for k in keys], extra)
    team = [final.outcomes.get((c, "existing_team", 1)) for c in range(len(final.change_ids))]
    if all(team):
        J = np.array([1 - (o["satisfaction"] if use_sat else o["success"]) + config.LAMBDA * o["usd"] / final.norm_usd for o in team])
        valid = np.array(final.valid_after)
        systems["existing_team"] = {"per_context": {"J": J}, "summary": {
            "J": J.mean(), "success": _rate(o["success"] for o in team),
            "cost": float(np.mean([o["usd"] for o in team]) / final.norm_usd),
            "unnecessary_intervention": float(np.mean([o["plan_changed"] for o, v in zip(team, valid) if v])) if valid.any() else float("nan")}}
    return systems, sid_of


def _seed_job(job):
    """One strategy x seed learning curve (runs in a worker process)."""
    train, final, strategy, seed, rate = job
    sim = Simulator(train, strategy, seed, cpu_usd_per_hour=rate)
    rows = {}
    for frac in config.BUDGET_FRACTIONS:
        labeled = sim.run_until(frac * sim.total_cost)
        for name, ctrl in fit_controllers(train, labeled, seed=seed).items():
            ev = evaluate(final, ctrl.act(final.X))
            rows[(name, frac)] = {"J_per_context": ev["per_context"]["J"], "J": ev["summary"]["J"], "success": ev["summary"]["success"],
                                  "labels": len(set(labeled)), "memory": ctrl.memory_size(), "spent_frac": sim.spent / sim.total_cost}
    return strategy, seed, rows, sim.overhead_s


def acquisition_curves(train, final, seeds, strategies=STRATEGIES, rate=config.CPU_USD_PER_HOUR):
    jobs = [(train, final, st, seed, rate) for st in strategies for seed in range(seeds)]
    if config.ANALYSIS_WORKERS > 1 and len(jobs) > 1:
        with ProcessPoolExecutor(max_workers=config.ANALYSIS_WORKERS) as pool:
            done = list(pool.map(_seed_job, jobs))
    else:
        done = [_seed_job(j) for j in jobs]
    curves, overhead = {}, {}
    for strategy, seed, rows, over in done:
        overhead.setdefault(strategy, []).append(over)
        for (name, frac), row in rows.items():
            curves.setdefault((strategy, name, frac), []).append(row)
    return curves, {k: float(np.mean(v)) for k, v in overhead.items()}


def auc_matrix(curves, strategy, ctrl):
    """Array (seeds, contexts): held-out J averaged over budget fractions below 1.0 (the pre-declared estimand)."""
    fracs = [f for f in config.BUDGET_FRACTIONS if f < 1.0]
    return np.mean([[r["J_per_context"] for r in curves[(strategy, ctrl, f)]] for f in fracs], axis=0)


def analyze_source(store, runs, use_sat, source, seeds, baselines, sid_of):
    train = build_bank(store, "train", runs, use_sat, source)
    final = build_bank(store, "final", runs, use_sat, source)
    out, systems = {}, dict(baselines)
    encoder_usd = _encoder_usd_per_context(store, final, sid_of)
    fits = [fit_controllers(train, train.nodes(), seed=s) for s in range(seeds)]
    per_seed = {}
    for name in CONTROLLERS:
        evals = [evaluate(final, f[name].act(final.X), encoder_usd) for f in fits]
        per_seed[name] = np.array([e["per_context"]["J"] for e in evals])
        keys = [k for k, v in evals[0]["summary"].items() if isinstance(v, (int, float, np.floating))]
        summary = {k: float(np.nanmean([e["summary"][k] for e in evals])) for k in keys}
        summary["memory_predicates"] = float(np.mean([f[name].memory_size() for f in fits]))
        systems[f"learned_{name}"] = {"summary": summary}
    out["learned"] = {k: systems[k]["summary"] for k in systems if k.startswith("learned_")}
    out["actions"] = {f"learned_{name}": [Counter(votes).most_common(1)[0][0] for votes in zip(*[f[name].act(final.X) for f in fits])]
                      for name in ("flat", "mealy")}
    out["mealy_controller"] = fits[0]["mealy"].describe()
    out["mealy_retained"] = [PREDICATES[p] for p in fits[0]["mealy"].used]
    if source == "encoder":
        out["online_consistent"] = _online_check(fits[0]["mealy"], store, final, runs)
    out["learned_vs_baselines"] = {
        f"learned_{l}_minus_{b}": two_way_bootstrap_diff(final.task_ids, per_seed[l],
                                                         np.tile(baselines[b]["per_context"]["J"], (seeds, 1)))
        for l in ("flat", "mealy") for b in baselines}
    curves, overhead = acquisition_curves(train, final, seeds)
    out["overhead_s_per_seed"] = overhead
    out["curves"] = {ctrl: {st: {f: {"J": float(np.mean([r["J"] for r in curves[(st, ctrl, f)]])),
                                     "J_sd_seeds": float(np.std([r["J"] for r in curves[(st, ctrl, f)]])),
                                     "J_seeds": [float(r["J"]) for r in curves[(st, ctrl, f)]],
                                     "success": float(np.mean([r["success"] for r in curves[(st, ctrl, f)]])),
                                     "labels": float(np.mean([r["labels"] for r in curves[(st, ctrl, f)]]))}
                                 for f in config.BUDGET_FRACTIONS} for st in STRATEGIES} for ctrl in CONTROLLERS}
    out["auc"] = {ctrl: {st: float(auc_matrix(curves, st, ctrl).mean()) for st in STRATEGIES} for ctrl in CONTROLLERS}
    out["auc_tests"] = {ctrl: {f"decision_minus_{o}": two_way_bootstrap_diff(final.task_ids, auc_matrix(curves, "decision", ctrl),
                                                                             auc_matrix(curves, o, ctrl))
                               for o in ("random", "uncertainty", "passive")} for ctrl in CONTROLLERS}
    out["budget_tests"] = {ctrl: {f: two_way_bootstrap_diff(final.task_ids, [r["J_per_context"] for r in curves[("decision", ctrl, f)]],
                                                            [r["J_per_context"] for r in curves[("random", ctrl, f)]])
                                  for f in config.BUDGET_FRACTIONS if f < 1.0} for ctrl in ("flat", "mealy")}
    if source == "encoder":
        expensive, _ = acquisition_curves(train, final, seeds, strategies=("decision",), rate=config.CPU_USD_PER_HOUR_SENSITIVITY)
        out["overhead_sensitivity"] = {
            "usd_per_cpu_hour": config.CPU_USD_PER_HOUR_SENSITIVITY,
            "flat_decision_minus_random": two_way_bootstrap_diff(final.task_ids, auc_matrix(expensive, "decision", "flat"),
                                                                 auc_matrix(curves, "random", "flat"))}
    return out


def context_table(store, final):
    """One row per final-split change point, for figures: labels, oracle action, baseline choices, action outcomes."""
    changes = {c.change_id: c for c in store.get_changes()}
    scen = {s.scenario_id: s for s in store.get_scenarios("final")}
    dec = {d["key"]: d["action"] for d in store.get_decisions()}
    oracle = oracle_actions(final)
    rows = []
    for c, cid in enumerate(final.change_ids):
        ch = changes[cid]
        s = scen[ch.scenario_id]
        rows.append({"change_id": cid, "task_id": s.task_id, "change_type": ch.change_type, "probe": ch.probe,
                     "pair_type": s.pair_type, "variant": s.variant, "plan_valid_after": ch.plan_valid_after,
                     "oracle": oracle[c], "full_history": dec.get(f"full_history|{cid}"), "living_spec": dec.get(f"living_spec|{cid}"),
                     "success": {a: bool(final.outcome(c, a, REPORT_REP)["success"]) for a in config.ACTIONS},
                     "usd": {a: final.outcome(c, a, REPORT_REP)["usd"] for a in config.ACTIONS},
                     "existing_team_success": bool(final.outcomes.get((c, "existing_team", 1), {}).get("success"))})
    return rows


def error_analysis(store):
    """Why recoveries fail on the final split: did not finish, invented flight, or a hard constraint violated."""
    from recover.tasks import checker
    from recover.tasks.generator import spec_after
    changes = {c.change_id: c for c in store.get_changes()}
    scen = {s.scenario_id: s for s in store.get_scenarios("final")}
    cats = {}
    for r in store.get_replays():
        a = r["action"]
        if r["success"] or a == "continue" or "@" in a or r["scenario_id"] not in scen:
            continue
        ch = changes[r["change_id"]]
        if not r["completed"]:
            cat = "did_not_finish:" + ("horizon" if len(r["path"] or []) > config.HORIZON_TRANSITIONS else "stall")
        else:
            table = checker.load_table(ch.table_path)
            bad = [d for d in checker.check_plan(r["plan"], spec_after(scen[r["scenario_id"]], ch), table)["detail"] if not d[2]]
            if any(d[1] == "assigned" and r["plan"].get(d[0]) and r["plan"][d[0]] not in table for d in bad):
                cat = "invented_or_cancelled_flight"
            elif any(d[1] == "assigned" for d in bad):
                cat = "traveler_missing"
            else:
                cat = "violates:" + ",".join(sorted({d[1] for d in bad}))
        cats.setdefault(f"{a}|{ch.change_type}", Counter())[cat] += 1
    return {k: dict(v) for k, v in sorted(cats.items())}


def run_final(store, seeds=config.ACQ_SEEDS, sources=SOURCES):
    freeze.require_frozen()
    freeze.require_unsealed()
    RESULTS.mkdir(parents=True, exist_ok=True)
    runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
    use_sat, pilot = _outcome_rule(store)
    train = build_bank(store, "train", runs, use_sat)
    final = build_bank(store, "final", runs, use_sat)
    report = {"config_hash": config.config_hash(), "outcome": "satisfaction" if use_sat else "success",
              "existing_team_pilot_successes": pilot, "seeds": seeds, "train_contexts": len(train.change_ids),
              "final_contexts": len(final.change_ids), "final_tasks": len(set(final.task_ids)),
              "tuned": json.loads(config.TUNED_PATH.read_text()) if config.TUNED_PATH.exists() else {}}
    print(f"train {len(train.change_ids)} contexts, final {len(final.change_ids)} contexts", flush=True)
    report["competence_final"] = competence(store, runs, "final")
    report["headroom_final"] = headroom(final)
    report["encoder_audit_final"] = encoder_audit(store, "final")
    baselines, sid_of = baseline_systems(store, final, use_sat)
    report["systems"] = {k: v["summary"] for k, v in baselines.items()}
    report["errors"] = error_analysis(store)
    report["contexts"] = context_table(store, final)
    report["sources"] = {}
    for source in sources:
        print(f"-- memory source {source}", flush=True)
        report["sources"][source] = analyze_source(store, runs, use_sat, source, seeds, baselines, sid_of)
    primary = report["sources"]["encoder"]["auc_tests"]["flat"]["decision_minus_random"]
    report["primary"] = {**primary, "supported": primary["hi"] < 0}
    from recover.ledger import get_ledger
    report["spend"] = get_ledger().summary()
    path = RESULTS / "final_report.json"
    path.write_text(json.dumps(report, indent=1, default=float))
    freeze.seal(path)
    print_report(report)
    return report


def _encoder_usd_per_context(store, bank, sid_of):
    from recover.ledger import get_ledger
    per_scen = {}
    path = get_ledger().path
    if path.exists():
        for line in open(path):
            e = json.loads(line)
            if e["purpose"] == "encoder":
                sid = e["tag"].split(":")[1]
                per_scen[sid] = per_scen.get(sid, 0.0) + e["usd"]
    counts = Counter(sid_of[c] for c in bank.change_ids)
    return [per_scen.get(sid_of[c], 0.0) / counts[sid_of[c]] for c in bank.change_ids]


def _online_check(mealy, store, bank, runs):
    """Feed events in order (session-1 records, session-2 records, then the change) through the Mealy update rule,
    using at each step only information available by then, and check the final output equals the batch decision."""
    from recover.memory.state import compute_predicates, observe_change
    from recover.tasks import checker
    changes = {c.change_id: c for c in store.get_changes()}
    scen = {s.scenario_id: s for s in store.get_scenarios("final")}
    no_change = {"kind": "cancel", "flight_number": None, "new_arrival": None, "new_price": None, "requirement": None}
    batch = mealy.act(bank.X)
    agree = []
    for i, cid in enumerate(bank.change_ids):
        ch = changes[cid]
        s = scen[ch.scenario_id]
        plan, table0 = runs[s.scenario_id]["plan"], checker.load_table(s.table_path)
        state = mealy.initial_state()
        for session in (1, 2):
            state = mealy.step(state, compute_predicates(store.get_records(s.scenario_id, max_session=session), plan, table0, no_change))
        state = mealy.step(state, compute_predicates(store.get_records(s.scenario_id, max_session=2), plan, table0, observe_change(ch)))
        agree.append(mealy.output(state) == batch[i])
    return _rate(agree)


def print_report(r):
    p = r["primary"]
    print(f"\n==== PRIMARY: decision minus random, flat controller, encoder memory, mean J over budgets < 1.0 ====\n"
          f"{p['mean']:+.4f} [{p['lo']:+.4f}, {p['hi']:+.4f}]  supported={p['supported']}")
    print(f"\noutcome: {r['outcome']} | final {r['final_contexts']} contexts from {r['final_tasks']} tasks | seeds {r['seeds']}")
    print("\n==== GATES ====")
    print(json.dumps({k: r[k] for k in ("competence_final", "headroom_final", "encoder_audit_final")}, indent=1, default=float))
    systems = dict(r["systems"])
    for src, res in r["sources"].items():
        for k, v in res["learned"].items():
            systems[f"{k}[{src}]"] = v
    print("\n==== FINAL-SPLIT SYSTEMS (J lower is better) ====")
    for k, v in sorted(systems.items(), key=lambda kv: kv[1]["J"]):
        print(f"{k:30s} J={v['J']:.3f} success={v['success']:.3f} cost={v['cost']:.3f} "
              f"unnecessary={v.get('unnecessary_intervention', float('nan')):.3f} "
              f"{('mem=%.1f' % v['memory_predicates']) if 'memory_predicates' in v else ''}")
    for src, res in r["sources"].items():
        print(f"\n==== MEMORY SOURCE {src} ====")
        print("Mealy retained:", res["mealy_retained"], "| online-consistent:", res.get("online_consistent"))
        print(res["mealy_controller"])
        print("mean J over budgets < 1.0:", json.dumps(res["auc"]))
        print("overhead CPU s per seed:", json.dumps(res["overhead_s_per_seed"]))
        for ctrl, strategies in res["curves"].items():
            print(f"-- {ctrl}")
            for st, by in strategies.items():
                print(f"   {st:12s} " + "  ".join(f"{f}:{v['J']:.3f}" for f, v in by.items()))
        print("decision minus others (two-way 95% CI; negative favours decision-aware):")
        for ctrl, tests in res["auc_tests"].items():
            for name, v in tests.items():
                print(f"  {ctrl:7s}{name:28s} {v['mean']:+.4f} [{v['lo']:+.4f},{v['hi']:+.4f}]")
        print("decision minus random by budget:")
        for ctrl, by in res["budget_tests"].items():
            print(f"  {ctrl:7s}" + "  ".join(f"{f}:{v['mean']:+.3f}[{v['lo']:+.3f},{v['hi']:+.3f}]" for f, v in by.items()))
        if "overhead_sensitivity" in res:
            print("overhead sensitivity:", json.dumps(res["overhead_sensitivity"], default=float))
        print("learned minus baselines (two-way 95% CI):")
        for name, v in res["learned_vs_baselines"].items():
            print(f"  {name:46s} {v['mean']:+.3f} [{v['lo']:+.3f},{v['hi']:+.3f}]")
    print("\n==== RECOVERY FAILURES ====")
    for k, v in r["errors"].items():
        print(f"  {k:36s} {v}")
    print(f"\nspend: ${r['spend']['spent_usd']:.3f}")
