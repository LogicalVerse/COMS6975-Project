"""Independent hidden checker and oracle for the open-requirement travel domain.

Plain per-kind Python over the normalized tables; it deliberately does not use the DSL interpreter, so a bug in one
cannot silently agree with the other (tests compare them). A plan is valid iff every requested part is booked and still
exists, the shared hotel fits the group and the stay, and every hard limit in the spec holds.
"""
import itertools

from recover.sem.domain import hard_limit, traveler_total


def _has(items, word):
    return any(str(x).lower() == str(word).lower() for x in items)


def _req_ok(q, plan, tables, spec):
    lim = hard_limit(q)
    kind, who = q["kind"], q["who"]
    if lim is None and q["strength"] != "firm":
        return True
    flights, hotels, rests = tables["flights"], tables["hotels"], tables["restaurants"]
    f = flights.get((plan.get("flight") or {}).get(who)) if "flight" in spec["parts"] else None
    h = hotels.get(plan.get("hotel")) if "hotel" in spec["parts"] else None
    r = rests.get(plan.get("dinner")) if "dinner" in spec["parts"] else None
    if kind == "arrive_by":
        return f is not None and f["arr"] <= lim
    if kind == "depart_after":
        return f is not None and f["dep"] >= lim
    if kind == "flight_price_max":
        return f is not None and f["price"] <= lim
    if kind == "total_budget":
        scope = [p for p in q["scope"] if p in spec["parts"]]
        return traveler_total(plan, tables, who, scope, spec["nights"], len(spec["travelers"])) <= lim
    if kind == "night_price_max":
        return h is not None and h["price"] <= lim
    if kind == "room_type":
        allowed = {q["value"]} | ({q["limit"]} if q["strength"] == "flexible" and q["limit"] else set())
        return h is not None and h["room_type"] in allowed
    if kind == "house_rule":
        return h is not None and not _has(h["rules"], q["value"])
    if kind == "rule_require":
        return h is not None and _has(h["rules"], q["value"])
    if kind == "hotel_rating_min":
        return h is not None and h["rating"] >= lim
    if kind == "cuisine_avoid":
        return r is not None and not _has(r["cuisines"], q["value"])
    if kind == "cuisine_include":
        return r is not None and _has(r["cuisines"], q["value"])
    if kind == "dinner_cost_max":
        return r is not None and r["cost"] <= lim
    if kind == "restaurant_rating_min":
        return r is not None and r["rating"] >= lim
    if kind == "same_flight":
        fl = plan.get("flight") or {}
        return fl.get(who) is not None and fl.get(who) == fl.get(q["value"])
    raise ValueError(kind)


def check(plan, spec, tables):
    """{'valid': bool, 'failed': [reason ids]} for a plan under a (possibly post-event) spec and tables."""
    plan = plan or {}
    parts, names, failed = spec["parts"], spec["travelers"], []
    if "flight" in parts:
        fl = plan.get("flight") or {}
        failed += [f"booked:flight:{t}" for t in names if fl.get(t) not in tables["flights"]]
    if "hotel" in parts:
        h = tables["hotels"].get(plan.get("hotel"))
        if h is None:
            failed.append("booked:hotel")
        else:
            if h["max_occ"] < len(names):
                failed.append("hotel:occupancy")
            if h["min_nights"] > spec["nights"]:
                failed.append("hotel:min_nights")
    if "dinner" in parts and plan.get("dinner") not in tables["restaurants"]:
        failed.append("booked:dinner")
    for q in spec["reqs"]:
        if not _req_ok(q, plan, tables, spec):
            failed.append(q["id"])
    return {"valid": not failed, "failed": failed}


def plan_cost(plan, spec, tables):
    n = len(spec["travelers"])
    return sum(traveler_total(plan, tables, t, spec["parts"], spec["nights"], n) for t in spec["travelers"])


def oracle(spec, tables):
    """Cheapest valid plan (sum of travelers' totals), by enumeration; None if no plan is valid.

    For each hotel x restaurant, travelers' flights are chosen jointly over the cheapest few valid options each
    (exact when travelers do not constrain one another; same_flight couples them and is enumerated)."""
    parts, names = spec["parts"], spec["travelers"]
    hotels = list(tables["hotels"]) if "hotel" in parts else [None]
    rests = list(tables["restaurants"]) if "dinner" in parts else [None]
    best = None
    for hid, rid in itertools.product(hotels, rests):
        base = {"flight": None, "hotel": hid, "dinner": rid}
        if "flight" in parts:
            options = []
            for t in names:
                ok = []
                for fid in sorted(tables["flights"], key=lambda k: (tables["flights"][k]["price"], k)):
                    trial = dict(base, flight={x: fid for x in names})
                    own = [q for q in spec["reqs"] if q["who"] == t and q["kind"] != "same_flight"]
                    if all(_req_ok(q, trial, tables, spec) for q in own):
                        ok.append(fid)
                options.append(ok)
            combos = itertools.product(*options) if all(options) else []
            candidates = []
            for combo in itertools.islice(combos, 5000):
                plan = dict(base, flight=dict(zip(names, combo)))
                if check(plan, spec, tables)["valid"]:
                    candidates.append(plan)
        else:
            candidates = [base] if check(base, spec, tables)["valid"] else []
        for plan in candidates:
            key = (round(plan_cost(plan, spec, tables), 4), str(plan))
            if best is None or key < best[0]:
                best = (key, plan)
    return best[1] if best else None
