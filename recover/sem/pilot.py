"""Analysis of the local-model pilot (real DSL programs and real extractions, $0). Descriptive only: too few
conversations to certify.

    python -m recover.sem.pilot

Reads experiments/sem/local_pilot_programs.json (and local_pilot_extractions.json if present), rebuilds the same
conversations and events (headroom.build_dataset, seed 0), and scores systems on real outputs:
  - every program-based system in two versions: as generated, and with the deterministic structural checks (booked
    parts, hotel occupancy and minimum nights) added, since the parser drops invalid constraints including booked
    checks and the simulated path always has them;
  - a program with no valid constraint is a compile failure and abstains on every event;
  - B3 (post-hoc event classifier) is fit on the pilot's train conversations, its threshold picked on calibration;
  - B2/B4/B5/B6 use the real extractions.
Costs are re-priced at gpt-6-luna (model_choice.json); PRICE_RATIO for replay actions is an ASSUMPTION (token-mix
re-pricing of gpt-4o-mini measurements), not a measurement. Writes experiments/sem/local_pilot_results.json.
"""
import json

import numpy as np

from recover import config
from recover.sem import calibrate as cal
from recover.sem import costmodel, domain, dsl, errors, headroom, solver, systems
from recover.sem import events as ev
from recover.sem.calibrate import A, B, V
from recover.sem.checker import check

OUT = config.ROOT / "experiments" / "sem"
LUNA_IN, LUNA_OUT = 0.10, 0.50                    # USD per 1M tokens (model_choice.json)
PRICE_RATIO = 0.7                                 # ASSUMPTION: replay actions re-priced from gpt-4o-mini by token mix


def finish(prog, spec, structural):
    """Usable program (shared requirement-event rule added) or None for a compile failure."""
    if prog is None or not prog["constraints"]:
        return None
    cons = list(prog["constraints"])
    if structural:
        have = {json.dumps(c["expr"]) for c in cons}
        cons += [{"id": f"s{i}", "req": None, "expr": e} for i, e in
                 enumerate(domain.structural_exprs(spec["parts"], spec["travelers"])) if json.dumps(e) not in have]
    return dsl.validate(dict(prog, constraints=cons[:dsl.MAX_CONSTRAINTS], abstain=[systems.REQ_RULE, *prog["abstain"]]))


def vm_for(programs, conv, which):
    evs = [e["event"] for e in conv[which]]
    ws = conv[f"{which}_worlds"]
    return np.array([[A] * len(evs) if p is None else [dsl.verdict(p, w, e) for w, e in zip(ws, evs)]
                     for p in programs], dtype=int)


def repairs_for(conv, prog):
    out = []
    for e in conv["eval"]:
        s2, t2 = ev.apply_event(conv["spec"], conv["tables"], e["event"])
        plan = solver.solve(prog, t2) if prog is not None else None
        if plan is None:
            out.append((costmodel.REPAIR_NONE, 0))
        else:
            ok = check(plan, s2, t2)["valid"]
            out.append((costmodel.REPAIR_VALID if ok else costmodel.REPAIR_INVALID, int(plan != conv["spec"]["plan"])))
    return out


def load_pilot():
    raw = json.loads((OUT / "local_pilot_programs.json").read_text())
    ext_path = OUT / "local_pilot_extractions.json"
    ext = {r["conv_id"]: r for r in json.loads(ext_path.read_text())["conversations"]} if ext_path.exists() else {}
    data = headroom.build_dataset(seed=0)
    by_id = {c["spec"]["conv_id"]: c for part in data.values() for c in part}
    parts, comp = {}, {"prompt_tokens": [], "output_tokens": [], "seconds": [], "usable": {"plain": [], "abstain": []},
                       "dropped": {"plain": [], "abstain": []}}
    for rec in raw["conversations"]:
        c = by_id[rec["conv_id"]]
        for which in ("sel", "eval"):
            c[f"{which}_worlds"] = headroom._worlds(c, c[which])
            c[f"{which}_y"] = np.array([e["y"] for e in c[which]])
        c["raw_programs"] = {v: [s["program"] for s in samples] for v, samples in rec["variants"].items()}
        for variant, samples in rec["variants"].items():
            for s in samples:
                comp["prompt_tokens"].append(s["prompt_tokens"])
                comp["output_tokens"].append(s["output_tokens"])
                comp["seconds"].append(s["seconds"])
                comp["usable"][variant].append(s["program"] is not None and bool(s["program"]["constraints"]))
                comp["dropped"][variant].append(len((s["error"] or "").split("; ")) if s["error"] else 0)
        if rec["conv_id"] in ext:      # re-parse the saved raw output with the current parser (no regeneration)
            from recover.sem.local_model import parse_records
            c["records"], c["ext_notes"] = parse_records(ext[rec["conv_id"]]["raw"], c["spec"])
        else:
            c["records"], c["ext_notes"] = None, []
        parts.setdefault(rec["part"], []).append(c)
    return raw, parts, comp


def conv_decisions(c, structural):
    s, view = c["spec"], headroom._spec_view(c["spec"])
    plain = [finish(p, s, structural) for p in c["raw_programs"]["plain"]]
    abst = [finish(p, s, structural) for p in c["raw_programs"]["abstain"]]
    vp, va = vm_for(plain, c, "eval"), vm_for(abst, c, "eval")
    evs, ws = [e["event"] for e in c["eval"]], c["eval_worlds"]
    d = {"B1_single": vp[0], "B1_majority": systems.vote_decide(vp, 0.6, 0.6),
         "B1_unanimity(B5 over samples)": systems.vote_decide(vp, 1.0, 1.0),
         "B7_prompted_single": va[0], "B7_prompted_majority": systems.vote_decide(va, 0.6, 0.6),
         "always_A": np.full(len(evs), A), "always_resolve": np.full(len(evs), B)}
    d["B1_syntactic"] = (np.where(systems.syntactic_abstain(plain[0], ws, evs), A, vp[0]) if plain[0] is not None
                         else np.full(len(evs), A))
    d["always_V"] = np.full(len(evs), V)
    sel = np.vstack([vm_for(plain, c, "sel"), vm_for(abst, c, "sel")])
    score = 50 * ((sel == V) & (c["sel_y"] == 0)).sum(1) + ((sel != V) & (c["sel_y"] == 1)).sum(1)
    pick = int(np.argmin(score))
    d["HCS_reference(6 candidates)"] = np.vstack([vp, va])[pick]
    gold = systems.records_program([dict(q, source_req=q["id"]) for q in s["reqs"]], view)
    d["gold_program"] = systems.verdicts([gold], ws, evs, None)[0]
    # the program each system re-solves with (member rule for ensembles: the temperature-0 sample)
    progs = {"_default": plain[0], "B7_prompted_single": abst[0], "B7_prompted_majority": abst[0],
             "HCS_reference(6 candidates)": (plain + abst)[pick], "gold_program": gold}
    d["_vm_plain"] = vp
    if c.get("records") is not None:
        recs = c["records"]
        keep, other = errors.b2_view(recs)
        d["B2_slots"] = (np.full(len(evs), A) if other or any("other" in n for n in c["ext_notes"])
                         else systems.verdicts([systems.records_program(keep, view)], ws, evs, None)[0])
        p4 = systems.records_program(errors.b4_view(recs), view)
        d["_B4_base"] = systems.verdicts([p4], ws, evs, None)[0]
        p6 = systems.records_program(errors.unknown_fields(recs, s["conversation"]), view, unknown=True)
        base = systems.records_program(recs, view)
        progs.update({"B2_slots": systems.records_program(keep, view), "B4_schema_risk": p4, "B6_unknown": p6,
                      "B5_certain(cue interpretations)": base})
        interp = errors.interpretations(recs, s["conversation"])
        d["B5_certain(cue interpretations)"] = systems.certain_answer(
            systems.verdicts([systems.records_program(r, view) for r in interp], ws, evs, None))
        d["B6_unknown"] = systems.verdicts([systems.records_program(errors.unknown_fields(recs, s["conversation"]),
                                                                    view, unknown=True)], ws, evs, None)[0]
    bundle = {"conversation": s["conversation"], "programs": [plain[0] or gold], "spec_view": view, "events": evs,
              "plan": s["plan"]}
    d["_X3"] = systems.event_features(bundle, range(len(evs)), vp[0])
    if "_B4_base" in d:
        d["_X4"] = systems.event_features(bundle, range(len(evs)), d["_B4_base"])
    return d, progs


def metrics(d, y, rep, conv_ids, prior, n_prog, per_prog_usd):
    m = {"P_V": float((d == V).mean()), "P_B": float((d == B).mean()), "P_A": float((d == A).mean()),
         "FA_P(y=0|V)": float(((d == V) & (y == 0)).sum() / max((d == V).sum(), 1)) if (d == V).any() else None,
         "MV_P(V|y=0)": float(((d == V) & (y == 0)).sum() / max((y == 0).sum(), 1)),
         "UI_P(B|y=1)": float(((d == B) & (y == 1)).sum() / max((y == 1).sum(), 1)),
         "zero_call_recovery": float((((d == V) & (y == 1)) | ((d == B) & (rep[:, 0] == costmodel.REPAIR_VALID))).mean()),
         "silent_failures": float(((d == B) & (rep[:, 0] == costmodel.REPAIR_INVALID)).mean())}
    m["MV_cluster_CI95"] = cal.cluster_bootstrap(
        conv_ids, lambda idx: float(((d[idx] == V) & (y[idx] == 0)).sum() / max((y[idx] == 0).sum(), 1)), n_boot=400)
    for split in ("fail_on_valid", "fail_on_broken"):
        for tag, churn in (("", 0.0), ("_churn", prior["c0"] * PRICE_RATIO)):
            cc = costmodel.conversation_costs(d, y, rep, prior, split, compile_usd=n_prog * per_prog_usd,
                                              price_ratio=PRICE_RATIO, churn_usd=churn)
            m[f"per_event_total_usd{tag}[{split}]"] = round(cc["per_event_total_usd"], 6)
            if not tag:
                m[f"per_event_success[{split}]"] = round(cc["per_event_success"], 4)
                m[f"compile_plus_per_event[{split}]"] = (round(n_prog * per_prog_usd, 6), round(cc["per_event_total_usd"], 6))
    return m


N_PROG = {"always_A": 0, "always_V": 0, "always_resolve": 1, "B1_majority": 3, "B1_unanimity(B5 over samples)": 3,
          "B7_prompted_majority": 3, "HCS_reference(6 candidates)": 6, "B8_dawid_skene": 3, "random_matched": 3}


def per_conversation_cost(d, y, rep, cids, prior, n_prog, per_prog_usd, split="fail_on_broken"):
    """Per-conversation mean total cost per event (compile amortized over that conversation's events)."""
    totals = np.array([costmodel.event_cost(di, yi, tuple(ri), prior, split, price_ratio=PRICE_RATIO)[3]
                       for di, yi, ri in zip(d, y, rep)])
    n = np.bincount(cids)
    return np.bincount(cids, weights=totals) / n + n_prog * per_prog_usd / n


def paired_cost_intervals(dmap, y, rep, cids, prior, per_prog_usd, n_boot=2000, seed=0):
    """Paired cluster-bootstrap 95% intervals (over conversations) of per-event cost differences: every system minus
    always-retrieve, and the hindsight reference minus each deterministic or post-hoc control."""
    names = [n for n in dmap if not n.startswith("_")]
    conv_cost = {n: per_conversation_cost(dmap[n], y, rep.get(n, rep["_default"]), cids, prior, N_PROG.get(n, 1),
                                          per_prog_usd) for n in names}
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(conv_cost["always_A"]), (n_boot, len(conv_cost["always_A"])))

    def ci(diff):
        bs = diff[idx].mean(1)
        return [round(float(diff.mean()) * 1000, 4), round(float(np.quantile(bs, 0.025)) * 1000, 4),
                round(float(np.quantile(bs, 0.975)) * 1000, 4)]
    out = {"units": "mUSD per event: [mean, lo, hi]"}
    for n in names:
        if n != "always_A":
            out[f"{n} - always_A"] = ci(conv_cost[n] - conv_cost["always_A"])
    ref = "HCS_reference(6 candidates)"
    for n in ("B5_certain(cue interpretations)", "B6_unknown", "B4_schema_risk", "B3_classifier", "B1_majority",
              "B8_dawid_skene", "B7_prompted_majority"):
        if n in conv_cost:
            out[f"{ref} - {n}"] = ci(conv_cost[ref] - conv_cost[n])
    return out


def analyze():
    raw, parts, comp = load_pilot()
    per_prog_usd = (np.mean(comp["prompt_tokens"]) * LUNA_IN + np.mean(comp["output_tokens"]) * LUNA_OUT) / 1e6
    prior = costmodel.priors()
    results = {}
    for structural in (False, True):
        tag = "with_structural_checks" if structural else "as_generated"
        per = {}
        for part in ("train", "calib", "final"):
            if not parts.get(part):
                continue
            decs, ys, reps, cids, vms = {}, [], {}, [], []
            for ci, c in enumerate(parts.get(part, [])):
                d, progs = conv_decisions(c, structural)
                vms.append(d.pop("_vm_plain"))
                for k, v in d.items():
                    decs.setdefault(k, []).append(v)
                ys.append(c["eval_y"])
                cids += [ci] * len(c["eval"])
                if part != "train":
                    cache = {}
                    for name in set(d) | set(progs):
                        prog = progs.get(name, progs["_default"])
                        if id(prog) not in cache:
                            cache[id(prog)] = repairs_for(c, prog)
                        reps.setdefault(name, []).extend(cache[id(prog)])
            dm = {k: (np.vstack(v) if k.startswith("_X") else np.concatenate(v)) for k, v in decs.items()}
            post, _ = systems.dawid_skene(vms)                       # B8 over the k plain samples
            post = np.concatenate(post)
            dm["B8_dawid_skene"] = np.where(post >= 0.98, V, np.where(post <= 0.02, B, A))
            rng = np.random.default_rng(len(cids))
            rates = np.array([(dm["B1_majority"] == x).mean() for x in (V, B, A)])
            dm["random_matched"] = rng.choice([V, B, A], size=len(cids), p=rates / rates.sum())
            per[part] = (dm, np.concatenate(ys), {k: np.array(v, dtype=int) for k, v in reps.items()}, np.array(cids))
        # B3 / B4 risk estimators: fit on train, threshold on calib (raw MV <= 5%, most approvals), apply to final
        if "train" not in per or "calib" not in per:
            results[tag] = {}
            continue
        tr_d, tr_y = per["train"][0], per["train"][1]
        for name, base_key, X_key in (("B3_classifier", "B1_single", "_X3"), ("B4_schema_risk", "_B4_base", "_X4")):
            if X_key not in tr_d:
                continue
            f = systems.fit_risk_classifier(tr_d[X_key], tr_y)
            cd, cy = per["calib"][0], per["calib"][1]
            best = None
            for t in (0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1.01):
                dd = np.where((cd[base_key] == V) & (f(cd[X_key]) > t), A, cd[base_key])
                mv = ((dd == V) & (cy == 0)).sum() / max((cy == 0).sum(), 1)
                if mv <= 0.05 and (best is None or (dd == V).sum() > best[1]):
                    best = (t, (dd == V).sum())
            t = best[0] if best else 0.0
            for part in [x for x in ("calib", "final") if x in per]:
                pd_ = per[part][0]
                pd_[name] = np.where((pd_[base_key] == V) & (f(pd_[X_key]) > t), A, pd_[base_key])
            results.setdefault("_thresholds", {})[f"{tag}:{name}"] = t
        out = {}
        for part in [x for x in ("calib", "final") if x in per]:
            dmap, y, rep, cids = per[part]
            if not len(y):
                continue
            res = {}
            for name, d in dmap.items():
                if name.startswith("_"):
                    continue
                res[name] = metrics(d, y, rep.get(name, rep["_default"]), cids, prior, N_PROG.get(name, 1), per_prog_usd)
            res["_paired_cost_CI95[fail_on_broken]"] = paired_cost_intervals(dmap, y, rep, cids, prior, per_prog_usd)
            single = dmap["B1_single"]
            fa = (single == V) & (y == 0)
            res["_diagnostics"] = {"events": int(len(y)), "broken_events": int((y == 0).sum()),
                                   "conversations": int(cids.max() + 1),
                                   "single_program_false_approvals": int(fa.sum()),
                                   "also_made_by_majority_of_samples": int((fa & (dmap["B1_majority"] == V)).sum()),
                                   "also_made_by_all_samples": int((fa & (dmap["B1_unanimity(B5 over samples)"] == V)).sum()),
                                   "also_made_by_prompted_abstention_single": int((fa & (dmap["B7_prompted_single"] == V)).sum()),
                                   "also_made_by_cue_interpretations_B5": int((fa & (dmap.get(
                                       "B5_certain(cue interpretations)", np.zeros_like(single)) == V)).sum())}
            out[part] = res
        results[tag] = out
    ext = [c for p in parts.values() for c in p if c.get("records") is not None]
    summary = {"status": "REAL local-model outputs; descriptive only (too few conversations to certify)",
               "model": raw["model"], "k": raw["k"],
               "notes": ["The program prompt gained one line (travelers named in flight attributes) after the first "
                         "three calibration conversations were inspected with a strict parser that rejected all 6 "
                         "programs; the full pilot used the revised prompt for both variants.",
                         "PRICE_RATIO for replay actions is an assumption, not a measurement."],
               "compile": {"mean_prompt_tokens": float(np.mean(comp["prompt_tokens"])),
                           "mean_output_tokens": float(np.mean(comp["output_tokens"])),
                           "mean_seconds_local": float(np.mean(comp["seconds"])),
                           "usd_per_program_at_gpt-6-luna": round(per_prog_usd, 6),
                           "usable_rate": {v: float(np.mean(x)) for v, x in comp["usable"].items()},
                           "mean_dropped_items": {v: float(np.mean(x)) for v, x in comp["dropped"].items()}},
               "extractions": {"conversations": len(ext),
                               "mean_records": float(np.mean([len(c["records"]) for c in ext])) if ext else None,
                               "true_requirements_mean": float(np.mean([len(c["spec"]["reqs"]) for c in ext])) if ext else None},
               "price_ratio_actions_vs_gpt-4o-mini": PRICE_RATIO, "results": results}
    (OUT / "local_pilot_results.json").write_text(json.dumps(summary, indent=1, default=float))
    return summary


if __name__ == "__main__":
    s = analyze()
    print(json.dumps(s["compile"], indent=1), json.dumps(s["extractions"]))
    for tag in ("as_generated", "with_structural_checks"):
        for part, res in s["results"][tag].items():
            print(f"\n== {tag} / {part}", res["_diagnostics"])
            for name, m in sorted(((k, v) for k, v in res.items() if not k.startswith("_")),
                                  key=lambda kv: kv[1]["per_event_total_usd[fail_on_broken]"]):
                fa = "-" if m["FA_P(y=0|V)"] is None else f"{m['FA_P(y=0|V)']:.3f}"
                print(f"{name:34s} P_V={m['P_V']:.3f} P_A={m['P_A']:.3f} FA={fa} MV={m['MV_P(V|y=0)']:.3f} "
                      f"silent={m['silent_failures']:.3f} $/ev={m['per_event_total_usd[fail_on_broken]']*1000:.3f}m/"
                      f"{m['per_event_total_usd[fail_on_valid]']*1000:.3f}m churn={m['per_event_total_usd_churn[fail_on_broken]']*1000:.3f}m")
    print("thresholds", s["results"].get("_thresholds"))
    for part in ("calib", "final"):
        print(f"\n== paired cost intervals, with_structural_checks / {part}")
        for k, v in s["results"]["with_structural_checks"][part]["_paired_cost_CI95[fail_on_broken]"].items():
            print(f"  {k}: {v}")
