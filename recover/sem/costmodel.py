"""Execution cost per conversation and break-even event counts.

Unit-cost priors come from pass-4 trips (experiments/pass4/trip/results.json, gpt-4o-mini, joint-solver team): mean
recovery cost and UNCONDITIONAL success of always-retrieve and always-revise over a 69/31 valid/broken mix. Those
marginals do not identify P(fail | action, y), so every quantity that needs it is reported over the two extreme splits
consistent with the marginals ('fail_on_valid': all failures on still-valid events; 'fail_on_broken': all on broken
ones). Prices are scaled by `price_ratio` = (replacement model price) / (gpt-4o-mini price).

Failure is converted to dollars with the project's loss convention J = 1 - success + 0.25 * cost / c0, so one failure
equals 4 * c0 (c0 = median initial planning cost). Changing a still-valid plan can be priced with churn_usd.
"""
import json

from recover import config
from recover.sem.calibrate import B, V

PASS4 = config.ROOT / "experiments" / "pass4" / "trip" / "results.json"


def priors():
    d = json.loads(PASS4.read_text())
    s, broken = d["systems"], 0.312          # share of test changes that broke the plan (pass-4 trip REPORT)
    out = {"c0": d["c0_usd"], "broken_share": broken, "source": str(PASS4.relative_to(config.ROOT))}
    for name, key in (("retrieve", "always_retrieve_validate"), ("revise", "always_revise_validate")):
        fail = 1 - s[key]["success"]
        out[name] = {"usd": s[key]["usd"], "fail": fail,
                     # extreme splits consistent with fail = (1-broken)*f1 + broken*f0
                     "fail_on_valid": {"f1": min(1.0, fail / (1 - broken)), "f0": 0.0},
                     "fail_on_broken": {"f1": 0.0, "f0": min(1.0, fail / broken)}}
    return out


REPAIR_NONE, REPAIR_VALID, REPAIR_INVALID = 0, 1, 2


def event_cost(d, y, repair, p, split, price_ratio=1.0, fail_usd=None, churn_usd=0.0):
    """Expected (usd, llm_calls, success, total usd) of one event given decision d and label y.

    `repair` = (status, changed) of the program-side re-solve after the event. A deployed system only knows whether the
    solver returned a plan: it escalates to revise only when it did not (REPAIR_NONE); a returned plan is used with no
    LLM call, and if the hidden checker rejects it the event is a SILENT failure. churn_usd is charged when a still-valid
    plan (y=1) was replaced by a different one.
    V: continue, no call, success iff y=1. A: retrieve (cost, conditional failure)."""
    fail_usd = 4 * p["c0"] * price_ratio if fail_usd is None else fail_usd
    if d == V:
        return 0.0, 0, float(y == 1), fail_usd * float(y == 0)
    if d == B:
        status, changed = repair
        churn = churn_usd if (changed and y == 1) else 0.0
        if status == REPAIR_VALID:
            return 0.0, 0, 1.0, churn
        if status == REPAIR_INVALID:
            return 0.0, 0, 0.0, fail_usd + churn
    act = p["revise" if d == B else "retrieve"]
    f = act[split]["f1" if y == 1 else "f0"]
    usd = act["usd"] * price_ratio
    return usd, 1, 1 - f, usd + fail_usd * f


def conversation_costs(decisions, labels, repairs, p, split, compile_usd, ms=(1, 3, 5, 10, 20, 50), **kw):
    """Mean total cost (compile + per-event expected cost incl. failures) of a conversation with m future events,
    extrapolating from the per-event mean. `repairs` holds one (status, changed) per event. churn_usd (in kw) prices
    each change of a still-valid plan; 0 by default, c0 as a sensitivity."""
    per = [event_cost(d, y, r, p, split, **kw) for d, y, r in zip(decisions, labels, repairs)]
    n = max(len(per), 1)
    usd = sum(x[0] for x in per) / n
    calls = sum(x[1] for x in per) / n
    succ = sum(x[2] for x in per) / n
    total = sum(x[3] for x in per) / n
    return {"per_event_llm_usd": usd, "per_event_calls": calls, "per_event_success": succ,
            "per_event_total_usd": total, "compile_usd": compile_usd,
            "by_m": {m: compile_usd + m * total for m in ms}}


def break_even(sys_cost, base_cost):
    """Smallest m with compile + m * per-event total below the baseline's; None if never."""
    gain = base_cost["per_event_total_usd"] - sys_cost["per_event_total_usd"]
    extra = sys_cost["compile_usd"] - base_cost["compile_usd"]
    if gain <= 0:
        return None
    return max(1, int(extra // gain) + 1) if extra > 0 else 1
