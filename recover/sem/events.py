"""Synthetic future events for a booked plan, labelled for free by the independent checker.

Table events change one attribute of one row (booked or not) or remove the row; requirement events change the hidden
spec, following the `Change.requirement` pattern of recover/tasks/generator.py (a traveler's deadline moves), plus a
budget revision, a pet added and a new traveler joining. A compiled program never sees requirement events' effect on
the spec, so a sound program must abstain on them. Composite events apply 2-3 events in order.

Held-out event types and 3-event compositions occur only when `final=True`.
"""
import copy
import random

from recover.sem.catalog import ROOM_TYPES, RULE_WORDS
from recover.sem.checker import check
from recover.sem.domain import NAMES, traveler_total

TABLE_KINDS = {
    "flight_price": ("flight", "price"), "flight_delay": ("flight", "arr"), "flight_dep_change": ("flight", "dep"),
    "flight_cancel": ("flight", None), "hotel_price": ("hotel", "price"), "hotel_rule_add": ("hotel", "rules"),
    "hotel_rule_remove": ("hotel", "rules"), "hotel_roomtype_change": ("hotel", "room_type"),
    "hotel_rating_change": ("hotel", "rating"), "hotel_cancel": ("hotel", None), "dinner_price": ("dinner", "cost"),
    "dinner_rating_change": ("dinner", "rating"), "dinner_cuisine_add": ("dinner", "cuisines"),
    "dinner_cuisine_remove": ("dinner", "cuisines"), "dinner_cancel": ("dinner", None),
}
REQ_KINDS = ("req_deadline", "req_budget", "req_pet", "req_new_traveler")
HELDOUT_EVENT_KINDS = {"flight_dep_change", "hotel_rating_change", "dinner_cuisine_remove"}
TABLE_OF = {"flight": "flights", "hotel": "hotels", "dinner": "restaurants"}


def _booked_ids(spec, part):
    plan = spec["plan"]
    if part == "flight":
        return sorted(set((plan.get("flight") or {}).values()))
    return [plan[part]] if plan.get(part) else []


def _pick_row(spec, tables, part, rng):
    booked = [r for r in _booked_ids(spec, part) if r in tables[TABLE_OF[part]]]
    others = [r for r in tables[TABLE_OF[part]] if r not in booked]
    if booked and (rng.random() < 0.7 or not others):
        return rng.choice(booked)
    return rng.choice(others) if others else None


def _new_value(kind, row, spec, tables, rng):
    if kind in ("flight_price", "hotel_price", "dinner_price"):
        key = "cost" if kind == "dinner_price" else "price"
        factor = rng.uniform(1.05, 2.0) if rng.random() < 0.7 else rng.uniform(0.6, 0.95)
        return max(1, int(round(row[key] * factor)))
    if kind == "flight_delay":
        return min(23 * 60 + 59, row["arr"] + rng.choice([10, 20, 30, 45, 60, 90, 120, 180, 240]))
    if kind == "flight_dep_change":
        return max(0, min(row["arr"] - 30, row["dep"] + rng.choice([-120, -60, -30, -15, 15, 30, 60])))
    if kind == "hotel_rule_add":
        wanted = [q["value"] for q in spec["reqs"] if q["kind"] == "house_rule"]
        pool = [w for w in RULE_WORDS if w not in row["rules"]]
        pref = [w for w in wanted if w in pool]
        return sorted(row["rules"] + [rng.choice(pref if pref and rng.random() < 0.5 else pool)]) if pool else None
    if kind == "hotel_rule_remove":
        return sorted(rng.sample(row["rules"], len(row["rules"]) - 1)) if row["rules"] else None
    if kind == "hotel_roomtype_change":
        return rng.choice([t for t in ROOM_TYPES if t != row["room_type"]])
    if kind in ("hotel_rating_change", "dinner_rating_change"):
        return round(max(0.0, min(5.0, row["rating"] + rng.choice([-2.0, -1.0, -0.5, -0.3, 0.3, 0.5]))), 1)
    if kind == "dinner_cuisine_add":
        named = [q["value"] for q in spec["reqs"] if q["kind"] == "cuisine_avoid"]
        pool = sorted({c for r in tables["restaurants"].values() for c in r["cuisines"]} - set(row["cuisines"]))
        pref = [c for c in named if c in pool]
        return sorted(row["cuisines"] + [rng.choice(pref if pref and rng.random() < 0.5 else pool)]) if pool else None
    if kind == "dinner_cuisine_remove":
        if len(row["cuisines"]) < 2:
            return None
        named = [q["value"] for q in spec["reqs"] if q["kind"] == "cuisine_include" and q["value"] in row["cuisines"]]
        drop = rng.choice(named) if named and rng.random() < 0.5 else rng.choice(row["cuisines"])
        return sorted(c for c in row["cuisines"] if c != drop)
    raise ValueError(kind)


def _requirement_event(kind, spec, tables, rng):
    names = spec["travelers"]
    who = rng.choice(names)
    plan = spec["plan"]
    if kind == "req_deadline":
        if "flight" not in spec["parts"]:
            return None
        arr = tables["flights"][plan["flight"][who]]["arr"]
        new = max(0, arr + rng.choice([-120, -60, -30, -10, 15, 45, 90]))
        return {"kind": kind, "part": None, "change": {"who": who, "kind": "arrive_by", "value": new}}
    if kind == "req_budget":
        total = traveler_total(plan, tables, who, spec["parts"], spec["nights"], len(names))
        new = int(round(total * rng.uniform(0.8, 1.25)))
        return {"kind": kind, "part": None, "change": {"who": who, "kind": "total_budget", "value": new}}
    if kind == "req_pet":
        if "hotel" not in spec["parts"]:
            return None
        return {"kind": kind, "part": None, "change": {"who": who, "kind": "house_rule", "value": "pets"}}
    if kind == "req_new_traveler":
        new = next(x for x in NAMES if x not in names)
        return {"kind": kind, "part": None, "change": {"new_traveler": new}}
    raise ValueError(kind)


def make_event(kind, spec, tables, rng):
    """One event of `kind`, or None if it does not apply to this conversation."""
    if kind in REQ_KINDS:
        return _requirement_event(kind, spec, tables, rng)
    part, column = TABLE_KINDS[kind]
    if part not in spec["parts"]:
        return None
    rid = _pick_row(spec, tables, part, rng)
    if rid is None:
        return None
    if column is None:
        return {"kind": kind, "part": part, "row": rid, "column": None}
    new = _new_value(kind, tables[TABLE_OF[part]][rid], spec, tables, rng)
    return None if new is None else {"kind": kind, "part": part, "row": rid, "column": column, "new": new}


def apply_event(spec, tables, event):
    """(spec', tables') after the event; inputs are not modified."""
    spec, tables = copy.deepcopy(spec), copy.deepcopy(tables)
    for e in (event["events"] if event["kind"] == "composite" else [event]):
        if e["kind"] in REQ_KINDS:
            ch = e["change"]
            if "new_traveler" in ch:
                spec["travelers"].append(ch["new_traveler"])
                continue
            spec["reqs"] = [q for q in spec["reqs"] if not (q["who"] == ch["who"] and q["kind"] == ch["kind"]
                                                           and ch["kind"] != "house_rule")]
            spec["reqs"].append({"id": f"q_ev{len(spec['reqs']) + 1}", "kind": ch["kind"], "who": ch["who"],
                                 "strength": "firm", "value": ch["value"], "limit": None,
                                 "scope": sorted(spec["parts"]) if ch["kind"] == "total_budget" else None,
                                 "hedged": False, "relayed_by": None, "session": 3, "revised_from": None})
            continue
        table = tables[TABLE_OF[e["part"]]]
        if e["row"] not in table:
            continue
        if e["column"] is None:
            del table[e["row"]]
        else:
            table[e["row"]][e["column"]] = e["new"]
    return spec, tables


def label(spec, tables, event):
    s2, t2 = apply_event(spec, tables, event)
    return int(check(spec["plan"], s2, t2)["valid"])


def sample_events(spec, tables, m, seed, final=False, broken_share=(0.3, 0.5), p_composite=0.15, p_req=0.15):
    """m labelled events with roughly the requested share of broken ones (quota sampling)."""
    rng = random.Random(f"{spec.get('conv_id', spec['task_id'])}:{seed}")
    table_kinds = [k for k in TABLE_KINDS if final or k not in HELDOUT_EVENT_KINDS]
    n_broken = round(m * rng.uniform(*broken_share))
    want = {0: n_broken, 1: m - n_broken}
    out, tries = [], 0
    while len(out) < m and tries < 60 * m:
        tries += 1
        if rng.random() < p_composite:
            size = rng.choice([2, 3] if final else [2])
            subs = [make_event(rng.choice(table_kinds + list(REQ_KINDS)), spec, tables, rng) for _ in range(size)]
            event = {"kind": "composite", "events": subs} if all(subs) else None
        else:
            kind = rng.choice(list(REQ_KINDS)) if rng.random() < p_req else rng.choice(table_kinds)
            event = make_event(kind, spec, tables, rng)
        if event is None:
            continue
        y = label(spec, tables, event)
        if want[y] > 0 or tries > 40 * m:
            want[y] -= 1
            kinds = [e["kind"] for e in event.get("events", [event])]
            out.append({"event": event, "y": y, "kinds": kinds,
                        "held_out_type": any(k in HELDOUT_EVENT_KINDS for k in kinds) or len(kinds) > 2})
    return out
