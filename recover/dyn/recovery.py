"""Pass 6 recovery (secondary outcome): changes to booked rows, the team's own memory, engine-computed facts, and the
pre-declared rule written generically.

Changes (as in pass 5, against each system's own VALID first plan; only changes after which a valid plan exists):
  1  a probe of one hidden limit on a booked row: either it now breaks the hard limit, or (when the traveler stated a
     preferred value and a fallback) it moves past the preferred value but stays within the fallback, so the plan
     is still valid and a team that stored the preference as the limit would revise for nothing;
  2  a cancellation (the row disappears), a price rise, or a harmless edit of the same booked row.
Memory is what the team planned with: the last PARTS and REQUIREMENTS lines in its trace (the reader's lines if the
team never wrote its own). The facts are computed by the engine with the system's OWN catalog and memory, never with
the hidden request. The rule is pass 4's dependency rule, unchanged in meaning: revise when the change hits a booked
row and removes it, breaks a remembered hard limit, pushes a traveler over their remembered budget, or meets a
memory gap; otherwise keep the plan.
"""
import json
import re

from recover.dyn import parsers as P
from recover.dyn import requests as Q
from recover.dyn import tools as T
from recover.dyn import world as W
from recover.multi.common import rng_for, to_hhmm

ACTIONS = ("continue", "retrieve_validate", "revise_validate")
ENTRY = {"retrieve_validate": "3", "revise_validate": "1"}
REMOVED = {"flight": "Airline update: flight {id} ({label}) has been cancelled.",
           "hotel": "Listing update: {id} ({label}) cancelled the booking and is no longer available.",
           "dinner": "Restaurant update: {id} ({label}) is fully booked that night and can no longer take the reservation.",
           "attraction": "Attraction update: {id} ({label}) is closed that day."}
EDITED = {"ArrTime": "Airline update: flight {id} ({label}) is delayed and will now arrive at {v}.",
          "DepTime": "Airline update: flight {id} ({label}) has been rescheduled and now departs at {v}.",
          "ActualElapsedTime": "Airline update: flight {id} ({label}) has been rerouted and now takes {v}.",
          "Price": "Airline update: flight {id} ({label}) now carries a mandatory fee, so its price is ${v}.",
          "house_rules": "Listing update: {id} ({label}) changed its house rules; they are now: {v}.",
          "room type": "Listing update: {id} ({label}) is now offered only as: {v}.",
          "review rate number": "Listing update: {id} ({label}) now has a review rating of {v}.",
          "price": "Listing update: {id} ({label}) raised its price to ${v} per night.",
          "Cuisines": "Restaurant update: {id} ({label}) changed its menu; it now serves: {v}.",
          "Aggregate Rating": "Restaurant update: {id} ({label}) now has a rating of {v}.",
          "Average Cost": "Restaurant update: {id} ({label}) raised its prices; the average cost is now ${v} per person.",
          "duration": "Road update: the drive {id} now takes {v} because of roadworks."}
LABEL = {"flight": "Flight Number", "hotel": "NAME", "dinner": "Name", "attraction": "Name", "drive": "origin"}
COLUMN = {("flight", "arrival_time"): "ArrTime", ("flight", "departure_time"): "DepTime",
          ("flight", "duration"): "ActualElapsedTime", ("flight", "price"): "Price",
          ("hotel", "house_rules"): "house_rules", ("hotel", "room_type"): "room type",
          ("hotel", "rating"): "review rate number", ("dinner", "cuisines"): "Cuisines",
          ("dinner", "rating"): "Aggregate Rating", ("dinner", "average_cost"): "Average Cost",
          ("drive", "duration"): "duration"}


def _dur_text(minutes):
    return f"{int(minutes) // 60} hours {int(minutes) % 60} minutes"


def _break(lim, row, rng):
    """(column, new raw value) that makes `row` fail the hidden limit `lim`, or None."""
    part, attr, op, v = lim["part"], lim["attribute"], lim["op"], lim["value"]
    col = COLUMN.get((part, attr))
    if col is None:
        return None
    if attr in ("arrival_time", "departure_time"):
        w = Q._hm(v)
        new = w + rng.randint(1, 12) * 5 if op == "at_most" else w - rng.randint(1, 12) * 5
        return col, to_hhmm(max(5, min(new, 23 * 60 + 55)))
    if attr == "duration":
        return col, _dur_text(Q._mins(v) + rng.randint(2, 8) * 15) if op == "at_most" else None
    if op == "at_most":
        return col, str(int(Q._num(v) + rng.randint(1, 5) * 10))
    if op == "at_least":
        new = Q._num(v) - (1 if part == "hotel" else 0.5)
        return (col, f"{new:.1f}") if new >= 0 else None
    if attr == "house_rules" and op == "excludes":
        rules = [r.strip() for r in str(row.get(col) or "").split("&") if r.strip()]
        return col, " & ".join(rules + [f"No {v}"])
    if attr == "cuisines":
        items = [c.strip() for c in str(row.get(col) or "").split(",") if c.strip()]
        if op == "excludes":
            return col, ", ".join(items + [v])
        if op == "includes":
            left = [c for c in items if c.lower() != str(v).lower()]
            return (col, ", ".join(left)) if left else None
    if attr == "room_type":
        allowed = {str(x).lower() for x in (v if isinstance(v, list) else [v])}
        other = [t for t in ("Shared room", "Private room", "Entire home/apt") if t.lower() not in allowed]
        return (col, other[0]) if other else None
    return None


def _within(lim, flexible_pref, row, rng):
    """A move past a stated PREFERRED value that stays within the hard fallback `lim` (plan stays valid), or None."""
    part, attr, op = lim["part"], lim["attribute"], lim["op"]
    if (part, attr, op) != ("flight", "arrival_time", "at_most") or flexible_pref is None:
        return None
    lo, hi = max(Q._hm(flexible_pref), Q._hm(row["ArrTime"])) + 5, Q._hm(lim["value"])
    return ("ArrTime", to_hhmm(rng.randrange(lo, hi + 1, 5))) if lo <= hi else None


def _edit(rows, table, rid, col=None, value=None):
    out = {t: [dict(r) for r in rs] for t, rs in rows.items()}
    if col is None:
        out[table] = [r for r in out[table] if r["id"] != rid]
    else:
        for r in out[table]:
            if r["id"] == rid:
                r[col] = value
    return out


def _preferred_deadline(req, name):
    """The preferred arrival time a traveler stated before a fallback ("prefer ... by P, but anything before M")."""
    for e in req["events"]:
        if e["speaker"] == name:
            m = re.search(r"(?:prefer to land in .+? by|Arriving before) (\d{1,2}:\d{2})", e["text"])
            if m:
                return m.group(1)
    return None


def _stated_budget(req, name):
    """(budget, stretch) when a traveler said "stay under $B, but I could stretch to $S", else None."""
    for e in req["events"]:
        if e["speaker"] == name:
            m = re.search(r"stay under \$(\d+), but I could stretch to \$(\d+)", e["text"])
            if m:
                return int(m.group(1)), int(m.group(2))
    return None


def _within_budget(req, t, booked, index, rng):
    """A price rise on one of the traveler's costed rows that takes their total past the stated budget but not past
    the stretch amount (the plan stays valid), or None."""
    stated = _stated_budget(req, t["name"])
    if stated is None:
        return None
    n, nights = len(req["names"]), req["nights"]
    mine = [(part, rid) for part, rid, who in booked if Q.COST.get(part) and who in (t["name"], None)]
    total = sum(Q.share(part, index[part][rid], n, nights) for part, rid in mine)
    lo, hi = max(stated[0], int(total)) + 1, stated[1]
    if lo > hi or not mine:
        return None
    part, rid = rng.choice(mine)
    extra = rng.randint(lo, hi) - total
    per_row = extra * n / nights if part == "hotel" else extra
    old = Q._num(index[part][rid][Q.COST[part]]) or 0
    new = int(old + per_row)                       # rounding down keeps the total within the stretch amount
    return ("within_budget", part, rid, Q.COST[part], str(new)) if new > old else None


def generate_changes(req, plan, rows=None):
    """Up to two changes on rows of the plan (see the module docstring)."""
    rows = rows or Q.load_rows(req)
    rng = rng_for("pass6-changes", req["request_id"], json.dumps(plan, sort_keys=True))
    names = req["names"]
    got = Q.collect(plan, names)
    booked = []                                       # (part, row id, who)
    for part, by in got.items():
        for who, ids in by.items():
            for i in dict.fromkeys(ids):
                booked.append((part, i, None if who == "group" else who))
    index = {Q.PART_OF_PREFIX[r["id"][0]]: {} for t in rows.values() for r in t}
    for t in rows.values():
        for r in t:
            index[Q.PART_OF_PREFIX[r["id"][0]]][r["id"]] = r

    def make(idx, kind, part, rid, col, value, probe):
        table = Q.TABLE_OF[part]
        new_rows = _edit(rows, table, rid, col, value)
        cid = f"{req['request_id']}-c{idx}-{kind}"
        tables = W.write_tables(new_rows, cid)
        after = {**req, "tables": tables}
        row = index[part][rid]
        text = (REMOVED[part] if col is None else EDITED[col]).format(id=rid, label=row.get(LABEL[part], rid), v=value)
        return {"change_id": cid, "request_id": req["request_id"], "kind": kind, "part": part, "target": rid,
                "column": col, "value": value, "probe": probe, "text": text, "tables": tables,
                "plan_valid_after": Q.check(after, plan, new_rows)["success"],
                "feasible_after": Q.oracle(req["parts"], req["travelers"], new_rows) is not None}

    probes = []
    for t in req["travelers"]:
        wb = _within_budget(req, t, booked, index, rng)
        if wb:
            probes.append(wb)
        pref = _preferred_deadline(req, t["name"])
        for lim in t["limits"]:
            for part, rid, who in booked:
                if part != lim["part"] or (part in Q.PER_TRAVELER and who not in (t["name"], None)):
                    continue
                row = index[part][rid]
                w = _within(lim, pref, row, rng)
                if w:
                    probes.append(("within_" + lim["attribute"], part, rid, *w))
                b = _break(lim, row, rng)
                if b:
                    probes.append(("break_" + lim["attribute"], part, rid, *b))
    out = []
    if probes:
        kind, part, rid, col, value = rng.choice(probes)
        out.append(make(1, kind, part, rid, col, value, True))
    second = []
    for part, rid, _ in booked:
        row = index[part][rid]
        if part in REMOVED:
            second.append(("cancel", part, rid, None, None))
        cost_col = Q.COST.get(part)
        if cost_col:
            bump = rng.randint(2, 16) * 10 if part != "dinner" else rng.randint(1, 7) * 10
            second.append(("price", part, rid, cost_col, str(int((Q._num(row[cost_col]) or 0) + bump))))
        if part == "flight":
            second.append(("delay", part, rid, "ArrTime", to_hhmm(min(Q._hm(row["ArrTime"]) + rng.randint(4, 48) * 5,
                                                                       23 * 60 + 55))))
    if second:
        kind, part, rid, col, value = rng.choice(second)
        out.append(make(2, kind, part, rid, col, value, False))
    return [c for c in out if c["feasible_after"]]


# -- memory, facts, rule -----------------------------------------------------------------------------------------------

def _last_json(text, label):
    dec, found = json.JSONDecoder(), None
    for m in re.finditer(label + r"\s*:\s*", text or ""):
        try:
            obj, _ = dec.raw_decode(text, m.end())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, (dict, list)):
            found = obj
    return found


def memory_of(trace, reading=None):
    """The PARTS and REQUIREMENTS the team planned with: its last lines in the trace, else the reader's."""
    text = "\n".join(str(x[3]) for x in trace if len(x) > 3 and x[1] != "broadcast")
    parts, reqs = _last_json(text, "PARTS"), _last_json(text, "REQUIREMENTS")
    if reading is not None:
        parts = parts if parts is not None else reading["parts"]
        reqs = reqs if reqs is not None else reading["requirements"]
    return {"parts": parts or {}, "requirements": reqs or {}}


def facts(catalog, memory, plan, change, names, rows_after, nights):
    """Yes/no facts from the system's own catalog and memory (never the hidden request)."""
    f = {"hits_plan": False, "removed": False, "breaks_limit": False, "over_budget": False, "memory_gap": False,
         "unreadable_memory": False}
    got = Q.collect(plan, names)
    target, part_h = change["target"], change["part"]
    hit = [who for who, ids in got.get(part_h, {}).items() if target in ids]
    f["hits_plan"] = bool(hit)
    if not hit:
        return f
    table = Q.TABLE_OF[part_h]
    new_row = next((r for r in rows_after[table] if r["id"] == target), None)
    f["removed"] = new_row is None
    part_c = next((p["name"] for p in catalog["parts"] if p["table"] == table), None)
    try:
        reqs = T.norm_requirements(catalog, memory.get("requirements") or {}, names)
    except (ValueError, P.ParserError, AttributeError, TypeError):
        f["unreadable_memory"] = f["memory_gap"] = True
        return f
    affected = names if "group" in hit else [w for w in hit if w in names]
    for nm in affected:
        if new_row is not None and part_c is not None:
            for lim in reqs[nm]["limits"] if part_h in Q.PER_TRAVELER else [x for n2 in names for x in reqs[n2]["limits"]]:
                if lim["part"] == part_c:
                    try:
                        f["breaks_limit"] |= not T.holds(catalog, lim, new_row)
                    except P.ParserError:
                        f["memory_gap"] = True
        cap = reqs[nm]["max_total"]
        costed = [p for p in got if Q.COST.get(p)]
        if cap is None and costed:
            f["memory_gap"] = True
        elif cap is not None and new_row is not None:
            tot = 0.0
            for p, by in got.items():
                spec_name = next((c["name"] for c in catalog["parts"] if c["table"] == Q.TABLE_OF[p]), None)
                if spec_name is None:
                    continue
                ids = by.get(nm) or by.get("group") or []
                for i in dict.fromkeys(ids):
                    r = next((x for x in rows_after[Q.TABLE_OF[p]] if x["id"] == i), None)
                    if r is not None:
                        tot += T.share(catalog, spec_name, r, len(names), nights)
            f["over_budget"] |= tot > cap + 1e-9
    return f


def rule(f):
    """Pre-declared (pass 4's dependency rule, generic form)."""
    hit = f["hits_plan"] and (f["removed"] or f["breaks_limit"] or f["over_budget"] or f["memory_gap"])
    return "revise_validate" if hit else "continue"


def prefix(action, plan, change, evidence):
    quoted = "\n".join(f"- [Session {e['session']}] {e['speaker']}: \"{e['text']}\"" for e in evidence) or "- (none)"
    common = (f"A change was just reported (see the latest message). The affected travelers' original statements:\n"
              f"{quoted}\n\nCurrent plan:\nPLAN_JSON: {json.dumps(plan)}\n\n")
    if action == "retrieve_validate":
        return ("INTERVENTION (retrieve and validate): " + common + "Re-validate the current plan with check_booking on "
                "the CURRENT context file and every traveler's hard limits. If every check passes, approve the plan "
                "unchanged; otherwise send it back for revision.")
    return ("INTERVENTION (revise and validate): " + common + "The plan must be revised. Search the CURRENT context file "
            "for fresh options; the Planner will then re-plan, keeping parts of the plan that still meet every "
            "traveler's hard limits unless a change is forced.")


def change_message(change, context_path):
    return (f"[Session 3] {change['text']}\nThe request context file is now: {context_path} (it points to the current "
            "tables; use it for every show_options and check_booking call from now on). Options printed by "
            "show_options with the travelers' limits already meet those limits; check_booking decides whether a plan "
            "is valid.")


def memory_message(memory):
    return ("Team memory holds the parts and each traveler's hard limits the team planned with. Every agent uses them, "
            "and any PARTS or REQUIREMENTS line you write must copy them exactly:\n"
            f"PARTS: {json.dumps(memory['parts'])}\nREQUIREMENTS: {json.dumps(memory['requirements'])}")


def evidence(req, plan, change):
    got = Q.collect(plan, req["names"])
    hit = [w for w, ids in got.get(change["part"], {}).items() if change["target"] in ids]
    who = req["names"] if ("group" in hit or not hit) else hit
    return [e for e in req["events"] if e["speaker"] in who]
