"""Offline feasibility runs for SEM. Every output is written to experiments/sem/ and marked SIMULATED where the numbers
come from a model of errors rather than from real program outputs.

    python -m recover.sem.feasibility calibration   # power/validity of conversation-level certification (step 1)
"""
import argparse
import csv
import json
import math
import time

import numpy as np

from recover import config
from recover.sem import calibrate as cal

OUT = config.ROOT / "experiments" / "sem"
ALPHA = 0.05


# -- step 1: calibration feasibility --------------------------------------------------------------------------------

def simulate_counts(n, m, pi_b, cov, mu_miss, icc, reps, rng):
    """Per-conversation counts (reps, n) for a system that approves a still-valid event w.p. `cov` and a broken event
    w.p. q_c ~ Beta(mean mu_miss, intra-class correlation icc): errors cluster in some conversations (one misread
    requirement corrupts every event that touches it)."""
    if icc > 0 and mu_miss > 0:
        a, b = mu_miss * (1 - icc) / icc, (1 - mu_miss) * (1 - icc) / icc
        q = rng.beta(a, b, (reps, n))
    else:
        q = np.full((reps, n), mu_miss)
    broken = rng.binomial(m, pi_b, (reps, n))
    x = rng.binomial(broken, q)
    n_app = x + rng.binomial(m - broken, cov)
    return {"N": n_app, "X": x, "B": broken}


def miss_for_fa(fa, pi_b, cov):
    """Missed-violation rate mu that gives conditional false approval `fa` (FA = pi_b mu / (pi_b mu + (1-pi_b) cov))."""
    return 0.0 if fa <= 0 else fa * (1 - pi_b) * cov / (pi_b * (1 - fa))


def true_risks(c, risk):
    """Monte-Carlo truth for the two estimands of one risk: pooled ratio and conversation average (large sample)."""
    num, den = c["X"], (c["N"] if risk == "FA" else c["B"])
    pooled = num.sum() / den.sum()
    has = den > 0
    return float(pooled), float((num[has] / den[has]).mean())


def calibration_sim(reps=200, seed=0):
    """Certification rate of each risk on its own, for the pooled linearized test (betting, HB) and the
    conversation-averaged subsample test, as the true risk varies relative to delta. Ratios >= 1 are nulls (validity:
    the rate must stay <= alpha); ratios < 1 measure power."""
    pi_b, cov = 0.35, 0.80          # broken share and valid-event approval rate (pass-4 trip had 31% broken)
    rng = np.random.default_rng(seed)
    rows = []
    for risk in ("FA", "MV"):
        for delta in (0.01, 0.03, 0.05):
            n_min = math.ceil(-math.log(ALPHA) / delta)
            for r in (0.0, 0.5, 1.0, 1.2):
                mu = miss_for_fa(r * delta, pi_b, cov) if risk == "FA" else r * delta
                for m in (5, 20):
                    for icc in (0.0, 0.3):
                        big = simulate_counts(20000, m, pi_b, cov, mu, icc, 1, rng)
                        pooled, conv_avg = true_risks({k: v[0] for k, v in big.items()}, risk)
                        for n in (100, 200, 400, 800, 1600):
                            c = simulate_counts(n, m, pi_b, cov, mu, icc, reps, rng)
                            enough = c["N"].sum(-1) >= n_min
                            num, den = c["X"], (c["N"] if risk == "FA" else c["B"])
                            for method in ("betting", "hb", "subsample"):
                                if method == "subsample":
                                    p = cal.p_subsample(num, den, delta, seed=int(rng.integers(1 << 30)))
                                else:
                                    p = cal.p_ratio(num, den, delta, m, method, ALPHA)
                                rows.append({"risk": risk, "delta": delta, "risk_over_delta": r,
                                             "true_pooled": round(pooled, 5), "true_conv_avg": round(conv_avg, 5),
                                             "events_per_conv": m, "icc": icc, "n_conv": n, "method": method,
                                             "cert_rate": float(((p <= ALPHA) & enough).mean()), "reps": reps})
    return rows


def summarize_calibration(rows, power=0.8):
    """Smallest n_conv reaching `power` per setting (true risk = 0 and delta/2), and the worst certification rate
    under a null of the estimand each method certifies (pooled for betting/HB, conversation average for subsample)."""
    out = {"power_target": power, "alpha": ALPHA, "min_n_conv": [], "max_null_cert_rate": {}}
    keys = sorted({(r["risk"], r["delta"], r["risk_over_delta"], r["events_per_conv"], r["icc"], r["method"])
                   for r in rows})
    for key in keys:
        risk, delta, ratio, m, icc, method = key
        sub = sorted((r for r in rows if (r["risk"], r["delta"], r["risk_over_delta"], r["events_per_conv"],
                                          r["icc"], r["method"]) == key), key=lambda r: r["n_conv"])
        truth = sub[0]["true_conv_avg"] if method == "subsample" else sub[0]["true_pooled"]
        if truth >= delta:
            out["max_null_cert_rate"][f"{risk},delta={delta},x{ratio},m={m},icc={icc},{method}"] = max(
                r["cert_rate"] for r in sub)
        if ratio < 1.0:
            hit = next((r["n_conv"] for r in sub if r["cert_rate"] >= power), None)
            out["min_n_conv"].append({"risk": risk, "delta": delta, "risk_over_delta": ratio, "events_per_conv": m,
                                      "icc": icc, "method": method, "min_n_conv_for_power": hit or ">1600"})
    out["worst_null_cert_rate"] = max(out["max_null_cert_rate"].values(), default=None)
    return out


def write_csv(path, rows):
    with open(path, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def cmd_calibration(args):
    t0 = time.time()
    rows = calibration_sim(reps=args.reps, seed=args.seed)
    OUT.mkdir(parents=True, exist_ok=True)
    write_csv(OUT / "calibration_feasibility.csv", rows)
    summary = summarize_calibration(rows)
    summary.update({"status": "SIMULATED (error model, not real program outputs)", "seed": args.seed,
                    "reps": args.reps, "seconds": round(time.time() - t0, 1),
                    "model": "per conversation: m events, broken w.p. 0.35, valid events approved w.p. 0.80, broken "
                             "events approved w.p. q_c ~ Beta(mean, ICC). FA rows set the mean so that the pooled FA "
                             "= ratio*delta; MV rows set the mean miss rate = ratio*delta. Each risk is tested alone "
                             "(joint certification needs both)."})
    (OUT / "calibration_feasibility.json").write_text(json.dumps(summary, indent=1))
    for row in summary["min_n_conv"]:
        if row["icc"] == 0.3:
            print(row)
    print("worst null certification rate:", summary["worst_null_cert_rate"])


SENSITIVITY = [(0.10, 0.0), (0.10, 0.02), (0.10, 0.05), (0.10, 0.10), (0.10, 0.20)]   # (eps_in, eps_out)
CENTRAL = (0.10, 0.05)


def cmd_headroom(args):
    from recover.sem import headroom
    t0 = time.time()
    data = headroom.build_dataset(seed=args.seed)
    sizes = {k: len(v) for k, v in data.items()}
    settings = [CENTRAL] if args.quick else SENSITIVITY
    results = []
    for eps_in, eps_out in settings:
        res = headroom.run_setting(data, eps_in, eps_out, seed=args.seed, detail=(eps_in, eps_out) == CENTRAL)
        results.append(res)
        top = headroom.summarize(res)[:6]
        print(f"eps_in={eps_in} eps_out={eps_out} ({res['seconds']}s):",
              [(r["system"], r["certified"], r["per_event_total_usd"]) for r in top])
    OUT.mkdir(parents=True, exist_ok=True)
    out = {"status": "SIMULATED inputs (error model = sensitivity map only, not evidence of headroom)",
           "partitions": sizes, "events_per_conversation": {"selection": headroom.M_SEL, "evaluation": headroom.M_EVAL},
           "k_programs": headroom.K, "delta_A": headroom.DELTA_A, "delta_M": headroom.DELTA_M, "alpha": headroom.ALPHA,
           "n_min_approvals": headroom.N_MIN, "compile_usd_per_program_assumed": headroom.COMPILE_USD_PER_PROGRAM,
           "cost_priors": __import__("recover.sem.costmodel", fromlist=["priors"]).priors(),
           "settings": results, "seconds": round(time.time() - t0, 1)}
    (OUT / "headroom_simulated.json").write_text(json.dumps(out, indent=1, default=str))
    rows = [dict(r, eps_in=res["eps_in"], eps_out=res["eps_out"]) for res in results for r in headroom.summarize(res)]
    write_csv(OUT / "headroom_simulated.csv", rows)
    print("written", OUT / "headroom_simulated.json")


def _load(name):
    p = OUT / name
    return json.loads(p.read_text()) if p.exists() else None


LUNA_IN, LUNA_OUT, PRICE_RATIO = 0.10, 0.50, 0.7   # gpt-6-luna per 1M tokens; replay re-pricing ratio is an ASSUMPTION
CAL_CLUSTERS_AVAILABLE = 467 - 140 - 60              # train-side routes left for calibration (one conversation each)


def cmd_costs(args):
    """Break-even (events per conversation) vs always-retrieve and the API budget, from the corrected results."""
    sim, pilot = _load("headroom_simulated.json"), _load("local_pilot_results.json")
    per_prog = (pilot["compile"]["mean_prompt_tokens"] * LUNA_IN + pilot["compile"]["mean_output_tokens"] * LUNA_OUT) / 1e6
    k_of = {"always_V": 0, "always_A": 0, "B1_unanimity": 5, "B1_majority": 5, "ens_calibrated": 5, "HCS_reference": 5,
            "B8_dawid_skene": 5, "random_matched": 5}
    sim_be = {}
    for res in sim["settings"]:
        key = f"eps_in={res['eps_in']},eps_out={res['eps_out']}"
        sim_be[key] = {}
        for name, met in res["final"].items():
            out = {}
            for split in ("fail_on_valid", "fail_on_broken"):
                for tag in ("", "_churn"):
                    tot = met[f"cost{tag}[{split}]"]["per_event_total_usd"] * PRICE_RATIO
                    base = res["final"]["always_A"][f"cost{tag}[{split}]"]["per_event_total_usd"] * PRICE_RATIO
                    gain = base - tot
                    out[f"{split}{tag}"] = None if gain <= 0 else max(1, math.ceil(k_of.get(name, 1) * per_prog / gain))
            sim_be[key][name] = out
    pilot_be = {}
    for part, res in pilot["results"]["with_structural_checks"].items():
        base = res["always_A"]["per_event_total_usd[fail_on_broken]"]
        pilot_be[part] = {}
        for name, m in res.items():
            if name.startswith("_"):
                continue
            comp, per_ev = m["compile_plus_per_event[fail_on_broken]"]
            gain = base - per_ev
            pilot_be[part][name] = {"m_star": None if gain <= 0 else max(1, math.ceil(comp / gain)),
                                    "cost_by_m_vs_always_A": {m_: round(comp + m_ * per_ev - m_ * base, 6)
                                                              for m_ in (1, 3, 5, 10, 20, 50)}}
    conv = {"train": 140, "dev": 60, "calib": 800, "final": 300}
    programs = (conv["dev"] + conv["calib"] + conv["final"]) * 5
    extractions = sum(conv.values()) * 4
    budget = {"usd_per_program": round(per_prog, 6), "price_basis": "gpt-6-luna; measured pilot prompt/output tokens",
              "full_study": {"conversations": conv, "programs_usd": round(programs * per_prog, 2),
                             "baseline_extractions_usd": round(extractions * per_prog, 2),
                             "optional_api_teacher_samples_usd": round(140 * 8 * 3 * per_prog, 2),
                             "paraphrases_usd": round(sum(conv.values()) * (400 * 0.5 + 300 * 0.1) / 1e6, 2),
                             "end_to_end_replay_usd": round(100 * 5 * 0.0023 * PRICE_RATIO * 1.5, 2)},
              "calibration_clusters_available": CAL_CLUSTERS_AVAILABLE,
              "note": "800 calibration conversations can be drawn fresh on the 267 calibration routes (guarantee then covers "
                      "that route population); a route-level guarantee would need more routes."}
    budget["full_study"]["total_usd"] = round(sum(v for k_, v in budget["full_study"].items() if k_.endswith("_usd")), 2)
    budget["paid_feasibility_test_usd"] = round(200 * 9 * per_prog, 2)
    out = {"status": "simulated break-even is SIMULATED; pilot break-even is from real local-model outputs (descriptive)",
           "price_ratio_assumption": PRICE_RATIO, "simulated_break_even": sim_be, "pilot_break_even": pilot_be,
           "budget": budget}
    (OUT / "costs_budget.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(budget, indent=1))


def cmd_summary(args):
    """Evaluate the pre-declared recommendation rule (experiments/sem/plan.txt, section 8) from the saved results."""
    calib, pilot, costs = (_load("calibration_feasibility.json"), _load("local_pilot_results.json"),
                           _load("costs_budget.json"))
    delta = 0.05
    # (a) declared PRIMARY test only (pooled ratio, betting), delta = 5%, true risk delta/2, ICC 0.3; and the number of
    # independent calibration clusters actually available; and the real pilot's raw risks
    need = [r["min_n_conv_for_power"] for r in calib["min_n_conv"] if r["delta"] == delta and
            r["risk_over_delta"] == 0.5 and r["icc"] == 0.3 and r["method"] == "betting"]
    need_max = max((n if isinstance(n, int) else 10 ** 6) for n in need)
    raw_fa = sorted(m["FA_P(y=0|V)"] for part in ("calib", "final")
                    for n, m in pilot["results"]["with_structural_checks"][part].items()
                    if not n.startswith("_") and m.get("FA_P(y=0|V)") is not None and n not in
                    ("gold_program", "always_V", "random_matched") and m["P_V"] > 0.05)
    # Calibration conversations can be drawn fresh on the 267 calibration routes: i.i.d. draws for THAT route
    # population (the guarantee is then about new conversations on those routes, not about new routes). So the
    # needed count is affordable; what blocks certification in practice is the real programs' raw risk.
    a = {"holds": need_max <= 1600,
         "needed_calibration_conversations": need, "calibration_routes": CAL_CLUSTERS_AVAILABLE,
         "pilot_raw_FA_range_of_approving_systems": [raw_fa[0], raw_fa[-1]] if raw_fa else None,
         "evidence": f"primary pooled betting test needs up to {need_max} calibration conversations at true risk "
                     f"delta/2: affordable (~$1) if drawn fresh on the {CAL_CLUSTERS_AVAILABLE} calibration routes, with "
                     "the guarantee covering that route population only. Caveat: real pilot approving systems' raw "
                     f"FA spans {raw_fa[0]:.3f}-{raw_fa[-1]:.3f}; program-based ones are mostly above delta, so "
                     "certification would fail for the local model regardless of sample size."}
    # (b) real outputs: paired cluster-bootstrap intervals, both splits
    b = {"holds": False, "status": "not shown"}
    for part in ("calib", "final"):
        res = pilot["results"]["with_structural_checks"][part]
        ci = res["_paired_cost_CI95[fail_on_broken]"]
        ref_vs = {k: v for k, v in ci.items() if k.startswith("HCS_reference") and " - always_A" not in k}
        beats = {k: v for k, v in ci.items() if k.endswith("- always_A") and v[2] < 0 and not k.startswith("gold")}
        b[part] = {"hindsight_reference_minus_controls": ref_vs,
                   "deployable_systems_significantly_below_always_retrieve": beats,
                   "gold_minus_always_retrieve": ci.get("gold_program - always_A"),
                   "diagnostics": res["_diagnostics"]}
    b["evidence"] = ("20 conversations per split, local 3B model, k=3. Every hindsight-reference-minus-control "
                     "interval includes 0 except a marginal one against B3 on final, so the reference cannot be "
                     "separated from the controls: headroom for learned abstention is NOT SHOWN (not 'gone'). The "
                     "gold program is ~55% cheaper than always-retrieve (interval excludes 0), but no deployable "
                     "system is below always-retrieve with an interval excluding 0. B5/B6 cue regexes match our own "
                     "templates exactly, which favours them. calib was used to pick B3/B4 thresholds; final is shifted.")
    # (c) break-even within 10 events vs always-retrieve, simulated AND real
    pb = costs["pilot_break_even"]
    real_never = sorted({n for part in pb for n, v in pb[part].items() if v["m_star"] is None and
                         n not in ("always_A", "always_V", "random_matched", "always_resolve")})
    c = {"holds": False if real_never else True,
         "pilot_systems_that_never_break_even": real_never,
         "evidence": "simulated break-even is 1-2 events for majority/single programs, but on real outputs most "
                     "systems cost more per event than always-retrieve and never break even"}
    d = {"holds": costs["budget"]["full_study"]["total_usd"] <= 25,
         "evidence": f"full study ~${costs['budget']['full_study']['total_usd']} at gpt-6-luna prices (calibration "
                     "clusters, not dollars, are the binding limit)"}
    verdict = all(x["holds"] for x in (a, b, c, d))
    out = {"rule": "Recommend the paid test only if (a)-(d) all hold (experiments/sem/plan.txt section 8, fixed before "
                   "results; evaluation logic revised after results, see findings.txt DEVIATIONS).",
           "a_certifiable": a, "b_headroom_on_real_outputs": b, "c_break_even": c, "d_budget": d,
           "recommend_paid_feasibility_test": verdict,
           "simulated_note": "Under the error model (sensitivity map only), counting compile cost over m=20 events, the "
                             "best certified deployable system is 4.0-8.4% above the gold program for out-of-set error "
                             "rates up to 10% (a single program; k=5 ensembles do not pay back their compile cost) and "
                             "22% at 20%. Simulated error rates are far below the real pilot's."}
    (OUT / "feasibility_summary.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps(out, indent=1, default=str))


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.feasibility")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("summary").set_defaults(fn=cmd_summary)
    sub.add_parser("costs").set_defaults(fn=cmd_costs)
    c = sub.add_parser("calibration")
    c.add_argument("--reps", type=int, default=200)
    c.add_argument("--seed", type=int, default=0)
    c.set_defaults(fn=cmd_calibration)
    h = sub.add_parser("headroom")
    h.add_argument("--seed", type=int, default=0)
    h.add_argument("--quick", action="store_true", help="central error setting only")
    h.set_defaults(fn=cmd_headroom)
    args = ap.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
