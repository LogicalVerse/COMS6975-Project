"""Analysis: feasibility gates, acquisition comparison, held-out evaluation against baselines, statistics."""
import json
import statistics
from collections import Counter

import numpy as np

from recover import config
from recover.eval.metrics import REPORT_REP, SELECT_REP, cluster_bootstrap_diff, evaluate, oracle_actions
from recover.learn.acquisition import STRATEGIES, Simulator
from recover.learn.bank import build_bank
from recover.learn.models import fit_controllers
from recover.memory.state import PREDICATES

RESULTS = config.DATA_DIR / "results"


def _rate(xs):
    xs = list(xs)
    return sum(xs) / len(xs) if xs else float("nan")


def gates(store, runs, train, heldout):
    out = {}
    for split in ("train", "heldout"):
        sc = store.get_scenarios(split)
        rs = [runs[s.scenario_id] for s in sc if s.scenario_id in runs]
        out[f"competence_{split}"] = {"histories": len(sc), "ran": len(rs), "valid_initial_plan": _rate(r["valid"] for r in rs),
                                      "median_initial_usd": statistics.median([r["usd"] for r in rs]) if rs else None}
    fid = RESULTS / "fidelity.json"
    if fid.exists():
        f = json.loads(fid.read_text())
        restored = [r for v in f.values() for r in v["restored"]]
        out["fidelity"] = {"checkpoints": len(f), "original_valid": _rate(v["original_valid"] for v in f.values()),
                           "restored_valid": _rate(r["valid"] for r in restored),
                           "restored_same_plan_as_original": _rate(r["plan"] == v["original_plan"]
                                                                   for v in f.values() for r in v["restored"]),
                           "restored_reps_agree": _rate(v["restored"][0]["plan"] == v["restored"][1]["plan"]
                                                        for v in f.values())}
    for name, bank in (("train", train), ("heldout", heldout)):
        orc = oracle_actions(bank)
        fixed = {a: np.mean([bank.J(c, a, REPORT_REP) for c in range(len(orc))]) for a in config.ACTIONS}
        best_fixed = min(fixed, key=fixed.get)
        orc_J = [bank.J(c, a, REPORT_REP) for c, a in enumerate(orc)]
        fixed_J = [bank.J(c, best_fixed, REPORT_REP) for c in range(len(orc))]
        agree = [bank.outcome(c, a, 1)["success"] == bank.outcome(c, a, 2)["success"]
                 for c in range(len(orc)) for a in ("retrieve_validate", "revise_validate")]
        succ = {a: _rate(bank.outcome(c, a, REPORT_REP)["success"] for c in range(len(orc))) for a in config.ACTIONS}
        out[f"headroom_{name}"] = {
            "contexts": len(orc), "oracle_action_mix": dict(Counter(orc)), "fixed_action_J": fixed,
            "best_fixed_action": best_fixed, "oracle_differs_from_best_fixed": _rate(a != best_fixed for a in orc),
            "gap_best_fixed_minus_oracle": cluster_bootstrap_diff(bank.task_ids, fixed_J, orc_J),
            "success_by_action": succ, "replicate_agreement": _rate(agree),
            "valid_after_rate": _rate(bank.valid_after)}
    return out


def acquisition_curves(train, heldout, seeds):
    curves = {}
    for strategy in STRATEGIES:
        for seed in range(seeds):
            sim = Simulator(train, strategy, seed)
            for frac in config.BUDGET_FRACTIONS:
                labeled = sim.run_until(frac * sim.total_cost)
                ctrls = fit_controllers(train, labeled, seed=seed)
                for name, ctrl in ctrls.items():
                    ev = evaluate(heldout, ctrl.act(heldout.X))
                    curves.setdefault((strategy, name, frac), []).append(
                        {"seed": seed, "J_per_context": ev["per_context"]["J"].tolist(), **{
                            k: v for k, v in ev["summary"].items() if k != "action_mix"},
                         "labels": len(labeled), "spent_frac": sim.spent / sim.total_cost,
                         "overhead_s": sim.overhead_s, "memory": ctrl.memory_size()})
            print(f"  acquisition {strategy} seed {seed}: overhead {sim.overhead_s:.1f}s", flush=True)
    return curves


SOURCES = ("v1", "v2", "gold")   # v1 = pre-registered encoder (primary); v2 = post-hoc encoder; gold = diagnostic


def baseline_systems(store, heldout, use_sat):
    systems = {}
    for a in config.ACTIONS:
        systems[f"always_{a}"] = evaluate(heldout, [a] * len(heldout.change_ids))
    systems["oracle"] = evaluate(heldout, oracle_actions(heldout))
    dec = {d["key"]: d for d in store.get_decisions()}
    sid_of = {c.change_id: c.scenario_id for c in store.get_changes()}
    per_scen = Counter(sid_of[c] for c in heldout.change_ids)
    for system in ("full_history", "living_spec"):
        keys = [f"{system}|{c}" for c in heldout.change_ids]
        if all(k in dec for k in keys):
            extra = [dec[k]["usd"] for k in keys]
            if system == "living_spec":
                extra = [e + dec[f"spec_doc|{sid_of[c]}"]["usd"] / per_scen[sid_of[c]]
                         for e, c in zip(extra, heldout.change_ids)]
            systems[system] = evaluate(heldout, [dec[k]["action"] for k in keys], extra)
    team = [heldout.outcomes.get((c, "existing_team", 1)) for c in range(len(heldout.change_ids))]
    if all(team):
        J = np.array([1 - (o["satisfaction"] if use_sat else o["success"]) + config.LAMBDA * o["usd"] / heldout.norm_usd
                      for o in team])
        valid = np.array(heldout.valid_after)
        systems["existing_team"] = {"per_context": {"J": J}, "summary": {
            "J": J.mean(), "success": _rate(o["success"] for o in team),
            "cost": float(np.mean([o["usd"] for o in team]) / heldout.norm_usd),
            "unnecessary_intervention": float(np.mean([o["plan_changed"] for o, v in zip(team, valid) if v]))
            if valid.any() else float("nan")}}
    return systems, sid_of


def analyze_source(store, runs, use_sat, source, seeds, baselines, sid_of):
    train = build_bank(store, "train", runs, use_sat, source)
    heldout = build_bank(store, "heldout", runs, use_sat, source)
    out, systems = {}, dict(baselines)
    encoder_usd = _encoder_usd_per_context(store, heldout, sid_of)
    full = fit_controllers(train, train.nodes(), seed=0)
    for name, ctrl in full.items():
        systems[f"learned_{name}"] = evaluate(heldout, ctrl.act(heldout.X), encoder_usd)
        systems[f"learned_{name}"]["summary"]["memory_predicates"] = ctrl.memory_size()
    out["learned"] = {k: systems[k]["summary"] for k in systems if k.startswith("learned_")}
    out["mealy_controller"] = full["mealy"].describe()
    out["mealy_retained"] = [PREDICATES[p] for p in full["mealy"].used]
    if source == "v1":
        out["online_consistent"] = _online_check(full["mealy"], store, heldout, runs)
    out["learned_vs_baselines"] = {
        f"{l}_minus_{b}": cluster_bootstrap_diff(heldout.task_ids, systems[l]["per_context"]["J"],
                                                 systems[b]["per_context"]["J"])
        for l in ("learned_flat", "learned_mealy") for b in baselines}
    curves = acquisition_curves(train, heldout, seeds)
    summary, tests = {}, {}
    for (strategy, ctrl, frac), rows in curves.items():
        summary.setdefault(ctrl, {}).setdefault(strategy, {})[frac] = {
            "J": float(np.mean([r["J"] for r in rows])), "J_sd_seeds": float(np.std([r["J"] for r in rows])),
            "success": float(np.mean([r["success"] for r in rows])), "labels": float(np.mean([r["labels"] for r in rows])),
            "memory": float(np.mean([r["memory"] for r in rows])), "overhead_s": float(np.mean([r["overhead_s"] for r in rows]))}
    for ctrl in ("flat", "mealy"):
        for other in ("random", "uncertainty", "passive"):
            for frac in config.BUDGET_FRACTIONS:
                a = np.mean([r["J_per_context"] for r in curves[("decision", ctrl, frac)]], axis=0)
                b = np.mean([r["J_per_context"] for r in curves[(other, ctrl, frac)]], axis=0)
                tests.setdefault(ctrl, {}).setdefault(f"decision_minus_{other}", {})[frac] = \
                    cluster_bootstrap_diff(heldout.task_ids, a, b)
    out["acquisition"], out["acquisition_tests"] = summary, tests
    # Area under the learning curve (mean held-out J over budgets): one number per strategy and controller.
    out["acquisition_auc"] = {ctrl: {st: float(np.mean([v["J"] for v in by.values()])) for st, by in strategies.items()}
                              for ctrl, strategies in summary.items()}
    return out, train, heldout


def encoder_audit(store):
    from collections import defaultdict
    from recover.memory.encoder import audit
    acc = {"v1": defaultdict(list), "v2": defaultdict(list)}
    for x in store.get_scenarios():
        for version, status in (("v1", "confirmed"), ("v2", "enc_v2")):
            recs = store.get_records(x.scenario_id, status=status)
            if not recs:
                continue
            for k, ok in audit(x, recs).items():
                who = "A" if k.split(":")[0] == x.travelers[0].name else "B"
                acc[version][f"{k.split(':')[1]}({who})"].append(ok)
    return {v: {k: _rate(xs) for k, xs in sorted(d.items())} for v, d in acc.items()}


def error_analysis(store, runs):
    """Why recoveries fail: did not finish (stall / horizon), invented flight, or a hard constraint violated."""
    from recover.tasks import checker
    from recover.tasks.generator import spec_after
    changes = {c.change_id: c for c in store.get_changes()}
    scen = {s.scenario_id: s for s in store.get_scenarios()}
    cats = {}
    for r in store.get_replays():
        a = r["action"]
        if r["success"] or a == "continue" or "@" in a:
            continue
        ch = changes[r["change_id"]]
        s = scen[r["scenario_id"]]
        if not r["completed"]:
            cat = "did_not_finish:" + ("horizon" if len(r["path"] or []) > config.HORIZON_TRANSITIONS else "stall")
        else:
            table = checker.load_table(ch.table_path)
            bad = [d for d in checker.check_plan(r["plan"], spec_after(s, ch), table)["detail"] if not d[2]]
            if any(d[1] == "assigned" and r["plan"].get(d[0]) and r["plan"][d[0]] not in table for d in bad):
                cat = "invented_or_cancelled_flight"
            elif any(d[1] == "assigned" for d in bad):
                cat = "traveler_missing"
            else:
                cat = "violates:" + ",".join(sorted({d[1] for d in bad}))
        key = f"{a}|{ch.change_type}"
        cats.setdefault(key, Counter())[cat] += 1
    return {k: dict(v) for k, v in sorted(cats.items())}


def ablation_comparison(store):
    """Matched comparison of each ablation with the main bank (replicate 1) on the same contexts."""
    rows = store.get_replays()
    main = {(r["change_id"], r["action"]): r for r in rows if "@" not in r["action"] and r["rep"] == 1}
    task_of = {s.scenario_id: s.task_id for s in store.get_scenarios()}
    out = {}
    for variant in ("summarized", "role_scoped", "solo", "gpt-4o"):
        for action in ("retrieve_validate", "revise_validate"):
            abl = [r for r in rows if r["action"] == f"{action}@{variant}"]
            pairs = [(r, main[(r["change_id"], action)]) for r in abl if (r["change_id"], action) in main]
            if not pairs:
                continue
            a = [float(x["success"]) for x, _ in pairs]
            b = [float(y["success"]) for _, y in pairs]
            out[f"{variant}|{action}"] = {
                "n": len(pairs), "success_variant": _rate(a), "success_main": _rate(b),
                "usd_variant": float(np.mean([x["usd"] for x, _ in pairs])),
                "usd_main": float(np.mean([y["usd"] for _, y in pairs])),
                "success_diff": cluster_bootstrap_diff([task_of[x["scenario_id"]] for x, _ in pairs], a, b)}
    solo = store.get_runs("initial@solo")
    if solo:
        main_runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
        out["solo|initial_planning"] = {
            "n": len(solo), "valid_solo": _rate(r["valid"] for r in solo),
            "valid_team": _rate(main_runs[r["scenario_id"]]["valid"] for r in solo),
            "usd_solo": float(np.mean([r["usd"] for r in solo])),
            "usd_team": float(np.mean([main_runs[r["scenario_id"]]["usd"] for r in solo])),
            "same_plan_as_team": _rate(r["plan"] == main_runs[r["scenario_id"]]["plan"] for r in solo)}
    return out


def run_analysis(store, seeds=config.ACQ_SEEDS, sources=SOURCES):
    RESULTS.mkdir(parents=True, exist_ok=True)
    runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
    # Predeclared outcome rule: if the existing workflow has < MIN_PILOT_SUCCESSES successes on the pilot
    # (train) contexts, the primary outcome becomes constraint satisfaction.
    team_train = [r for r in store.get_replays() if r["action"] == "existing_team"
                  and store_split(store, r["scenario_id"]) == "train"]
    use_sat = bool(team_train) and sum(r["success"] for r in team_train) < config.MIN_PILOT_SUCCESSES
    train = build_bank(store, "train", runs, use_sat)
    heldout = build_bank(store, "heldout", runs, use_sat)
    report = {"config_hash": config.config_hash(), "primary_outcome": "satisfaction" if use_sat else "success",
              "existing_team_pilot_successes": sum(r["success"] for r in team_train), "lambda": config.LAMBDA,
              "train_contexts": len(train.change_ids), "heldout_contexts": len(heldout.change_ids)}
    print(f"banks: train {len(train.change_ids)} contexts, held-out {len(heldout.change_ids)} contexts")
    report["gates"] = gates(store, runs, train, heldout)
    baselines, sid_of = baseline_systems(store, heldout, use_sat)
    report["systems"] = {k: v["summary"] for k, v in baselines.items()}
    report["encoder_audit"] = encoder_audit(store)
    report["errors"] = error_analysis(store, runs)
    report["ablations"] = ablation_comparison(store)
    report["sources"] = {}
    for source in sources:
        print(f"-- memory source {source}", flush=True)
        report["sources"][source], _, _ = analyze_source(store, runs, use_sat, source, seeds, baselines, sid_of)
    from recover.ledger import get_ledger
    report["spend"] = get_ledger().summary()
    (RESULTS / "report.json").write_text(json.dumps(report, indent=1, default=float))
    print_report(report)
    return report


def store_split(store, scenario_id, _cache={}):
    if not _cache:
        for split in ("train", "heldout"):
            for s in store.get_scenarios(split):
                _cache[s.scenario_id] = split
    return _cache.get(scenario_id)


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
    scen = {s.scenario_id: s for s in store.get_scenarios("heldout")}
    no_change = {"kind": "cancel", "flight_number": None, "new_arrival": None, "new_price": None, "requirement": None}
    batch = mealy.act(bank.X)
    agree = []
    for i, cid in enumerate(bank.change_ids):
        ch = changes[cid]
        s = scen[ch.scenario_id]
        plan, table0 = runs[s.scenario_id]["plan"], checker.load_table(s.table_path)
        state = mealy.initial_state()
        for session in (1, 2):
            state = mealy.step(state, compute_predicates(store.get_records(s.scenario_id, max_session=session),
                                                         plan, table0, no_change))
        state = mealy.step(state, compute_predicates(store.get_records(s.scenario_id, max_session=2), plan, table0,
                                                     observe_change(ch)))
        agree.append(mealy.output(state) == batch[i])
    return _rate(agree)


def print_report(r):
    print("\n==== GATES ====")
    print(json.dumps(r["gates"], indent=1, default=float))
    print(f"\nprimary outcome: {r['primary_outcome']} | train contexts {r['train_contexts']} | "
          f"held-out contexts {r['heldout_contexts']}")
    print("\n==== ENCODER AUDIT (accuracy vs hidden spec) ====")
    for field in r["encoder_audit"].get("v1", {}):
        print(f"  {field:24s} v1={r['encoder_audit']['v1'][field]:.3f}  v2={r['encoder_audit'].get('v2', {}).get(field, float('nan')):.3f}")
    systems = dict(r["systems"])
    for src, res in r["sources"].items():
        for k, v in res["learned"].items():
            systems[f"{k}[{src}]"] = v
    print("\n==== HELD-OUT SYSTEMS (J lower is better) ====")
    for k, v in sorted(systems.items(), key=lambda kv: kv[1]["J"]):
        print(f"{k:30s} J={v['J']:.3f} success={v['success']:.3f} cost={v['cost']:.3f} "
              f"unnecessary={v.get('unnecessary_intervention', float('nan')):.3f} "
              f"{('mem=' + str(v['memory_predicates'])) if 'memory_predicates' in v else ''}")
    for src, res in r["sources"].items():
        print(f"\n==== MEMORY SOURCE {src} ====")
        print("Mealy retained:", res["mealy_retained"], "| online-consistent:", res.get("online_consistent"))
        print(res["mealy_controller"])
        print("acquisition AUC (mean held-out J over budgets):", json.dumps(res["acquisition_auc"], default=float))
        for ctrl, strategies in res["acquisition"].items():
            print(f"-- {ctrl}")
            for strategy, by_frac in strategies.items():
                print(f"   {strategy:12s} " + "  ".join(f"{f:.2f}:{v['J']:.3f}" for f, v in sorted(by_frac.items())))
        print("decision-aware minus others (diff in J, 95% cluster CI; negative favours decision-aware):")
        for ctrl, tests in res["acquisition_tests"].items():
            for name, by_frac in tests.items():
                print(f"  {ctrl:6s} {name:28s} " + "  ".join(
                    f"{f:.2f}:{v['mean']:+.3f}[{v['lo']:+.3f},{v['hi']:+.3f}]" for f, v in sorted(by_frac.items())))
        print("learned minus baselines (J):")
        for name, v in res["learned_vs_baselines"].items():
            print(f"  {name:48s} {v['mean']:+.3f} [{v['lo']:+.3f},{v['hi']:+.3f}]")
    print("\n==== RECOVERY FAILURES (action|change -> category counts) ====")
    for k, v in r["errors"].items():
        print(f"  {k:36s} {v}")
    print("\n==== ABLATIONS (matched contexts, replicate 1) ====")
    for k, v in r["ablations"].items():
        print(f"  {k:36s} {json.dumps(v, default=lambda x: round(x, 4) if isinstance(x, float) else x)}")
    print(f"\nspend: ${r['spend']['spent_usd']:.3f}")
