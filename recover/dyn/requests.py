"""Pass 6 requests: three sets per route, the hidden request, an independent checker and an oracle.

  known       what pass 5 handled: flight / hotel / dinner (its 7 request types), with an arrival deadline, a pet, a
              cuisine to avoid and budgets (firm or with a stated fallback)
  new_limits  known parts with 1-2 hard limits pass 5 had no field for (smoking, parties, visitors, room type, ratings,
              a cuisine to include, dinner cost, departure time, time in the air, ticket price), and sometimes a soft
              preference that must NOT become a limit
  new_parts   parts pass 5 could not book: attractions (2 or 3, sometimes of one kind) and the drive (instead of
              flights, sometimes with a cap on hours behind the wheel)

The hidden request uses the hand-written reference catalog's names (part, attribute, op, value) so that agreement can
be measured, but the CHECKER and ORACLE here do not use the catalog, parsers.py or tools.py: they read the raw columns
with their own code, so a parser bug in the agents' tools cannot also hide in the score. Plans are read by row id
(F/H/R/A/D prefixes from world.py), so a system may name its parts anything. tests/test_dyn.py checks that this checker
and the catalog-driven tools.evaluate agree on oracle plans and on broken ones.
"""
import itertools
import json
import math
import re

from recover.dyn import world as W
from recover.multi.common import NAMES, read_csv, rng_for, round_to, sha_text, to_hhmm, to_min
from recover.tasks.generator import T_DEADLINE_FLEX, T_DEADLINE_MAND, _pick_deadline

SETS = ("known", "new_limits", "new_parts")
NIGHTS = W.NIGHTS
PART_OF_PREFIX = {"F": "flight", "H": "hotel", "R": "dinner", "A": "attraction", "D": "drive"}
TABLE_OF = {"flight": "flights", "hotel": "accommodations", "dinner": "restaurants", "attraction": "attractions",
            "drive": "googleDistanceMatrix"}
PER_TRAVELER = {"flight"}
ID_RE = re.compile(r"^[FHRAD]\d{2}$")
WORDS = {2: "two", 3: "three"}

KNOWN_TYPES = {"F": ("flight",), "H": ("hotel",), "D": ("dinner",), "FH": ("flight", "hotel"), "FD": ("flight", "dinner"),
               "HD": ("hotel", "dinner"), "FHD": ("flight", "hotel", "dinner")}
LIMIT_TYPES = ("FH", "FD", "HD", "FHD")
PART_TYPES = {"HA": ("hotel", "attraction"), "DA": ("dinner", "attraction"), "HDA": ("hotel", "dinner", "attraction"),
              "FHA": ("flight", "hotel", "attraction"), "VH": ("drive", "hotel"), "VHD": ("drive", "hotel", "dinner"),
              "VA": ("drive", "attraction"), "VHA": ("drive", "hotel", "attraction")}
INTRO = {   # pass 5's phrasings, with "driving" replaced by the train (driving is now a part that can be booked)
    "F": ["{b} and I need flights from {o} to {d} on {date}. We're staying with family, so no hotel or meals to book.",
          "Can you get {b} and me on flights from {o} to {d} on {date}? That's all we need."],
    "H": ["{b} and I are taking the train to {d} on {date} and need a place to stay for {n} nights. We'll handle food ourselves.",
          "We just need somewhere to sleep in {d} for {n} nights from {date}; {b} and I are coming by train."],
    "D": ["{b} and I are already in {d} on {date} and want to book a dinner that evening. Nothing else needed.",
          "We live in {d}. Could you book {b} and me a dinner on {date}?"],
    "FH": ["{b} and I are flying from {o} to {d} on {date} and need a place to stay for {n} nights. We'll sort out food ourselves.",
           "Please book flights from {o} to {d} on {date} for {b} and me, plus somewhere to stay for {n} nights."],
    "FD": ["{b} and I are flying from {o} to {d} on {date} for the day; we need flights and a dinner booking on arrival. "
           "No hotel, we're staying with friends.",
           "Get {b} and me flights from {o} to {d} on {date} and a nice dinner that evening; we already have a place to stay."],
    "HD": ["{b} and I are taking the train to {d} on {date}. We need a place to stay for {n} nights and dinner the first evening.",
           "We're taking the train to {d} on {date}, so no flights. {b} and I need a place for {n} nights and a dinner booking that night."],
    "FHD": ["{b} and I are flying from {o} to {d} on {date} and staying {n} nights; we need flights, a place to stay and "
            "dinner on arrival night.",
            "Please plan it all for {b} and me: flights from {o} to {d} on {date}, a place for {n} nights and dinner that evening."],
    "HA": ["{b} and I are taking the train to {d} on {date} and staying {n} nights. Please book a place to stay and pick {k} "
           "attractions for us to visit. We'll sort out food ourselves.",
           "We need somewhere to stay in {d} for {n} nights from {date}, plus {k} attractions to visit while we're there; "
           "{b} and I are coming by train and will handle meals."],
    "DA": ["{b} and I are already in {d} on {date}. Please book dinner that evening and pick {k} attractions for us to see "
           "during the day.",
           "We live near {d}. Could you choose {k} attractions for {b} and me to visit on {date} and book dinner that night?"],
    "HDA": ["{b} and I are taking the train to {d} on {date} for {n} nights: we need a place to stay, dinner the first "
            "evening and {k} attractions to visit.",
            "Please plan our stay in {d} from {date}: a place for {n} nights, dinner on the first night and {k} attractions "
            "for {b} and me. We're coming by train."],
    "FHA": ["{b} and I are flying from {o} to {d} on {date} for {n} nights. Please book the flights and a place to stay, and "
            "pick {k} attractions for us. We'll sort out food ourselves.",
            "Book flights from {o} to {d} on {date} for {b} and me, somewhere to stay for {n} nights, and {k} attractions "
            "to visit. No restaurant bookings needed."],
    "VH": ["{b} and I will drive from {o} to {d} on {date}, so no flights. Please plan the drive and find a place to stay "
           "for {n} nights. We'll handle food.",
           "We're going by car from {o} to {d} on {date}, {b} and me. We need the drive planned and somewhere to stay for "
           "{n} nights; meals we'll handle."],
    "VHD": ["{b} and I are driving from {o} to {d} on {date}. Please plan the drive, a place for {n} nights and dinner the "
            "first evening.",
            "Road trip: {b} and I drive from {o} to {d} on {date}. Plan the drive for us, find a place for {n} nights and "
            "book dinner that night."],
    "VA": ["{b} and I are doing a day trip by car from {o} to {d} on {date}. Please plan the drive and pick {k} attractions "
           "to visit. No hotel or meals needed.",
           "We'll drive from {o} to {d} on {date} just for the day. Plan the drive and choose {k} attractions for {b} and "
           "me; nothing else to book."],
    "VHA": ["We're driving from {o} to {d} on {date}, {b} and me. We need the drive planned, a place for {n} nights and "
            "{k} attractions to visit.",
            "{b} and I will take the car from {o} to {d} on {date}. Please plan the drive, book a place for {n} nights and "
            "pick {k} attractions. We'll eat on our own."],
}
COVER = {"flight": "my flight", "hotel": "my half of the place", "dinner": "dinner"}
EXTRAS = ["A room with a view would be nice.", "Somewhere quiet, please, if possible.", "I'd love a window seat.",
          "Free parking would be handy."]
T_PET_MUST = "I'm bringing my dog, so the place has to allow pets."
T_PET_PREFER = "I'd like to bring my dog if the place allows pets; if not, he can stay with my sister."
T_AVOID_MUST = "I'm allergic to {c}, so dinner can't be at a place that serves {c}."
T_AVOID_PREFER = "I'm not a big fan of {c}, so I'd rather skip {c} places for dinner if we can."
KEYWORDS = {"museum": "museums", "park": "parks", "garden": "gardens", "zoo": "zoos", "beach": "beaches"}
T_KW_MUST = "Every attraction has to be one of the {kws}; {other} won't go to anything else."
T_KW_PREFER = "{Kws} would be nice if there are any, but anything interesting is fine."
T_DRIVE_MUST = "I don't want to spend more than {h} hours behind the wheel."

# New limits: (part, attribute, op), how to propose values from the rows, hard and soft phrasing.
NEW = {
    "smoking": ("hotel", "house_rules", "excludes", "I smoke, so the place has to allow smoking.",
                "I smoke, so a place that allows smoking would be nice, but I can always step outside."),
    "parties": ("hotel", "house_rules", "excludes", "We're having a few friends over one evening, so the place must "
                "allow parties.", None),
    "visitors": ("hotel", "house_rules", "excludes", "A friend who lives in {d} will come by, so the place must allow "
                 "visitors.", None),
    "entire": ("hotel", "room_type", "equals", "We need the entire place to ourselves; a private or shared room won't do.",
               "Having the whole place to ourselves would be lovely, but any room is fine."),
    "no_shared": ("hotel", "room_type", "one_of", "A private room or a whole place is fine, but we can't do a shared room.",
                  None),
    "hotel_rating": ("hotel", "rating", "at_least", "The place must have a review rating of at least {v}.",
                     "A place rated {v} or higher would be nice, but it's not a must."),
    "dinner_rating": ("dinner", "rating", "at_least", "The restaurant needs a rating of at least {v}; I don't want to "
                      "risk a bad meal.", "A restaurant rated {v} or more would be great, though it's not essential."),
    "cuisine_in": ("dinner", "cuisines", "includes", "Dinner has to be somewhere that serves {v}; I promised {other} {v} food.",
                   "I'd enjoy {v} for dinner if there's a good spot, but anything works."),
    "dinner_cost": ("dinner", "average_cost", "at_most", "Dinner can't cost more than ${v} per person.", None),
    "depart_after": ("flight", "departure_time", "at_least", "I can't take a flight that leaves before {v}; I work that "
                     "morning.", "I'd rather not fly out before {v}, but I can if I have to."),
    "flight_time": ("flight", "duration", "at_most", "I can't be on a plane for more than {v} minutes.",
                    "Ideally I'd be in the air for under {v} minutes, but it's not a big deal."),
    "ticket_price": ("flight", "price", "at_most", "My plane ticket itself can't be more than ${v}.", None),
}
RULE_OF = {"smoking": "smoking", "parties": "parties", "visitors": "visitors"}


# -- raw-column semantics (independent of parsers.py and the catalogs) -------------------------------------------------

def _num(x):
    m = re.search(r"-?\d[\d,]*(?:\.\d+)?", str(x if x is not None else ""))
    return float(m.group(0).replace(",", "")) if m else None


def _hm(x):
    m = re.match(r"^\s*(\d{1,2}):(\d{2})", str(x or ""))
    return int(m.group(1)) * 60 + int(m.group(2)) if m else None


def _mins(x):
    if isinstance(x, (int, float)):
        return float(x)
    hits = re.findall(r"(\d+(?:\.\d+)?)\s*(day|hour|hr|min)", str(x or ""), re.IGNORECASE)
    if not hits:
        return _num(x)
    return float(sum(float(v) * {"day": 1440, "hour": 60, "hr": 60, "min": 1}[u.lower()] for v, u in hits))


def _rules(x):
    return {s.strip()[3:].strip().lower() for s in str(x or "").split("&") if s.strip().lower().startswith("no ")}


def _cuisines(x):
    return {s.strip().lower() for s in str(x or "").split(",") if s.strip()}


VALUE = {   # (part, attribute) -> raw row -> value
    ("flight", "arrival_time"): lambda r: _hm(r["ArrTime"]),
    ("flight", "departure_time"): lambda r: _hm(r["DepTime"]),
    ("flight", "duration"): lambda r: _mins(r["ActualElapsedTime"]),
    ("flight", "price"): lambda r: _num(r["Price"]),
    ("hotel", "house_rules"): lambda r: _rules(r["house_rules"]),
    ("hotel", "room_type"): lambda r: str(r["room type"]).strip().lower(),
    ("hotel", "rating"): lambda r: _num(r["review rate number"]),
    ("dinner", "cuisines"): lambda r: _cuisines(r["Cuisines"]),
    ("dinner", "rating"): lambda r: _num(r["Aggregate Rating"]),
    ("dinner", "average_cost"): lambda r: _num(r["Average Cost"]),
    ("attraction", "name"): lambda r: str(r["Name"]).lower(),
    ("drive", "duration"): lambda r: _mins(r["duration"]),
}
WANT = {"arrival_time": _hm, "departure_time": _hm, "duration": _mins}
COST = {"flight": "Price", "hotel": "price", "dinner": "Average Cost"}


def ok(limit, row):
    """Does one raw row meet one hidden limit?"""
    got = VALUE[(limit["part"], limit["attribute"])](row)
    v, op = limit["value"], limit["op"]
    if op in ("at_most", "at_least"):
        w = WANT.get(limit["attribute"], _num)(v)
        return got is not None and w is not None and (got <= w if op == "at_most" else got >= w)
    if op == "equals":
        return got == str(v).strip().lower()
    if op == "one_of":
        return got in {str(x).strip().lower() for x in v}
    if op == "includes":
        return str(v).strip().lower() in got
    if op == "excludes":
        return str(v).strip().lower() not in got
    if op == "contains":
        return str(v).strip().lower() in got
    raise ValueError(f"unknown op {op}")


def share(part, row, n, nights=NIGHTS):
    if part not in COST:
        return 0.0
    v = _num(row[COST[part]]) or 0.0
    return v * nights / n if part == "hotel" else v


# -- oracle ------------------------------------------------------------------------------------------------------------

def _limits(travelers, part, who=None):
    return [x for t in travelers if who is None or t["name"] == who for x in t["limits"] if x["part"] == part]


def oracle(parts, travelers, rows, nights=NIGHTS):
    """Cheapest valid plan {part: id | [ids] | {name: id}} (group total, then ids), or None."""
    n = len(travelers)
    choices = {}
    for part, count in parts.items():
        if part in PER_TRAVELER:
            continue
        good = sorted((r for r in rows[TABLE_OF[part]] if all(ok(x, r) for x in _limits(travelers, part))),
                      key=lambda r: (share(part, r, n, nights), r["id"]))
        if count == 1:
            choices[part] = [[r] for r in good]
        else:                 # attractions cost nothing, so the first `count` qualifying rows are as good as any
            choices[part] = [good[:count]] if len(good) >= count else []
    best = None
    keys = sorted(choices)
    for combo in itertools.product(*(choices[k] for k in keys)):
        base = sum(share(k, r, n, nights) for k, sel in zip(keys, combo) for r in sel)
        own, cost = {}, 0.0
        for t in travelers:
            total = base
            if "flight" in parts:
                cands = [f for f in rows["flights"] if all(ok(x, f) for x in _limits(travelers, "flight", t["name"]))
                         and base + share("flight", f, n) <= _cap(t)]
                if not cands:
                    break
                f = min(cands, key=lambda f: (share("flight", f, n), f["id"]))
                own[t["name"]] = f["id"]
                total += share("flight", f, n)
            if total > _cap(t) + 1e-9:
                break
            cost += total
        else:
            plan = {k: (sel[0]["id"] if parts[k] == 1 else [r["id"] for r in sel]) for k, sel in zip(keys, combo)}
            if "flight" in parts:
                plan["flight"] = own
            key = (round(cost, 6), json.dumps(plan, sort_keys=True))
            if best is None or key < best[0]:
                best = (key, plan, cost)
    return None if best is None else {"plan": best[1], "group_total": best[2]}


def _cap(t):
    return math.inf if t.get("max_total") is None else t["max_total"]


# -- checker -----------------------------------------------------------------------------------------------------------

def collect(plan, names):
    """Row ids in a plan of any shape: {part: {"group": [ids], name: [ids]}} by id prefix."""
    lookup = {nm.lower(): nm for nm in names}
    out = {}

    def walk(v, who):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, lookup.get(str(k).strip().lower(), who))
        elif isinstance(v, (list, tuple)):
            for x in v:
                walk(x, who)
        elif isinstance(v, str) and ID_RE.match(v.strip().upper()):
            i = v.strip().upper()
            out.setdefault(PART_OF_PREFIX[i[0]], {}).setdefault(who or "group", []).append(i)
    walk(plan or {}, None)
    return out


def check(request, plan, rows=None):
    """Hidden score: every requested part booked (right count; each traveler their own flight), every row meets every
    hard limit, every traveler within their hard budget, and nothing unrequested booked."""
    rows = rows or load_rows(request)
    names = [t["name"] for t in request["travelers"]]
    parts, n, nights = request["parts"], len(names), request["nights"]
    index = {p: {r["id"]: r for r in rows[TABLE_OF[p]]} for p in TABLE_OF}
    got = collect(plan, names)
    checks = [("group", f"{p} booked but not requested", False) for p in got if p not in parts]
    picked = {}                                       # part -> {name: [rows]}
    for part, count in parts.items():
        g = got.get(part, {})
        if part in PER_TRAVELER:
            loose = g.get("group", [])
            for nm in names:
                ids = g.get(nm) or (loose if len(set(loose)) == 1 and len(g) == 1 else [])
                r = index[part].get(ids[0]) if len(set(ids)) == 1 else None
                checks.append((nm, f"{part}: one row booked that exists ({ids})", r is not None))
                if r is not None:
                    picked.setdefault(part, {})[nm] = [r]
        else:
            ids = list(dict.fromkeys(i for v in g.values() for i in v))
            rs = [index[part].get(i) for i in ids]
            checks.append(("group", f"{part}: {len(ids)} booked, {count} requested", len(ids) == count))
            checks.append(("group", f"{part}: rows {ids} exist", all(rs)))
            if all(rs) and len(ids) == count:
                picked[part] = {nm: rs for nm in names}
    if "hotel" in picked:
        h = picked["hotel"][names[0]][0]
        checks.append(("group", "hotel fits the group and the stay",
                       (_num(h["maximum occupancy"]) or 0) >= n and (_num(h["minimum nights"]) or 99) <= nights))
    complete = all(len(picked.get(p, {})) == n for p in parts)
    for t in request["travelers"]:
        for lim in t["limits"]:
            for r in picked.get(lim["part"], {}).get(t["name"], []):
                checks.append((t["name"], f"{r['id']}: {lim['part']}.{lim['attribute']} {lim['op']} {lim['value']!r}",
                               ok(lim, r)))
        if complete and t.get("max_total") is not None:
            tot = sum(share(p, r, n, nights) for p in parts for r in picked[p][t["name"]])
            checks.append((t["name"], f"total ${tot:.0f} <= ${t['max_total']:.0f}", tot <= t["max_total"] + 1e-9))
    over = any(p not in parts for p in got)
    return {"success": all(c[2] for c in checks), "satisfaction": sum(c[2] for c in checks) / max(len(checks), 1),
            "overbooked": over, "underbooked": not complete, "booked": sorted(got), "checks": checks}


def load_rows(request):
    return {table: (read_csv(path) if path else []) for table, path in request["tables"].items()}


# -- generation --------------------------------------------------------------------------------------------------------

def _pick_cuisine(restaurants, rng, exclude=()):
    counts = {}
    for r in restaurants:
        for c in r["Cuisines"].split(","):
            if c.strip():
                counts[c.strip()] = counts.get(c.strip(), 0) + 1
    good = sorted(c for c, k in counts.items() if 0.2 * len(restaurants) <= k <= 0.6 * len(restaurants)
                  and c.lower() not in {e.lower() for e in exclude})
    return rng.choice(good) if good else None


def _between(values, step, fmt=lambda v: v):
    """Round cut points (multiples of `step`) with some rows on each side."""
    vals = sorted(v for v in values if v is not None)
    if not vals:
        return []
    lo, hi = vals[0], vals[-1]
    cuts = range(int(math.ceil(lo / step) * step), int(hi) + 1, step)
    return [fmt(c) for c in cuts if any(v <= c for v in vals) and any(v > c for v in vals)]


def candidates(kind, rows, rng, avoid=None):
    """Possible values of a new limit on this route's rows."""
    part, attr, op = NEW[kind][:3]
    if kind in RULE_OF:
        return [RULE_OF[kind]]
    if kind == "entire":
        return ["Entire home/apt"]
    if kind == "no_shared":
        return [["Entire home/apt", "Private room"]]
    if kind == "hotel_rating":
        return [3, 4, 5]
    if kind == "dinner_rating":
        return [3.5, 4.0, 4.5]
    if kind == "cuisine_in":
        c = _pick_cuisine(rows["restaurants"], rng, exclude=[avoid] if avoid else [])
        return [c] if c else []
    if kind == "dinner_cost":
        return _between([_num(r["Average Cost"]) for r in rows["restaurants"]], 5)
    if kind == "depart_after":   # leaves at or after the cut, so some flights leave strictly before it
        deps = sorted(_hm(f["DepTime"]) for f in rows["flights"])
        return [to_hhmm(c) for c in range(5 * 60, 23 * 60, 30) if any(d < c for d in deps) and any(d >= c for d in deps)]
    if kind == "flight_time":
        return _between([_mins(f["ActualElapsedTime"]) for f in rows["flights"]], 15)
    if kind == "ticket_price":
        return _between([_num(f["Price"]) for f in rows["flights"]], 10)
    raise ValueError(kind)


def _text(kind, value, hard, ctx):
    tmpl = NEW[kind][3] if hard else NEW[kind][4]
    v = value
    if kind == "hotel_rating":
        v = f"{value:g}"
    elif kind == "dinner_rating":
        v = f"{value:.1f}"
    return tmpl.format(v=v, **ctx)


def _picked_row(plan, part, who, rows):
    i = plan[part][who] if part in PER_TRAVELER else plan[part]
    i = i[0] if isinstance(i, list) else i
    return next(r for r in rows[TABLE_OF[part]] if r["id"] == i)


def _with_limit(travelers, who, limit):
    return [{**t, "limits": t["limits"] + ([limit] if t["name"] == who else [])} for t in travelers]


def build_request(task, rows, tables, rset, rtype, kind_order=()):
    """One hidden request, or None if this route cannot support it."""
    parts_t = (KNOWN_TYPES if rset != "new_parts" else PART_TYPES)[rtype]
    rng = rng_for("pass6", task["task_id"], rset, rtype)
    if "drive" in parts_t and (not rows["googleDistanceMatrix"] or
                               _mins(rows["googleDistanceMatrix"][0]["duration"]) is None):
        return None
    if ("hotel" in parts_t and not rows["accommodations"]) or ("dinner" in parts_t and not rows["restaurants"]):
        return None
    k = rng.choice([2, 3]) if "attraction" in parts_t else None
    parts = {p: (k if p == "attraction" else 1) for p in parts_t}
    a_name, b_name = rng.sample(NAMES, 2)
    p = _pick_deadline([{"ArrTime": f["ArrTime"]} for f in rows["flights"]], rng) if "flight" in parts else None
    if "flight" in parts and p is None:
        return None
    avoid = _pick_cuisine(rows["restaurants"], rng) if "dinner" in parts else None
    pet = "hotel" in parts and rng.random() < 0.6 and any("pets" not in _rules(h["house_rules"])
                                                          for h in rows["accommodations"])
    firm = {x: rng.random() < 0.5 for x in ("deadline", "budget", "pet", "cuisine")}
    m = min(p + 180, 23 * 60 + 30) if p is not None else None
    a_lims = []
    if p is not None:
        a_lims.append({"part": "flight", "attribute": "arrival_time", "op": "at_most",
                       "value": to_hhmm(p) if firm["deadline"] else to_hhmm(m)})
    if pet and firm["pet"]:
        a_lims.append({"part": "hotel", "attribute": "house_rules", "op": "excludes", "value": "pets"})
    if avoid and firm["cuisine"]:
        a_lims.append({"part": "dinner", "attribute": "cuisines", "op": "excludes", "value": avoid})
    costed = [x for x in parts if x in COST]
    big = sum(max((_num(r[COST[x]]) or 0) for r in rows[TABLE_OF[x]]) for x in costed)
    b_budget = round_to(big + 100, 10) if costed else None
    travelers = [{"name": a_name, "max_total": None, "limits": a_lims},
                 {"name": b_name, "max_total": b_budget, "limits": []}]
    ctx = {"d": task["dest"], "other": b_name}
    said = {a_name: [], b_name: []}                    # extra sentences per speaker, in order
    new_kinds, soft, kw, drive_h = [], [], None, None

    if oracle(parts, travelers, rows) is None:
        return None
    if rset == "new_limits":
        usable = [x for x in kind_order if NEW[x][0] in parts]
        n_hard = 2 if rng.random() < 0.3 else 1
        for _ in range(n_hard):
            base = oracle(parts, travelers, rows)
            choice = None
            for kind in [x for x in usable if x not in {nk["kind"] for nk in new_kinds}
                         and not (x in ("entire", "no_shared") and {"entire", "no_shared"} & {nk["kind"] for nk in new_kinds})]:
                who = b_name if (NEW[kind][0] in PER_TRAVELER and rng.random() < 0.3) else a_name
                vals = candidates(kind, rows, rng, avoid)
                for value in rng.sample(vals, len(vals)):
                    lim = {"part": NEW[kind][0], "attribute": NEW[kind][1], "op": NEW[kind][2], "value": value}
                    trial = _with_limit(travelers, who, lim)
                    if oracle(parts, trial, rows) is None:
                        continue
                    binding = not ok(lim, _picked_row(base["plan"], lim["part"], who, rows))
                    if choice is None or (binding and not choice[3]):
                        choice = (kind, who, lim, binding)
                    if binding:
                        break
                if choice is not None and choice[3]:
                    break
            if choice is None:
                break
            kind, who, lim, binding = choice
            travelers = _with_limit(travelers, who, lim)
            new_kinds.append({"kind": kind, "who": who, "binding": binding, **lim})
            said[who].append(_text(kind, lim["value"], True, {**ctx, "other": b_name if who == a_name else a_name}))
        if not new_kinds:
            return None
        if rng.random() < 0.35:                         # a soft preference that must stay a preference
            used = {nk["kind"] for nk in new_kinds}
            opts = [x for x in usable if NEW[x][4] and x not in used and NEW[x][:2] not in {NEW[u][:2] for u in used}]
            if opts:
                kind = rng.choice(opts)
                vals = candidates(kind, rows, rng, avoid)
                if vals:
                    who = rng.choice([a_name, b_name])
                    soft.append({"kind": kind, "who": who, "value": rng.choice(vals)})
                    said[who].append(_text(kind, soft[-1]["value"], False,
                                           {**ctx, "other": b_name if who == a_name else a_name}))
    if rset == "new_parts":
        if "attraction" in parts:
            names_ = [r["Name"].lower() for r in rows["attractions"]]
            kws = [w for w in KEYWORDS if sum(w in x for x in names_) >= k and any(w not in x for x in names_)]
            roll = rng.random()
            if kws and roll < 0.5:
                kw = rng.choice(kws)
                lim = {"part": "attraction", "attribute": "name", "op": "contains", "value": kw}
                travelers = _with_limit(travelers, a_name, lim)
                new_kinds.append({"kind": "attraction_kind", "who": a_name, "binding": None, **lim})
                said[a_name].append(T_KW_MUST.format(kws=KEYWORDS[kw], other=b_name))
            elif kws and roll < 0.75:
                w = rng.choice(kws)
                soft.append({"kind": "attraction_kind", "who": a_name, "value": w})
                said[a_name].append(T_KW_PREFER.format(Kws=KEYWORDS[w].capitalize()))
        if "drive" in parts and rng.random() < 0.5:
            mins = _mins(rows["googleDistanceMatrix"][0]["duration"])
            drive_h = int(math.ceil(mins / 60)) + 1
            lim = {"part": "drive", "attribute": "duration", "op": "at_most", "value": drive_h * 60}
            travelers = _with_limit(travelers, a_name, lim)
            new_kinds.append({"kind": "drive_hours", "who": a_name, "binding": None, **lim})
            said[a_name].append(T_DRIVE_MUST.format(h=drive_h))

    best = oracle(parts, travelers, rows)
    if best is None:
        return None
    budget = stretch = None
    if costed:
        low = sum(share(x, _picked_row(best["plan"], x, a_name, rows), 2) for x in costed)
        budget = round_to(low + rng.randint(30, 100), 10)
        stretch = budget + round_to(rng.randint(60, 160), 10)
        travelers[0]["max_total"] = budget if firm["budget"] else stretch
    best = oracle(parts, travelers, rows)
    if best is None:
        return None

    events = []

    def add(session, speaker, text):
        events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text})
    add(1, a_name, rng.choice(INTRO[rtype]).format(b=b_name, o=task["origin"], d=task["dest"], date=task["date"],
                                                   n=NIGHTS, k=WORDS.get(k, k)))
    if p is not None:
        add(1, a_name, rng.choice(T_DEADLINE_MAND if firm["deadline"] else T_DEADLINE_FLEX).format(
            dest=task["dest"], p=to_hhmm(p), m=to_hhmm(m)))
    if costed:
        cover = ", ".join(COVER[x] for x in costed)
        add(1, a_name, f"My total for this ({cover}) can't go over ${budget}. That's a hard limit." if firm["budget"] else
            f"I'd like my total for this ({cover}) to stay under ${budget}, but I could stretch to ${stretch}.")
    if pet:
        add(1, a_name, T_PET_MUST if firm["pet"] else T_PET_PREFER)
    if avoid:
        add(1, a_name, (T_AVOID_MUST if firm["cuisine"] else T_AVOID_PREFER).format(c=avoid))
    for text in said[a_name]:
        add(1, a_name, text)
    for e in rng.sample(EXTRAS, rng.randint(0, 1)):
        add(1, a_name, e)
    add(2, b_name, (f"Sounds good. My total budget is ${b_budget}, firm" if costed else "Sounds good")
        + (", and any arrival time that day is fine." if p is not None else "."))
    for text in said[b_name]:
        add(2, b_name, text)

    rid = f"{task['task_id']}-{rset}-{rtype}"
    return {"request_id": rid, "task_id": task["task_id"], "set": rset, "type": rtype, "route": task["route"],
            "origin": task["origin"], "dest": task["dest"], "date": task["date"], "nights": NIGHTS,
            "names": [a_name, b_name], "parts": parts, "travelers": travelers, "new": new_kinds, "soft": soft,
            "events": events, "tables": tables, "oracle": best}


def build_set(tasks, rset, rows_of, tables_of):
    """One request of set `rset` per route, cycling through the set's types (and, for new limits, the kinds)."""
    types = list(KNOWN_TYPES if rset == "known" else LIMIT_TYPES if rset == "new_limits" else PART_TYPES)
    use = dict.fromkeys(NEW, 0)
    out, k = [], 0
    for task in tasks:
        rows, tables = rows_of(task), tables_of(task)
        for _ in range(len(types)):
            rtype = types[k % len(types)]
            k += 1
            rng = rng_for("pass6-kinds", task["task_id"], rtype)
            order = sorted(NEW, key=lambda x: (use[x], rng.random()))
            r = build_request(task, rows, tables, rset, rtype, order)
            if r is not None:
                for nk in r["new"]:
                    if nk["kind"] in use:
                        use[nk["kind"]] += 1
                out.append(r)
                break
    return out


def build(side, n_routes=None):
    """All three sets for a side's routes ('final': the 84 unused held-out routes; 'dev': train-side routes)."""
    tasks = W.routes(side)[:n_routes]
    W.flight_rows([f["FlightNumber"] for t in tasks for f in t["flights"]])      # one pass over the flights file
    cache = {}

    def rows_of(task):
        if task["task_id"] not in cache:
            cache[task["task_id"]] = W.route_rows(task)
        return cache[task["task_id"]]

    def tables_of(task):
        return W.write_tables(rows_of(task), task["route"])
    return {rset: build_set(tasks, rset, rows_of, tables_of) for rset in SETS}


def render(request):
    """The conversation, as the team sees it."""
    return "\n".join(f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in request["events"])


def public(request):
    """What a system may see: no hidden limits, parts or oracle."""
    return {k: request[k] for k in ("request_id", "set", "origin", "dest", "date", "nights", "names", "events", "tables")}


def summary(sets):
    out = {"sets": {}}
    for rset, reqs in sets.items():
        kinds, types = {}, {}
        for r in reqs:
            types[r["type"]] = types.get(r["type"], 0) + 1
            for nk in r["new"]:
                kinds.setdefault(nk["kind"], [0, 0])
                kinds[nk["kind"]][0] += 1
                kinds[nk["kind"]][1] += bool(nk["binding"])
        out["sets"][rset] = {"n": len(reqs), "types": types,
                             "new_kinds": {k: {"n": v[0], "binding": v[1]} for k, v in sorted(kinds.items())},
                             "with_soft_preference": sum(bool(r["soft"]) for r in reqs),
                             "flexible_budget": sum(1 for r in reqs if "stretch to" in render(r))}
    stable = [{k: v for k, v in r.items() if k != "tables"} for reqs in sets.values() for r in reqs]
    out["sha16"] = sha_text(json.dumps(stable, sort_keys=True))[:16]
    return out


def main():
    import argparse
    from recover import config
    ap = argparse.ArgumentParser(description="Build pass-6 requests (offline, $0).")
    ap.add_argument("side", choices=["final", "dev"])
    ap.add_argument("--n-routes", type=int, default=None)
    args = ap.parse_args()
    sets = build(args.side, args.n_routes)
    path = W.CACHE / f"requests_{args.side}.json"
    path.write_text(json.dumps(sets))
    s = summary(sets)
    out = config.ROOT / "experiments" / "pass6" / f"requests_{args.side}_summary.json"
    out.write_text(json.dumps(s, indent=1))
    print(json.dumps(s, indent=1))
    print("requests ->", path)


if __name__ == "__main__":
    main()
