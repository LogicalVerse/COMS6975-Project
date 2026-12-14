"""Offline headroom diagnostics for SEM (SIMULATED inputs unless `programs_from` supplies real model outputs).

Partitions (by route, disjoint): train / dev / calibration from train-side routes, final from held-out routes (final
conversations also use held-out kinds, the new catalog attribute, held-out event types and the second template
family). Each conversation gets two disjoint event sets: E_sel (selection, never scored) and E_eval (scored).

For each error setting the k extractions are turned into programs and every system decides on every event. Thresholds
are tuned on dev, certified on calibration (conversation-level LTT; see calibrate.py), and scored on final. Systems
that fail certification never approve (V -> A), as the protocol requires.
"""
import hashlib
import time

import numpy as np

from recover import config
from recover.sem import calibrate as cal
from recover.sem import catalog, costmodel, domain, dsl, errors, events, solver, systems
from recover.sem.calibrate import A, B, V
from recover.sem.checker import check

OUT = config.ROOT / "experiments" / "sem"
PARTS = {"train": 140, "dev": 60, "calib": 267, "final": 300}
M_SEL, M_EVAL, K = 10, 20, 5
DELTA_A = DELTA_M = 0.05
ALPHA = 0.05
N_MIN = 60
COMPILE_USD_PER_PROGRAM = 0.000465   # assumption until measured: ~1,500 prompt + 400 output tokens at gpt-4o-mini prices


def _bucket(task_id):
    return int(hashlib.sha256(task_id.encode()).hexdigest(), 16) % 1000


def build_dataset(seed=0):
    """Conversations with specs, tables and event sets, per partition. Deterministic."""
    tasks = catalog.load_tasks()
    train_side = sorted((t for t in tasks if t["side"] == "train"), key=lambda t: _bucket(t["task_id"]))
    final_side = sorted((t for t in tasks if t["side"] == "final"), key=lambda t: _bucket(t["task_id"]))
    split = {"train": train_side[:PARTS["train"]],
             "dev": train_side[PARTS["train"]:PARTS["train"] + PARTS["dev"]],
             "calib": train_side[PARTS["train"] + PARTS["dev"]:][:PARTS["calib"]],
             "final": final_side[:PARTS["final"]]}
    data = {}
    for part, ts in split.items():
        convs = []
        for t in ts:
            spec = domain.generate(t, seed=seed)
            if spec is None:
                continue
            tables = catalog.tables_of(t)
            final = part == "final"
            sel = events.sample_events(spec, tables, M_SEL, seed=f"sel:{seed}", final=False)
            ev = events.sample_events(spec, tables, M_EVAL, seed=f"eval:{seed}", final=final)
            convs.append({"spec": spec, "tables": tables, "sel": sel, "eval": ev, "part": part})
        data[part] = convs
    return data


def _worlds(conv, evs):
    s = conv["spec"]
    out = []
    for e in evs:
        _, t2 = events.apply_event(s, conv["tables"], e["event"])
        out.append(domain.world(s, t2))
    return out


def _spec_view(spec):
    return {"parts": spec["parts"], "travelers": spec["travelers"], "nights": spec["nights"]}


def prepare(conv, extractions):
    """Programs and verdict matrices for one conversation (selection and evaluation events)."""
    s = conv["spec"]
    view = _spec_view(s)
    conv["programs"] = [systems.records_program(r, view) for r in extractions]
    conv["extractions"] = extractions
    for name in ("sel", "eval"):
        evs = [e["event"] for e in conv[name]]
        ws = _worlds(conv, conv[name])
        conv[f"{name}_worlds"] = ws
        conv[f"{name}_vm"] = systems.verdicts(conv["programs"], ws, evs, s["plan"])
        conv[f"{name}_y"] = np.array([e["y"] for e in conv[name]])
    gold = systems.records_program([dict(q, source_req=q["id"]) for q in s["reqs"]], view)
    conv["gold_prog"] = gold
    conv["gold_eval"] = systems.verdicts([gold], conv["eval_worlds"], [e["event"] for e in conv["eval"]], s["plan"])[0]
    return conv


# -- system decisions on one partition ------------------------------------------------------------------------------

def decide_all(convs, fitted, which="eval"):
    """Event-level decisions of every system, concatenated over conversations, plus conversation ids."""
    out, conv_ids = {}, []
    for ci, c in enumerate(convs):
        vm = c[f"{which}_vm"]
        evs = [e["event"] for e in c[which]]
        ws = c[f"{which}_worlds"]
        conv_ids += [ci] * vm.shape[1]
        dec = {}
        dec["always_V"] = np.full(vm.shape[1], V)
        dec["always_resolve"] = np.full(vm.shape[1], B)
        dec["always_A"] = np.full(vm.shape[1], A)
        dec["B1_single"] = vm[0]
        dec["B1_unanimity"] = systems.vote_decide(vm, 1.0, 1.0)
        dec["B1_majority"] = systems.vote_decide(vm, 0.6, 0.6)
        dec["B1_syntactic"] = np.where(systems.syntactic_abstain(c["programs"][0], ws, evs), A, vm[0])
        view = _spec_view(c["spec"])
        # B2: pass-4 slot vocabulary; conversations with out-of-vocabulary requirements abstain throughout
        keep, other = errors.b2_view(c["extractions"][0])
        p2 = systems.records_program(keep, view)
        dec["B2_slots"] = np.full(vm.shape[1], A) if other else systems.verdicts([p2], ws, evs, None)[0]
        # B5: certain answers over cue-based interpretations of extraction 0
        interp = errors.interpretations(c["extractions"][0], c["spec"]["conversation"])
        p5 = [systems.records_program(r, view) for r in interp]
        dec["B5_certain"] = systems.certain_answer(systems.verdicts(p5, ws, evs, None))
        # B6: cue-flagged fields UNKNOWN, Kleene evaluation
        p6 = systems.records_program(errors.unknown_fields(c["extractions"][0], c["spec"]["conversation"]), view,
                                     unknown=True)
        dec["B6_unknown"] = systems.verdicts([p6], ws, evs, None)[0]
        # B7: SEED-style prompted abstention (simulated): cue-flagged requirement parts abstain
        rules = systems.b7_abstain_rules(c["extractions"][0], c["spec"]["conversation"])
        p7 = systems.records_program(c["extractions"][0], view, abstain=rules)
        dec["B7_prompted_abstain"] = systems.verdicts([p7], ws, evs, None)[0]
        # B4 base: complete catalog schema
        p4 = systems.records_program(errors.b4_view(c["extractions"][0]), view)
        b4_base = systems.verdicts([p4], ws, evs, None)[0]
        # hindsight candidate selection: the program with the best record on this conversation's E_sel events
        pick = _hcs_pick(c)
        dec["HCS_reference"] = vm[pick]
        dec["gold_program"] = c["gold_eval"] if which == "eval" else vm[0]
        # the program each system re-solves with after a BROKEN verdict. Member rule for ensembles: the first
        # (temperature-0) sample. B3/B9/random/always_resolve also use it; B5 uses its base extraction's program.
        p0 = c["programs"][0]
        c["_sysprog"] = {"B2_slots": p2, "B4_schema_risk": p4, "B6_unknown": p6, "B7_prompted_abstain": p7,
                         "HCS_reference": c["programs"][pick], "gold_program": c["gold_prog"], "_default": p0}
        # learned post-hoc systems (thresholded later)
        if fitted:
            X3 = systems.event_features(c_bundle(c, which), range(vm.shape[1]), vm[0])
            dec["_B3_risk"] = fitted["B3"](X3)
            X4 = systems.event_features(c_bundle(c, which), range(vm.shape[1]), b4_base)
            dec["_B4_risk"] = fitted["B4"](X4)
            dec["_B4_base"] = b4_base
            dec["_B9_mask"] = np.array([any(x["kind"] in fitted["B9_kinds"] for x in dsl.leaf_events(e)) for e in evs])
        dec["_vm_V"] = (vm == V).mean(0)
        dec["_vm_B"] = (vm == B).mean(0)
        for k, v in dec.items():
            out.setdefault(k, []).append(np.asarray(v))
    res = {k: np.concatenate(v) for k, v in out.items()}
    # random decisions with the rates of B1_majority on this partition (degenerate control)
    rng = np.random.default_rng(len(conv_ids))
    rates = [(res["B1_majority"] == x).mean() for x in (V, B, A)]
    res["random_matched"] = rng.choice([V, B, A], size=len(conv_ids), p=np.array(rates) / sum(rates))
    # B8: Dawid-Skene over the k programs' votes (exchangeable samples), posterior thresholds fixed in advance
    post, _ = systems.dawid_skene([c[f"{which}_vm"] for c in convs])
    post = np.concatenate(post)
    res["B8_dawid_skene"] = np.where(post >= 0.98, V, np.where(post <= 0.02, B, A))
    return res, np.array(conv_ids)


def c_bundle(c, which):
    return {"conversation": c["spec"]["conversation"], "programs": c["programs"], "spec_view": _spec_view(c["spec"]),
            "events": [e["event"] for e in c[which]], "plan": c["spec"]["plan"]}


def _hcs_pick(c):
    vm, y = c["sel_vm"], c["sel_y"]
    score = 50 * ((vm == V) & (y == 0)).sum(1) + ((vm != V) & (y == 1)).sum(1)   # false approvals weigh 50x
    return int(np.argmin(score))


def fit_posthoc(train):
    """B3/B4 risk classifiers and the B9 per-kind abstain mask, from the train partition's E_eval events."""
    X3, X4, Y = [], [], []
    kind_fa = {}
    for c in train:
        vm = c["eval_vm"]
        b = c_bundle(c, "eval")
        X3.append(systems.event_features(b, range(vm.shape[1]), vm[0]))
        view = _spec_view(c["spec"])
        p4 = systems.records_program(errors.b4_view(c["extractions"][0]), view)
        b4 = systems.verdicts([p4], c["eval_worlds"], b["events"], None)[0]
        X4.append(systems.event_features(b, range(vm.shape[1]), b4))
        Y.append(c["eval_y"])
        for e, d, y in zip(b["events"], vm[0], c["eval_y"]):
            if d == V:
                for x in dsl.leaf_events(e):
                    n, f = kind_fa.get(x["kind"], (0, 0))
                    kind_fa[x["kind"]] = (n + 1, f + int(y == 0))
    Y = np.concatenate(Y)
    return {"B3": systems.fit_risk_classifier(np.vstack(X3), Y), "B4": systems.fit_risk_classifier(np.vstack(X4), Y),
            "kind_fa": {k: f / n for k, (n, f) in kind_fa.items() if n}}


RISK_PATH = [0.01, 0.02, 0.05, 0.1, 0.2, 0.3, 0.5, 1.01]   # approve only if predicted risk <= t (conservative first)


def threshold_systems(dec):
    """Parameterized systems: name -> (path, decide(theta))."""
    return {
        "B3_classifier": (RISK_PATH, lambda t: np.where((dec["B1_single"] == V) & (dec["_B3_risk"] > t), A,
                                                         dec["B1_single"])),
        "B4_schema_risk": (RISK_PATH, lambda t: np.where((dec["_B4_base"] == V) & (dec["_B4_risk"] > t), A,
                                                          dec["_B4_base"])),
        "ens_calibrated": ([(1.0, 0.6), (0.8, 0.6), (0.6, 0.6)],
                           lambda th: np.where(dec["_vm_V"] >= th[0], V, np.where(dec["_vm_B"] >= th[1], B, A))),
        "B9_kind_mask": ([0], lambda _: np.where(dec["_B9_mask"] & (dec["B1_single"] == V), A, dec["B1_single"])),
    }


PROGRAMS_COMPILED = {"always_V": 0, "always_A": 0, "B1_unanimity": K, "B1_majority": K, "ens_calibrated": K, "B8_dawid_skene": K, "random_matched": K,
                     "HCS_reference": K}      # every other system compiles one program or extraction

FIXED = ["always_V", "always_resolve", "always_A", "random_matched", "B8_dawid_skene", "B1_single", "B1_unanimity", "B1_majority", "B1_syntactic",
         "B2_slots", "B5_certain", "B6_unknown", "B7_prompted_abstain", "HCS_reference", "gold_program"]


def _p_subsample(c):
    """Secondary certification: conversation-averaged FA and MV (one draw per conversation, exact binomial)."""
    if c["N"].sum() < N_MIN:
        return 1.0
    return max(cal.p_subsample(c["X"], c["N"], DELTA_A), cal.p_subsample(c["X"], c["B"], DELTA_M, seed=1))


def certify_all(dec, conv, y, paths=None):
    """Certified parameter (or None) per system on the calibration partition. Primary: pooled ratio risks with the
    linearized betting test; secondary: conversation-averaged risks (subsample test). Threshold paths come from dev."""
    out = {}
    for name in FIXED:
        _, c, _ = cal.conversation_counts(conv, dec[name], y)
        p = cal.threshold_pvalue(c, M_EVAL, DELTA_A, DELTA_M, None, N_MIN, "betting", ALPHA)
        ps = _p_subsample(c)
        out[name] = {"param": "fixed" if p <= ALPHA else None, "p": float(p),
                     "param_conv_avg": "fixed" if ps <= ALPHA else None, "p_conv_avg": float(ps),
                     "B10_iid_event_level_certified": _iid_certified(c)}
    for name, (path, fn) in threshold_systems(dec).items():
        path = (paths or {}).get(name, path)
        prefix, ps = cal.certify(path, fn, conv, y, M_EVAL, DELTA_A, DELTA_M, None, N_MIN, "betting", ALPHA)
        sub = []
        for theta in path:
            _, c, _ = cal.conversation_counts(conv, fn(theta), y)
            sub.append(_p_subsample(c))
            if sub[-1] > ALPHA:
                break
        k = cal.fixed_sequence(sub, ALPHA)
        # every member of the certified prefix is certified simultaneously (FWER), so take the cheapest: most approvals
        best = max(prefix, key=lambda th: int((fn(th) == V).sum())) if prefix else None
        out[name] = {"param": best, "p": [float(p) for p in ps], "path": path,
                     "param_conv_avg": path[k - 1] if k else None, "p_conv_avg": [float(p) for p in sub]}
    return out


def _iid_certified(c):
    """B10: the naive alternative that treats events as independent (one-sided exact binomial on pooled events)."""
    from scipy.stats import binom
    n_app, x, nb = c["N"].sum(), c["X"].sum(), c["B"].sum()
    if n_app < N_MIN:
        return False
    return bool(binom.cdf(x, int(n_app), DELTA_A) <= ALPHA and binom.cdf(x, int(nb), DELTA_M) <= ALPHA)


def dev_paths(dec, conv, scale, y=None):
    """Threshold paths chosen on dev (disjoint from calibration, so fixed-sequence testing stays valid): drop
    thresholds whose dev approvals, scaled to the calibration size, fall below n_min, then ORDER the rest by their dev
    p-value (most likely to certify first). Ordering conservative-to-permissive would stop at the first, low-power
    threshold, because the pooled test gains power with more approvals (independent review, 2026-12-13)."""
    out = {}
    for name, (path, fn) in threshold_systems(dec).items():
        keep = [th for th in path if (fn(th) == V).sum() * scale >= N_MIN] or path[-1:]
        if y is not None:
            def dev_p(th):
                _, c, _ = cal.conversation_counts(conv, fn(th), y)
                return cal.threshold_pvalue(c, M_EVAL, DELTA_A, DELTA_M, None, 1, "betting", ALPHA)
            keep = sorted(keep, key=dev_p)
        out[name] = keep
    return out


def score(dec, conv, y, repairs, certified, p, ks_mask=None):
    """Final-split metrics per system, with V -> A when the system was not certified."""
    rows = {}
    systems_dec = {n: dec[n] for n in FIXED}
    for name, (path, fn) in threshold_systems(dec).items():
        param = certified.get(name, {}).get("param")
        systems_dec[name] = fn(param if param is not None else certified.get(name, {}).get("path", path)[0])
    for name, d in systems_dec.items():
        cert = certified.get(name, {}).get("param") is not None
        d_used = d if cert else np.where(d == V, A, d)
        mask = np.ones(len(y), bool) if ks_mask is None else ks_mask
        rep = repairs.get(name, repairs["_default"])
        rows[name] = _metrics(d_used[mask], y[mask], rep[mask], conv[mask], p, cert, raw=d[mask],
                              n_programs=PROGRAMS_COMPILED.get(name, 1))
    base = rows.get("always_A")
    for name, met in rows.items():
        for split in ("fail_on_valid", "fail_on_broken"):
            met[f"break_even_m_vs_always_retrieve[{split}]"] = costmodel.break_even(
                met[f"cost[{split}]"], base[f"cost[{split}]"]) if base else None
    return rows


def _metrics(d, y, rep, conv, p, cert, raw, n_programs=1):
    n1, n0 = max((y == 1).sum(), 1), max((y == 0).sum(), 1)
    nv, nb = max((d == V).sum(), 1), max((d == B).sum(), 1)
    m = {"certified": bool(cert), "n_events": int(len(y)),
         "P_V": float((d == V).mean()), "P_B": float((d == B).mean()), "P_A": float((d == A).mean()),
         "FA_P(y=0|V)": float(((d == V) & (y == 0)).sum() / nv) if (d == V).any() else None,
         "MV_P(V|y=0)": float(((d == V) & (y == 0)).sum() / n0),
         "UI_P(B|y=1)": float(((d == B) & (y == 1)).sum() / n1),
         "P(y=1|B)": float(((d == B) & (y == 1)).sum() / nb) if (d == B).any() else None,
         "zero_call_approvals_P(V,y=1)/P(y=1)": float(((d == V) & (y == 1)).sum() / n1),
         "zero_call_classification": float((d != A).mean()),
         "zero_call_recovery": float((((d == V) & (y == 1)) | ((d == B) & (rep[:, 0] == costmodel.REPAIR_VALID))).mean()),
         "silent_failures_P(B,resolve_invalid)": float(((d == B) & (rep[:, 0] == costmodel.REPAIR_INVALID)).mean()),
         "uncertified_raw_FA": float(((raw == V) & (y == 0)).sum() / max((raw == V).sum(), 1)),
         "uncertified_raw_MV": float(((raw == V) & (y == 0)).sum() / n0)}
    m["unnecessary_plan_changes_P(B,y=1)"] = float(((d == B) & (y == 1)).mean())
    for split in ("fail_on_valid", "fail_on_broken"):
        for tag, churn in (("", 0.0), ("_churn", p["c0"])):
            cc = costmodel.conversation_costs(d, y, rep, p, split, compile_usd=n_programs * COMPILE_USD_PER_PROGRAM,
                                              churn_usd=churn)
            m[f"cost{tag}[{split}]"] = {k: (round(v, 6) if not isinstance(v, dict) else
                                            {kk: round(vv, 5) for kk, vv in v.items()}) for k, v in cc.items()}
        raw_cc = costmodel.conversation_costs(raw, y, rep, p, split, compile_usd=n_programs * COMPILE_USD_PER_PROGRAM)
        m[f"raw_uncertified_per_event_total_usd[{split}]"] = round(raw_cc["per_event_total_usd"], 6)
    lo, hi = cal.cluster_bootstrap(conv, lambda idx: float(((d[idx] == V) & (y[idx] == 0)).sum() / max((y[idx] == 0).sum(), 1)),
                                   n_boot=400)
    m["MV_cluster_CI95"] = [lo, hi]
    return m


def repair_outcomes_by_system(convs):
    """Per-system (status, changed) arrays: each system re-solves with its own program (see decide_all)."""
    names = set().union(*(c["_sysprog"].keys() for c in convs))
    cache, out = {}, {n: [] for n in names}
    for c in convs:
        for name in names:
            prog = c["_sysprog"].get(name, c["_sysprog"]["_default"])
            key = (c["spec"]["conv_id"], id(prog))
            if key not in cache:
                cache[key] = repair_outcomes([c], program_of=lambda _c, _p=prog: _p)
            out[name].append(cache[key])
    return {n: np.concatenate(v) for n, v in out.items()}


def repair_outcomes(convs, program_of=lambda c: c["programs"][0]):
    """(status, changed) of the zero-call re-solve per final event: the program-side solver on the system's program
    and the post-event tables. status: REPAIR_NONE (no plan returned; a deployed system escalates to revise),
    REPAIR_VALID / REPAIR_INVALID (a plan was returned and used; the hidden checker decides, the system cannot know).
    changed: the returned plan differs from the booked one. Computed once per event; systems differ only in whether
    they invoke it."""
    out = []
    for c in convs:
        prog = program_of(c)
        for e in c["eval"]:
            s2, t2 = events.apply_event(c["spec"], c["tables"], e["event"])
            plan = solver.solve(prog, t2) if prog is not None else None
            if plan is None:
                out.append((costmodel.REPAIR_NONE, 0))
            else:
                ok = check(plan, s2, t2)["valid"]
                out.append((costmodel.REPAIR_VALID if ok else costmodel.REPAIR_INVALID, int(plan != c["spec"]["plan"])))
    return np.array(out, dtype=int)


def diagnostics(dec, conv, y, data_final):
    """Localization of false approvals and program- vs event-level abstention."""
    kinds = [x["kind"] for c in data_final for e in c["eval"] for x in [dsl.leaf_events(e["event"])[0]]]
    d = dec["B1_single"]
    fa = (d == V) & (y == 0)
    by_kind = {}
    for k, f in zip(kinds, fa):
        n, s = by_kind.get(k, (0, 0))
        by_kind[k] = (n + 1, s + int(f))
    per_conv = np.bincount(conv, weights=fa.astype(float))
    srt = np.sort(per_conv)
    gini = float(1 - 2 * np.sum(np.cumsum(srt) / max(srt.sum(), 1e-9)) / len(srt) + 1 / len(srt)) if srt.sum() else 0.0
    # program-level abstention: abstain on every event of a conversation whose k programs disagree anywhere on E_sel
    disagree = np.array([bool((c["sel_vm"] != c["sel_vm"][0]).any()) for c in data_final])
    prog_level = np.where(disagree[conv], A, dec["B1_majority"])
    ev_level = dec["B1_unanimity"]
    return {"false_approvals_by_event_kind(B1_single)": {k: {"events": n, "false_approvals": s} for k, (n, s) in
                                                           sorted(by_kind.items())},
            "share_of_false_approvals_in_top_10pct_conversations": float(srt[-max(1, len(srt) // 10):].sum() /
                                                                       max(srt.sum(), 1)),
            "gini_false_approvals_across_conversations": gini,
            "conversation_level_abstention": {"P_A": float((prog_level == A).mean()),
                                              "MV": float(((prog_level == V) & (y == 0)).sum() / max((y == 0).sum(), 1))},
            "event_level_abstention(unanimity)": {"P_A": float((ev_level == A).mean()),
                                                  "MV": float(((ev_level == V) & (y == 0)).sum() / max((y == 0).sum(), 1))}}


def run_setting(data, eps_in, eps_out, rho=0.5, seed=0, detail=False):
    t0 = time.time()
    for part, convs in data.items():
        for c in convs:
            prepare(c, errors.extract(c["spec"], K, eps_in, eps_out, rho, seed))
    fitted = fit_posthoc(data["train"])
    dev_dec, dev_conv = decide_all(data["dev"], None)
    dev_y = np.concatenate([c["eval_y"] for c in data["dev"]])
    # B9: abstain on kinds whose single-program false-approval rate exceeds beta; beta chosen on dev
    best = None
    for beta in (0.0, 0.02, 0.05, 0.1, 0.2, 1.01):
        kinds = {k for k, r in fitted["kind_fa"].items() if r > beta}
        mask = np.array([any(x["kind"] in kinds for x in dsl.leaf_events(e["event"])) for c in data["dev"]
                         for e in c["eval"]])
        d = np.where(mask & (dev_dec["B1_single"] == V), A, dev_dec["B1_single"])
        mv = ((d == V) & (dev_y == 0)).sum() / max((dev_y == 0).sum(), 1)
        cov = ((d == V) & (dev_y == 1)).mean()
        if mv <= DELTA_M / 2 and (best is None or cov > best[1]):
            best = (kinds, cov)
    fitted["B9"] = None
    fitted["B9_kinds"] = best[0] if best else set(fitted["kind_fa"])
    dev_fit, dev_fit_conv = decide_all(data["dev"], fitted)
    paths = dev_paths(dev_fit, dev_fit_conv, len(data["calib"]) / max(len(data["dev"]), 1), dev_y)
    cal_dec, cal_conv = decide_all(data["calib"], fitted)
    cal_y = np.concatenate([c["eval_y"] for c in data["calib"]])
    certified = certify_all(cal_dec, cal_conv, cal_y, paths)
    fin_dec, fin_conv = decide_all(data["final"], fitted)
    fin_y = np.concatenate([c["eval_y"] for c in data["final"]])
    rep = repair_outcomes_by_system(data["final"])
    p = costmodel.priors()
    res = {"eps_in": eps_in, "eps_out": eps_out, "rho": rho, "certified": certified,
           "final": score(fin_dec, fin_conv, fin_y, rep, certified, p),
           "seconds": round(time.time() - t0, 1)}
    heldout = np.array([e["held_out_type"] for c in data["final"] for e in c["eval"]])
    if detail:
        res["final_heldout_event_types"] = score(fin_dec, fin_conv, fin_y, rep, certified, p, ks_mask=heldout)
        res["diagnostics"] = diagnostics(fin_dec, fin_conv, fin_y, data["final"])
    return res


def summarize(res, split="fail_on_broken", m=20):
    rows = []
    for name, met in res["final"].items():
        c = met[f"cost[{split}]"]
        rows.append({"system": name, "certified": met["certified"], "P_V": round(met["P_V"], 3),
                     "P_B": round(met["P_B"], 3), "P_A": round(met["P_A"], 3),
                     "FA": None if met["FA_P(y=0|V)"] is None else round(met["FA_P(y=0|V)"], 4),
                     "MV": round(met["MV_P(V|y=0)"], 4), "UI": round(met["UI_P(B|y=1)"], 3),
                     "zero_call_recovery": round(met["zero_call_recovery"], 3),
                     "success": round(c["per_event_success"], 4),
                     "per_event_total_usd": round(c["per_event_total_usd"], 6),
                     "raw_uncertified_per_event_total_usd": met[f"raw_uncertified_per_event_total_usd[{split}]"],
                     "raw_FA": round(met["uncertified_raw_FA"], 4), "raw_MV": round(met["uncertified_raw_MV"], 4),
                     "silent_failures": round(met["silent_failures_P(B,resolve_invalid)"], 4),
                     f"cost_m{m}": round(c["by_m"].get(m, c["by_m"].get(str(m))), 5)})
    return sorted(rows, key=lambda r: r["per_event_total_usd"])
