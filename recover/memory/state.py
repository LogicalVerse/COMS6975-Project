"""Compact working memory: a fixed library of observable yes/no predicates over memory records, plan and change.

These are the candidate distinctions a controller may retain. Controllers never see hidden labels; every
predicate is computed from encoder output, the current plan, the pre-change flight table, and the change
notice itself (which arrives in structured form from the airline feed or the requirement-update form).
"""
from recover.tasks.spec import to_min

PREDICATES = [
    "chg_cancel", "chg_delay", "chg_fee", "chg_requirement", "hits_plan", "hits_two",
    "aff_deadline_mandatory", "aff_budget_strict", "aff_must_companion",
    "delay_after_pref", "delay_after_limit", "fee_over_budget", "fee_over_limit", "req_violates_plan",
    "memory_gap", "plan_shared", "relayed_statement", "b_prefers_companion",
    "any_window", "any_meal", "any_loyalty", "any_carryon",
]


def observe_change(change):
    """The part of a change that is observable at decision time (no validity labels)."""
    kind = {"harmless": None}.get(change.change_type, change.change_type)
    if kind is None:   # a harmless update is still a cancellation or a delay of some flight
        kind = "delay" if change.new_arrival else "cancel"
    return {"kind": kind, "flight_number": change.flight_number, "new_arrival": change.new_arrival,
            "new_price": change.new_price, "requirement": change.requirement}


def _latest(records):
    latest = {}
    for r in records:
        latest[(r["subject"].lower(), r["kind"])] = r
    return latest


def _num(x):
    try:
        return float(str(x).replace(",", "").replace("$", ""))
    except (TypeError, ValueError):
        return None


def _time(x):
    try:
        return to_min(str(x).zfill(5))
    except (TypeError, ValueError):
        return None


def compute_predicates(records, plan, table0, obs):
    mem = _latest(records)
    plan = plan or {}
    affected = {n.lower() for n, fn in plan.items() if obs["flight_number"] and fn == obs["flight_number"]}
    if obs["requirement"]:
        affected.add(obs["requirement"]["traveler"].lower())

    def rec(name, kind):
        return mem.get((name, kind))

    p = dict.fromkeys(PREDICATES, False)
    p["chg_" + obs["kind"]] = True
    p["hits_plan"] = bool(affected)
    p["hits_two"] = len(affected) >= 2
    for name in affected:
        dl, bg = rec(name, "arrival_deadline"), rec(name, "budget")
        p["memory_gap"] |= dl is None or bg is None
        p["aff_deadline_mandatory"] |= bool(dl and dl["strength"] == "mandatory")
        p["aff_budget_strict"] |= bool(bg and bg["strength"] == "strict")
        if obs["kind"] == "delay" and dl and obs["new_arrival"]:
            arr, pref = _time(obs["new_arrival"]), _time(dl["value"])
            limit = pref if dl["strength"] == "mandatory" else (_time(dl["limit_value"]) or pref)
            p["delay_after_pref"] |= bool(arr is not None and pref is not None and arr > pref)
            p["delay_after_limit"] |= bool(arr is not None and limit is not None and arr > limit)
        if obs["kind"] == "fee" and bg and obs["new_price"] is not None:
            budget = _num(bg["value"])
            limit = budget if bg["strength"] == "strict" else (_num(bg["limit_value"]) or budget)
            p["fee_over_budget"] |= bool(budget is not None and obs["new_price"] > budget)
            p["fee_over_limit"] |= bool(limit is not None and obs["new_price"] > limit)
    for r in records:
        if r["kind"] == "companion":
            subj, other = r["subject"].lower(), (r["value"] or "").lower()
            if r["strength"] == "must" and (subj in affected or other in affected):
                p["aff_must_companion"] = True
            if r["strength"] == "prefer":
                p["b_prefers_companion"] = True
        if r["speaker"] and r["subject"] and r["speaker"].lower() != r["subject"].lower():
            p["relayed_statement"] = True
        if r["kind"] == "preference":
            text = (r["value"] or "").lower()
            p["any_window"] |= "window" in text or "aisle" in text
            p["any_meal"] |= "vegetarian" in text or "meal" in text
            p["any_loyalty"] |= "frequent" in text or "flyer" in text
            p["any_carryon"] |= "carry-on" in text or "carry on" in text
    if obs["requirement"]:
        fn = plan.get(next((n for n in plan if n.lower() == obs["requirement"]["traveler"].lower()), ""), None)
        if fn in table0:
            p["req_violates_plan"] = to_min(table0[fn]["ArrTime"]) > to_min(obs["requirement"]["deadline"])
    p["plan_shared"] = len(set(plan.values())) < len(plan)
    return p


def full_history_tokens(scenario):
    """Rough size of the raw history a full-history coordinator reads (for memory-size reporting)."""
    return sum(len(e["text"].split()) for e in scenario.events) * 4 // 3
