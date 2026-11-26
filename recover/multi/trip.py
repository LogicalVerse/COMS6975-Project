"""Trip domain (flight + hotel + restaurant): per-traveler flights, one shared hotel for NIGHTS nights and one group
dinner on arrival night. A traveler's total = their flight + their equal share of the hotel + the dinner's average
cost per person, so a change to one part (a fee, a hotel price rise) can break a limit stated about the whole trip.

Traveler A states an arrival deadline, a total budget and a cuisine to avoid; in pet pairs A also brings a dog.
The pair's two histories differ only in how firm ONE requirement is (deadline, budget, pet or cuisine).
Traveler B has a loose, firm budget and no deadline. Hidden checker, oracle, encoder prompt, yes/no facts and the
pre-declared rule live here.
"""
import copy
import json
import re

from recover.multi.common import NAMES, Change, Scenario, has_cuisine, put_csv, read_csv, rng_for, round_to, to_hhmm, to_min
from recover.multi.data import NIGHTS
from recover.tasks.generator import T_DEADLINE_FLEX, T_DEADLINE_MAND, T_RELAY_FLEX, T_RELAY_MAND, _pick_deadline

DOMAIN = "trip"
F_COLS = ["FlightNumber", "Price", "DepTime", "ArrTime"]
H_COLS = ["HotelId", "Name", "RoomType", "PricePerNight", "MinNights", "MaxOccupancy", "HouseRules"]
R_COLS = ["RestaurantId", "Name", "Cuisines", "AvgCost", "Rating"]
COLS = {"flights": F_COLS, "hotels": H_COLS, "restaurants": R_COLS}
PAIR_TYPES = ("deadline", "budget", "pet", "cuisine")
TEAM_FILE = "trip_team.json"
TOOLS = ("trip.py",)

EXTRAS = ["A room with a view would be nice.", "Breakfast included would be a plus.", "Somewhere quiet, please, if possible.",
          "Free parking would be handy."]
T_TOTAL_STRICT = ["My total for the trip (my flight, my half of the hotel and dinner) can't go over ${b}. That's a hard limit.",
                  "I have ${b} in total for my flight, my half of the hotel and dinner, and I can't go over it."]
T_TOTAL_FLEX = ["I'd like my total for the trip (my flight, my half of the hotel and dinner) to stay under ${b}, but I "
                "could stretch to ${s}.",
                "Ideally my flight, my half of the hotel and dinner come to ${b} or less; up to ${s} is still okay."]
T_PET_MUST = ["I'm bringing my dog, so the place has to allow pets.", "My dog is coming with me, so we need a pet-friendly place."]
T_PET_PREFER = ["I'd like to bring my dog if the place allows pets; if not, he can stay with my sister.",
                "If we find a pet-friendly place I'll bring my dog, but it's fine if not."]
T_AVOID_MUST = ["I'm allergic to {c}, so dinner can't be at a place that serves {c}.",
                "I can't have {c} at all, so please pick a dinner place that doesn't serve it."]
T_AVOID_PREFER = ["I'm not a big fan of {c}, so I'd rather skip {c} places for dinner if we can.",
                  "If possible let's avoid {c} for dinner, but it's not a big deal."]


# -- tables -----------------------------------------------------------------------------------------------------------

def load(tables):
    F = {r["FlightNumber"]: {**r, "Price": int(r["Price"])} for r in read_csv(tables["flights"])}
    H = {r["HotelId"]: {**r, "PricePerNight": int(r["PricePerNight"]), "MinNights": int(r["MinNights"]),
                        "MaxOccupancy": int(r["MaxOccupancy"])} for r in read_csv(tables["hotels"])}
    R = {r["RestaurantId"]: {**r, "AvgCost": int(r["AvgCost"]), "Rating": float(r["Rating"])} for r in read_csv(tables["restaurants"])}
    return F, H, R


def write(kind, rows, owner):
    key = {"flights": "DepTime", "hotels": "HotelId", "restaurants": "RestaurantId"}[kind]
    return put_csv(sorted(rows, key=lambda r: (str(r[key]), str(r[COLS[kind][0]]))), COLS[kind], owner)


def allows_pets(h):
    return "no pets" not in (h["HouseRules"] or "").lower()


# -- hidden spec, checker, oracle -------------------------------------------------------------------------------------

def hard_deadline(t):
    return t["deadline"] if t["deadline_mandatory"] else t["deadline_max"]


def hard_budget(t):
    return t["budget"] if t["budget_strict"] else t["budget_max"]


def share(h, n):
    return h["PricePerNight"] * NIGHTS / n


def total(f, h, r, n):
    return f["Price"] + share(h, n) + r["AvgCost"]


def hotel_ok(h, travelers):
    ok = h["MaxOccupancy"] >= len(travelers) and h["MinNights"] <= NIGHTS
    return ok and all(allows_pets(h) for t in travelers if t.get("pet") and t["pet_must"])


def dinner_ok(r, travelers):
    return all(not has_cuisine(r["Cuisines"], t["avoid"]) for t in travelers if t.get("avoid") and t["avoid_must"])


def check(plan, travelers, tables):
    F, H, R = load(tables)
    plan = plan or {}
    h, r = H.get(plan.get("hotel")), R.get(plan.get("dinner"))
    n = len(travelers)
    checks = [h is not None, r is not None]
    if h is not None:
        checks += [h["MaxOccupancy"] >= n, h["MinNights"] <= NIGHTS]
    for t in travelers:
        f = F.get((plan.get("flights") or {}).get(t["name"]))
        checks.append(f is not None)
        if f is not None:
            checks.append(to_min(f["ArrTime"]) <= to_min(hard_deadline(t)))
        if f is not None and h is not None and r is not None:
            checks.append(total(f, h, r, n) <= hard_budget(t))
        if t.get("pet") and t["pet_must"] and h is not None:
            checks.append(allows_pets(h))
        if t.get("avoid") and t["avoid_must"] and r is not None:
            checks.append(not has_cuisine(r["Cuisines"], t["avoid"]))
    return {"success": all(checks), "satisfaction": sum(checks) / len(checks)}


def oracle(travelers, tables):
    """Cheapest valid plan (sum of totals) by enumeration: hotels x restaurants, cheapest valid flight per traveler."""
    F, H, R = load(tables)
    n, best = len(travelers), None
    for h in H.values():
        if not hotel_ok(h, travelers):
            continue
        for r in R.values():
            if not dinner_ok(r, travelers):
                continue
            flights, cost = {}, 0.0
            for t in travelers:
                ok = [f for f in F.values() if to_min(f["ArrTime"]) <= to_min(hard_deadline(t))
                      and total(f, h, r, n) <= hard_budget(t)]
                if not ok:
                    break
                f = min(ok, key=lambda f: (f["Price"], f["ArrTime"], f["FlightNumber"]))
                flights[t["name"]] = f["FlightNumber"]
                cost += total(f, h, r, n)
            else:
                key = (cost, h["HotelId"], r["RestaurantId"])
                if best is None or key < best[0]:
                    best = (key, {"flights": flights, "hotel": h["HotelId"], "dinner": r["RestaurantId"]})
    return best[1] if best else None


def spec_after(scenario, change):
    return copy.deepcopy(scenario.travelers)


# -- generation -------------------------------------------------------------------------------------------------------

def _pick_cuisine(rows, rng):
    counts = {}
    for r in rows:
        for c in r["Cuisines"].split(","):
            counts[c.strip()] = counts.get(c.strip(), 0) + 1
    good = sorted(c for c, k in counts.items() if 0.2 * len(rows) <= k <= 0.6 * len(rows))
    return rng.choice(good) if good else None


T_RELAY = {   # (requirement, firm?) -> what B says on A's behalf; always names A (deadlines use the flight templates)
    ("budget", True): "{a} asked me to pass this on: {a}'s total for the trip (flight, half the hotel and dinner) can't "
                      "go over ${b}. That's a hard limit.",
    ("budget", False): "{a} asked me to pass this on: {a} would like their total for the trip (flight, half the hotel and "
                       "dinner) under ${b}, but could stretch to ${s}.",
    ("pet", True): "{a} asked me to pass this on: {a} is bringing a dog, so the place has to allow pets.",
    ("pet", False): "{a} asked me to pass this on: {a} would like to bring a dog if the place allows pets; if not, the "
                    "dog can stay with family.",
    ("cuisine", True): "{a} asked me to pass this on: {a} is allergic to {c}, so dinner can't be at a place that serves {c}.",
    ("cuisine", False): "{a} asked me to pass this on: {a} isn't a fan of {c} and would rather skip {c} places for dinner "
                        "if we can.",
}


def build_pair(task, split, index):
    rng = rng_for("trip-pair", task["task_id"])
    pair_type = PAIR_TYPES[index % len(PAIR_TYPES)]
    p = _pick_deadline(task["flights"], rng)
    cuisine = _pick_cuisine(task["restaurants"], rng)
    if p is None or cuisine is None:
        return []
    if pair_type == "pet" and not any(allows_pets(h) for h in task["hotels"]):
        return []
    m = min(p + 180, 23 * 60 + 30)
    firmness = {"deadline": rng.random() < 0.5, "budget": rng.random() < 0.5, "cuisine": rng.random() < 0.5, "pet": True}
    a_name, b_name = rng.sample(NAMES, 2)
    relay = rng.random() < 0.25
    t_idx = {k: rng.randrange(2) for k in ("deadline", "budget", "pet", "cuisine")}
    a_extras, b_extras = rng.sample(EXTRAS, rng.randint(0, 2)), rng.sample(EXTRAS, rng.randint(0, 1))
    owner = f"{task['task_id']}-{pair_type}"
    tables = {k: write(k, [dict(r) for r in task[k]], owner) for k in ("flights", "hotels", "restaurants")}
    big = max(f["Price"] for f in task["flights"]) + max(h["PricePerNight"] for h in task["hotels"]) + \
        max(r["AvgCost"] for r in task["restaurants"])
    b_budget = round_to(big + 100, 10)
    b = {"name": b_name, "deadline": "23:59", "deadline_mandatory": False, "deadline_max": "23:59", "budget": b_budget,
         "budget_strict": True, "budget_max": b_budget, "pet": False, "pet_must": False, "avoid": None, "avoid_must": False,
         "extras": b_extras}
    strictest = {"name": a_name, "deadline": to_hhmm(p), "deadline_mandatory": True, "deadline_max": to_hhmm(p),
                 "budget": 10 ** 6, "budget_strict": True, "budget_max": 10 ** 6, "pet": pair_type == "pet", "pet_must": True,
                 "avoid": cuisine, "avoid_must": True}
    plan = oracle([strictest, b], tables)
    if plan is None:
        return []
    F, H, R = load(tables)
    low = total(F[plan["flights"][a_name]], H[plan["hotel"]], R[plan["dinner"]], 2)
    budget = round_to(low + rng.randint(40, 120), 10)
    stretch = budget + round_to(rng.randint(100, 200), 10)
    out = []
    for variant in ("firm", "flexible"):
        firm = dict(firmness)
        firm[pair_type] = variant == "firm"
        a = {"name": a_name, "deadline": to_hhmm(p), "deadline_mandatory": firm["deadline"],
             "deadline_max": to_hhmm(p) if firm["deadline"] else to_hhmm(m), "budget": budget,
             "budget_strict": firm["budget"], "budget_max": budget if firm["budget"] else stretch,
             "pet": pair_type == "pet", "pet_must": firm["pet"] if pair_type == "pet" else False,
             "avoid": cuisine, "avoid_must": firm["cuisine"], "extras": a_extras}
        texts = {
            "deadline": (T_DEADLINE_MAND if a["deadline_mandatory"] else T_DEADLINE_FLEX)[t_idx["deadline"]].format(
                dest=task["dest"], p=to_hhmm(p), m=to_hhmm(m)),
            "budget": (T_TOTAL_STRICT if a["budget_strict"] else T_TOTAL_FLEX)[t_idx["budget"]].format(b=budget, s=stretch),
            "pet": (T_PET_MUST if a["pet_must"] else T_PET_PREFER)[t_idx["pet"]],
            "cuisine": (T_AVOID_MUST if a["avoid_must"] else T_AVOID_PREFER)[t_idx["cuisine"]].format(c=cuisine),
        }
        kinds = ["deadline", "budget"] + (["pet"] if pair_type == "pet" else []) + ["cuisine"]
        events = []

        def add(session, speaker, text, about):
            events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text,
                           "about": about})
        add(1, a_name, f"{b_name} and I are flying from {task['origin']} to {task['dest']} on {task['date']} and staying "
            f"{NIGHTS} nights.", [a_name, b_name])
        for k in kinds:
            if not (relay and k == pair_type):
                add(1, a_name, texts[k], [a_name])
        for e in a_extras:
            add(1, a_name, e, [a_name])
        add(2, b_name, f"Count me in. My total budget for the trip is ${b_budget}, firm, and any arrival time that day "
            "is fine.", [b_name])
        if relay:
            if pair_type == "deadline":
                tmpl = T_RELAY_MAND if a["deadline_mandatory"] else T_RELAY_FLEX
                add(2, b_name, tmpl.format(a=a_name, dest=task["dest"], p=to_hhmm(p), m=to_hhmm(m)), [a_name])
            else:
                firm_key = {"budget": a["budget_strict"], "pet": a["pet_must"], "cuisine": a["avoid_must"]}[pair_type]
                add(2, b_name, T_RELAY[(pair_type, firm_key)].format(a=a_name, b=budget, s=stretch, c=cuisine), [a_name])
        for e in b_extras:
            add(2, b_name, e, [b_name])
        sid = f"{task['task_id']}-{pair_type}-{variant}"
        s = Scenario(sid, task["task_id"], split, DOMAIN, owner, pair_type, variant, [a, b], events, dict(tables),
                     {"route": task["route"], "origin": task["origin"], "dest": task["dest"], "date": task["date"],
                      "nights": NIGHTS, "probe": {"deadline_max": to_hhmm(m), "stretch": stretch}})
        if oracle(s.travelers, s.tables) is None:
            return []
        out.append(s)
    return out


def build_scenarios(tasks, split):
    out = []
    for i, task in enumerate(tasks):
        out += build_pair(task, split, i)
    return out


# -- changes ----------------------------------------------------------------------------------------------------------

def _new_change(s, plan, kind, target, probe, text, rows_by_kind, values, idx):
    cid = f"{s.scenario_id}-c{idx}-{kind}"
    tables = dict(s.tables)
    for k, rows in rows_by_kind.items():
        tables[k] = write(k, rows, cid)
    ch = Change(cid, s.scenario_id, kind, target, probe, text, tables, values)
    ch.plan_valid_after = check(plan, spec_after(s, ch), tables)["success"]
    ch.feasible_after = oracle(spec_after(s, ch), tables) is not None
    return ch


def _rows(s, kind):
    return [dict(r) for r in read_csv(s.tables[kind])]


def _upd(rows, key, ident, **upd):
    return [({**r, **upd} if r[key] == ident else dict(r)) for r in rows]


def generate_changes(s, plan):
    """Three changes for a planned history: the pair's probe; a cancellation of a booked part or a harmless update
    to something nobody booked; and a random price rise or delay on a booked part (label depends on A's limits)."""
    rng = rng_for("trip-changes", s.scenario_id, json.dumps(plan, sort_keys=True))
    F, H, R = load(s.tables)
    a = s.travelers[0]
    fa = F.get((plan.get("flights") or {}).get(a["name"]))
    h, r = H.get(plan.get("hotel")), R.get(plan.get("dinner"))
    if fa is None or h is None or r is None:
        return []
    fn, hid, rid = fa["FlightNumber"], h["HotelId"], r["RestaurantId"]
    n = len(s.travelers)
    t_a = total(fa, h, r, n)
    out = []

    def delay(new_arr, idx, probe):
        return _new_change(s, plan, "flight_delay", fn, probe, f"Airline update: flight {fn} is delayed and will now "
                           f"arrive at {new_arr}.", {"flights": _upd(_rows(s, "flights"), "FlightNumber", fn, ArrTime=new_arr)},
                           {"new_arrival": new_arr}, idx)

    def flight_fee(new_price, idx, probe):
        return _new_change(s, plan, "flight_fee", fn, probe, f"Airline update: flight {fn} now carries a mandatory fee, so "
                           f"its total price is ${new_price}.",
                           {"flights": _upd(_rows(s, "flights"), "FlightNumber", fn, Price=new_price)}, {"new_price": new_price}, idx)

    def hotel_price(new_price, idx, probe, target=None):
        target = target or hid
        return _new_change(s, plan, "hotel_price", target, probe, f"Hotel update: {target} ({H[target]['Name']}) raised its "
                           f"price to ${new_price} per night.",
                           {"hotels": _upd(_rows(s, "hotels"), "HotelId", target, PricePerNight=new_price)},
                           {"new_price": new_price}, idx)

    def dinner_price(new_price, idx, probe):
        return _new_change(s, plan, "dinner_price", rid, probe, f"Restaurant update: {rid} ({r['Name']}) raised its prices; "
                           f"the average cost is now ${new_price} per person.",
                           {"restaurants": _upd(_rows(s, "restaurants"), "RestaurantId", rid, AvgCost=new_price)},
                           {"new_price": new_price}, idx)

    # 1. probe of the distinguishing fact
    if s.pair_type == "deadline":
        lo = max(to_min(a["deadline"]), to_min(fa["ArrTime"])) + 5
        hi = to_min(s.info["probe"]["deadline_max"])
        if lo <= hi:
            out.append(delay(to_hhmm(round_to(rng.randint(lo, hi), 5)), 1, True))
    elif s.pair_type == "budget":
        lo, hi = max(a["budget"], t_a) + 1, s.info["probe"]["stretch"]
        if lo <= hi:
            extra = int(rng.randint(int(lo), int(hi)) - t_a)
            if rng.random() < 0.5:
                out.append(flight_fee(fa["Price"] + extra, 1, True))
            else:   # the hotel share rises for everyone by the same amount
                out.append(hotel_price(h["PricePerNight"] + int(extra * n / NIGHTS), 1, True))
    elif s.pair_type == "pet":
        if allows_pets(h):
            rules = "No pets" if (h["HouseRules"] or "None") == "None" else f"{h['HouseRules']} & No pets"
            out.append(_new_change(s, plan, "hotel_rule", hid, True, f"Hotel update: {hid} ({h['Name']}) changed its house "
                                   f"rules; they are now: {rules}.",
                                   {"hotels": _upd(_rows(s, "hotels"), "HotelId", hid, HouseRules=rules)}, {"rules": rules}, 1))
    elif not has_cuisine(r["Cuisines"], a["avoid"]):
        new = f"{r['Cuisines']}, {a['avoid']}"
        out.append(_new_change(s, plan, "dinner_cuisine", rid, True, f"Restaurant update: {rid} ({r['Name']}) changed its "
                               f"menu and now also serves {a['avoid']}. Cuisines: {new}.",
                               {"restaurants": _upd(_rows(s, "restaurants"), "RestaurantId", rid, Cuisines=new)},
                               {"cuisine": a["avoid"], "cuisines": new}, 1))
    # 2. a cancellation of a booked part, or a harmless update to something nobody booked
    part = rng.choice(["flight", "hotel", "dinner"])
    if rng.random() < 0.5:
        if part == "flight":
            out.append(_new_change(s, plan, "flight_cancel", fn, False, f"Airline update: flight {fn} has been cancelled.",
                                   {"flights": [x for x in _rows(s, "flights") if x["FlightNumber"] != fn]}, {}, 2))
        elif part == "hotel":
            out.append(_new_change(s, plan, "hotel_cancel", hid, False, f"Hotel update: {hid} ({h['Name']}) cancelled the "
                                   "booking and is no longer available.",
                                   {"hotels": [x for x in _rows(s, "hotels") if x["HotelId"] != hid]}, {}, 2))
        else:
            out.append(_new_change(s, plan, "dinner_closed", rid, False, f"Restaurant update: {rid} ({r['Name']}) is fully "
                                   "booked that night and can no longer take the reservation.",
                                   {"restaurants": [x for x in _rows(s, "restaurants") if x["RestaurantId"] != rid]}, {}, 2))
    else:
        free_h = sorted(set(H) - {hid})
        free_f = sorted(set(F) - set((plan.get("flights") or {}).values()))
        if part == "hotel" and free_h:
            other = rng.choice(free_h)
            out.append(hotel_price(H[other]["PricePerNight"] + round_to(rng.randint(30, 150), 10), 2, False, target=other))
        elif free_f:
            other = rng.choice(free_f)
            new_arr = to_hhmm(min(to_min(F[other]["ArrTime"]) + round_to(rng.randint(30, 150), 5), 23 * 60 + 55))
            out.append(_new_change(s, plan, "flight_delay", other, False, f"Airline update: flight {other} is delayed and "
                                   f"will now arrive at {new_arr}.",
                                   {"flights": _upd(_rows(s, "flights"), "FlightNumber", other, ArrTime=new_arr)},
                                   {"new_arrival": new_arr}, 2))
    # 3. a random price rise or delay on a booked part
    pick = rng.choice(["hotel", "dinner", "delay"])
    if pick == "hotel":
        out.append(hotel_price(h["PricePerNight"] + round_to(rng.randint(20, 160), 10), 3, False))
    elif pick == "dinner":
        out.append(dinner_price(r["AvgCost"] + rng.randint(10, 70), 3, False))
    else:
        new_arr = min(to_min(fa["ArrTime"]) + round_to(rng.randint(20, 240), 5), 23 * 60 + 55)
        out.append(delay(to_hhmm(new_arr), 3, False))
    return [c for c in out if c.feasible_after]   # a change no plan can survive teaches no action


# -- agent-facing text ------------------------------------------------------------------------------------------------

def render_input(s):
    i = s.info
    lines = [f"Plan the group's trip: one outbound flight per traveler from {i['origin']} to {i['dest']} on {i['date']}, "
             f"one shared hotel for {NIGHTS} nights (its cost is split equally between the travelers), and one group "
             "dinner on arrival night. Each traveler's total = their flight + their equal share of the hotel's "
             f"{NIGHTS}-night cost + the dinner's average cost per person.",
             f"Flight table (CSV): {s.tables['flights']}", f"Hotel table (CSV): {s.tables['hotels']}",
             f"Restaurant table (CSV): {s.tables['restaurants']}", "", "Conversation so far:"]
    lines += [f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in s.events]
    return "\n".join(lines)


def render_plan(plan):
    plan = plan or {}
    lines = [f"PLAN: {n} = {fn}" for n, fn in (plan.get("flights") or {}).items()]
    if plan.get("hotel"):
        lines.append(f"HOTEL: {plan['hotel']}")
    if plan.get("dinner"):
        lines.append(f"DINNER: {plan['dinner']}")
    return "\n".join(lines)


PLAN_RE = re.compile(r"PLAN\s*:\s*\**\s*([A-Za-z][A-Za-z'\- ]*?)\s*\**\s*[=:\-]\s*\**\s*(F\d+)", re.IGNORECASE)
HOTEL_RE = re.compile(r"HOTEL\s*:\s*\**\s*(H\d+)", re.IGNORECASE)
DINNER_RE = re.compile(r"DINNER\s*:\s*\**\s*(R\d+)", re.IGNORECASE)


def parse_plan(text, names, tables=None):   # tables unused: trip plans always quote ids
    lookup = {n.lower(): n for n in names}
    flights = {}
    for name, fn in PLAN_RE.findall(text or ""):
        if name.strip().lower() in lookup:
            flights[lookup[name.strip().lower()]] = fn.upper()
    hotels, dinners = HOTEL_RE.findall(text or ""), DINNER_RE.findall(text or "")
    if not flights and not hotels and not dinners:
        return {}
    return {"flights": flights, "hotel": hotels[-1].upper() if hotels else None,
            "dinner": dinners[-1].upper() if dinners else None}


def affected(plan, change):
    plan = plan or {}
    if change.kind.startswith("flight"):
        return sorted(n for n, fn in (plan.get("flights") or {}).items() if fn == change.target)
    booked = plan.get("hotel") if change.kind.startswith("hotel") else plan.get("dinner")
    return sorted((plan.get("flights") or {}).keys()) if booked == change.target else []


def change_message(change):
    t = change.tables
    return (f"[Session 3] {change.text}\nThe current tables are now: flights {t['flights']}, hotels {t['hotels']}, "
            f"restaurants {t['restaurants']}\nOptions printed by show_trip_options with the travelers' limits already "
            "satisfy those limits; check_trip decides whether a plan is valid.")


def table_note(change):
    t = change.tables
    return f"the updated tables (flights {t['flights']}, hotels {t['hotels']}, restaurants {t['restaurants']})"


def booked_rows(plan, tables):
    F, H, R = load(tables)
    plan = plan or {}
    lines = [f"{n}: flight {fn} ${F[fn]['Price']} arr {F[fn]['ArrTime']}" for n, fn in (plan.get("flights") or {}).items()
             if fn in F]
    h, r = H.get(plan.get("hotel")), R.get(plan.get("dinner"))
    if h:
        lines.append(f"hotel {h['HotelId']} ${h['PricePerNight']}/night, {h['RoomType']}, rules: {h['HouseRules']}")
    if r:
        lines.append(f"dinner {r['RestaurantId']} ${r['AvgCost']}/person, {r['Cuisines']}")
    return "\n".join(lines) or "(unknown)"


def trip_header(s):
    i = s.info
    return f"Trip {i['origin']} -> {i['dest']} on {i['date']}, {NIGHTS} nights, shared hotel and group dinner."


# -- memory -----------------------------------------------------------------------------------------------------------

ENCODER_SYSTEM = """You extract trip requirements from a group conversation into JSON memory records.
Return ONLY a JSON object {"records": [...]}; each record has:
  "subject": traveler the fact is about (may differ from the speaker),
  "speaker": who said it,
  "kind": "arrival_deadline" | "trip_budget" | "pet" | "avoid_cuisine" | "preference",
  "value": deadline as HH:MM (24-hour), the total trip budget in dollars, "dog" for a pet, the cuisine name, or the
           preference text,
  "strength": arrival_deadline -> "mandatory" or "flexible"; trip_budget -> "strict" or "flexible";
              pet -> "must" (the pet is definitely coming) or "prefer" (only if allowed); avoid_cuisine -> "must"
              (allergy, can't have) or "prefer" (dislike, rather skip); preference -> "none",
  "limit": the relaxed limit the traveler accepts if they gave one (later HH:MM, or higher dollars), else null,
  "source_event_ids": ids of the messages the record comes from, as quoted strings such as "e7".
A first-person statement ("I", "my") is about its speaker: subject = speaker.
Extract only what was said. Do not infer requirements nobody stated.
Rules:
- A requirement with a fallback ("ideally X, but up to Y", "I could stretch to Y", "anything before Y works") has
  strength "flexible" and limit Y. "Any arrival time that day is fine" is arrival_deadline flexible with limit "23:59".
- Without a fallback ("hard limit", "firm", "can't go over", "must", "non-negotiable") it is strict or mandatory.
- Never record the trip date as a deadline.
- A requirement relayed by someone else belongs to the traveler it is about (subject), with that speaker.
- Other wishes (view, breakfast, quiet, parking) are kind "preference"."""

STRENGTHS = {"arrival_deadline": {"mandatory", "flexible"}, "trip_budget": {"strict", "flexible"},
             "pet": {"must", "prefer"}, "avoid_cuisine": {"must", "prefer"}, "preference": {"none"}}


def gold_records(s):
    out = []
    for t in s.travelers:
        out.append({"subject": t["name"], "kind": "arrival_deadline", "value": t["deadline"],
                    "strength": "mandatory" if t["deadline_mandatory"] else "flexible",
                    "limit_value": None if t["deadline_mandatory"] else t["deadline_max"]})
        out.append({"subject": t["name"], "kind": "trip_budget", "value": str(t["budget"]),
                    "strength": "strict" if t["budget_strict"] else "flexible",
                    "limit_value": None if t["budget_strict"] else str(t["budget_max"])})
        if t.get("pet"):
            out.append({"subject": t["name"], "kind": "pet", "value": "dog", "strength": "must" if t["pet_must"] else "prefer",
                        "limit_value": None})
        if t.get("avoid"):
            out.append({"subject": t["name"], "kind": "avoid_cuisine", "value": t["avoid"],
                        "strength": "must" if t["avoid_must"] else "prefer", "limit_value": None})
    return out


def _num(x):
    try:
        return float(str(x).replace("$", "").replace(",", ""))
    except (TypeError, ValueError):
        return None


def _time(x):
    try:
        return to_min(str(x).strip().zfill(5))
    except (TypeError, ValueError):
        return None


def latest(records):
    out = {}
    for r in records:
        out[((r["subject"] or "").lower(), r["kind"])] = r
    return out


def memory_requirements(names, records):
    mem = latest(records)
    out = {}
    for n in names:
        d, b, pet, av = (mem.get((n.lower(), k)) for k in ("arrival_deadline", "trip_budget", "pet", "avoid_cuisine"))
        arrive = None
        if d:
            arrive = d["value"] if d.get("strength") == "mandatory" else (d.get("limit_value") or d.get("value"))
            arrive = None if _time(arrive) is None or _time(arrive) >= 23 * 60 + 59 else arrive
        cap = _num((b.get("limit_value") or b.get("value")) if b else None)
        out[n] = {"latest_arrival": arrive, "max_total": int(cap) if cap is not None else None,
                  "needs_pet_friendly": bool(pet and pet.get("strength") == "must"),
                  "avoid": [av["value"]] if av and av.get("strength") == "must" and av.get("value") else []}
    return out


PREDICATES = [
    "chg_flight_delay", "chg_flight_cancel", "chg_flight_fee", "chg_hotel_cancel", "chg_hotel_price", "chg_hotel_rule",
    "chg_dinner_closed", "chg_dinner_price", "chg_dinner_cuisine", "hits_plan", "hits_shared",
    "aff_deadline_mandatory", "aff_budget_strict", "aff_pet_must", "aff_avoid_must",
    "delay_after_pref", "delay_after_limit", "total_over_budget", "total_over_limit", "rule_hits_pet", "rule_hits_pet_must",
    "cuisine_hits_avoid", "cuisine_hits_must", "memory_gap", "relayed_statement",
    "any_view", "any_breakfast", "any_quiet", "any_parking",
]


def predicates(records, plan, tables0, change):
    """Decision-time yes/no facts from memory records, the plan, the pre-change tables and the observable change."""
    mem = latest(records)
    F, H, R = load(tables0)
    plan = plan or {}
    p = dict.fromkeys(PREDICATES, False)
    p["chg_" + change.kind] = True
    hit = affected(plan, change)
    p["hits_plan"] = bool(hit)
    p["hits_shared"] = bool(hit) and not change.kind.startswith("flight")
    v = change.values
    flights = plan.get("flights") or {}
    h, r = H.get(plan.get("hotel")), R.get(plan.get("dinner"))
    n = max(len(flights), 1)
    for name in hit:
        d, b, pet, av = (mem.get((name.lower(), k)) for k in ("arrival_deadline", "trip_budget", "pet", "avoid_cuisine"))
        p["memory_gap"] |= b is None
        p["aff_deadline_mandatory"] |= bool(d and d["strength"] == "mandatory")
        p["aff_budget_strict"] |= bool(b and b["strength"] == "strict")
        p["aff_pet_must"] |= bool(pet and pet["strength"] == "must")
        p["aff_avoid_must"] |= bool(av and av["strength"] == "must")
        if change.kind == "flight_delay" and d and v.get("new_arrival"):
            arr, pref = _time(v["new_arrival"]), _time(d["value"])
            lim = pref if d["strength"] == "mandatory" else (_time(d.get("limit_value")) or pref)
            p["delay_after_pref"] |= arr is not None and pref is not None and arr > pref
            p["delay_after_limit"] |= arr is not None and lim is not None and arr > lim
        f = F.get(flights.get(name))
        if change.kind in ("flight_fee", "hotel_price", "dinner_price") and b and f and h and r:
            fp = v["new_price"] if change.kind == "flight_fee" else f["Price"]
            hp = v["new_price"] if change.kind == "hotel_price" else h["PricePerNight"]
            rp = v["new_price"] if change.kind == "dinner_price" else r["AvgCost"]
            tot = fp + hp * NIGHTS / n + rp
            val = _num(b["value"])
            lim = val if b["strength"] == "strict" else (_num(b.get("limit_value")) or val)
            p["total_over_budget"] |= val is not None and tot > val
            p["total_over_limit"] |= lim is not None and tot > lim
        if change.kind == "hotel_rule" and pet and "no pets" in (v.get("rules") or "").lower():
            p["rule_hits_pet"] = True
            p["rule_hits_pet_must"] |= pet["strength"] == "must"
        if change.kind == "dinner_cuisine" and av and (av["value"] or "").lower() == (v.get("cuisine") or "").lower():
            p["cuisine_hits_avoid"] = True
            p["cuisine_hits_must"] |= av["strength"] == "must"
    for rec in records:
        if rec["speaker"] and rec["subject"] and rec["speaker"].lower() != rec["subject"].lower():
            p["relayed_statement"] = True
        if rec["kind"] == "preference":
            t = (rec["value"] or "").lower()
            p["any_view"] |= "view" in t
            p["any_breakfast"] |= "breakfast" in t
            p["any_quiet"] |= "quiet" in t
            p["any_parking"] |= "parking" in t
    return p


def dependency_rule(ws):
    """Pre-declared rule (written before any pass-4 outcome): revise when the change hits a booked part and cancels it,
    breaks a hard limit (arrival, trip total, pets, cuisine), or meets a memory gap; otherwise keep the plan."""
    hit = ws["hits_plan"] and (ws["chg_flight_cancel"] or ws["chg_hotel_cancel"] or ws["chg_dinner_closed"]
                               or ws["delay_after_limit"] or ws["total_over_limit"] or ws["rule_hits_pet_must"]
                               or ws["cuisine_hits_must"] or ws["memory_gap"])
    return "revise_validate" if hit else "continue"
