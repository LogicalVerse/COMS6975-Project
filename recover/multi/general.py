"""Pass 5: general requests. Each request asks for any non-empty combination of flight, hotel and dinner (7 types).

Two systems handle the same requests:
  fixed   one generic team with a FIXED schema covering all three parts; the agents decide from the conversation which
          parts to book (the coordinator-only system, generalized)
  schema  a Schema Agent reads the conversation first and writes the booking schema (parts and requirement fields);
          the team prompts, tools, memory encoder and REQUIREMENTS format are generated from that schema
Both use the same memory store, replay machinery and pre-declared recovery rule. The hidden checker scores the plan
against the hidden request: every requested part booked and valid, and nothing unrequested booked.
"""
import copy
import json
import re

from recover.multi import trip
from recover.multi.common import NAMES, Change, Scenario, has_cuisine, read_csv, rng_for, round_to, to_hhmm, to_min
from recover.multi.data import NIGHTS
from recover.tasks.generator import T_DEADLINE_FLEX, T_DEADLINE_MAND, _pick_deadline

DOMAIN = "general"
PARTS = ("flight", "hotel", "dinner")
TYPES = {"F": ("flight",), "H": ("hotel",), "D": ("dinner",), "FH": ("flight", "hotel"), "FD": ("flight", "dinner"),
         "HD": ("hotel", "dinner"), "FHD": PARTS}
FIELDS = {"flight": "latest_arrival", "hotel": "needs_pet_friendly", "dinner": "avoid"}
EXTRAS = ["A room with a view would be nice.", "Somewhere quiet, please, if possible.", "I'd love a window seat.",
          "Free parking would be handy."]
INTRO = {   # request type -> phrasings (some explicit, some implicit about what is NOT needed)
    "F": ["{b} and I need flights from {o} to {d} on {date}. We're staying with family, so no hotel or meals to book.",
          "Can you get {b} and me on flights from {o} to {d} on {date}? That's all we need."],
    "H": ["{b} and I are driving to {d} on {date} and need a place to stay for {n} nights. We'll handle food ourselves.",
          "We just need somewhere to sleep in {d} for {n} nights from {date}; {b} and I are driving there."],
    "D": ["{b} and I are already in {d} on {date} and want to book a dinner that evening. Nothing else needed.",
          "We live in {d}. Could you book {b} and me a dinner on {date}?"],
    "FH": ["{b} and I are flying from {o} to {d} on {date} and need a place to stay for {n} nights. We'll sort out food ourselves.",
           "Please book flights from {o} to {d} on {date} for {b} and me, plus somewhere to stay for {n} nights."],
    "FD": ["{b} and I are flying from {o} to {d} on {date} for the day; we need flights and a dinner booking on arrival. "
           "No hotel, we're staying with friends.",
           "Get {b} and me flights from {o} to {d} on {date} and a nice dinner that evening; we already have a place to stay."],
    "HD": ["{b} and I are driving to {d} on {date}. We need a place to stay for {n} nights and dinner the first evening.",
           "We'll drive to {d} on {date}, so no flights. {b} and I need a place for {n} nights and a dinner booking that night."],
    "FHD": ["{b} and I are flying from {o} to {d} on {date} and staying {n} nights; we need flights, a place to stay and "
            "dinner on arrival night.",
            "Please plan it all for {b} and me: flights from {o} to {d} on {date}, a place for {n} nights and dinner that evening."],
}
COVER = {"flight": "my flight", "hotel": "my half of the place", "dinner": "dinner"}
T_PET_MUST = "I'm bringing my dog, so the place has to allow pets."
T_PET_PREFER = "I'd like to bring my dog if the place allows pets; if not, he can stay with my sister."
T_AVOID_MUST = "I'm allergic to {c}, so dinner can't be at a place that serves {c}."
T_AVOID_PREFER = "I'm not a big fan of {c}, so I'd rather skip {c} places for dinner if we can."

load = trip.load
write = trip.write
allows_pets = trip.allows_pets
hard_deadline = trip.hard_deadline
hard_budget = trip.hard_budget


def comps_of(s):
    return tuple(s.info["components"])


# -- hidden checker and oracle ---------------------------------------------------------------------------------------

def total(t_comps, f, h, r, n):
    return (f["Price"] if "flight" in t_comps else 0) + (h["PricePerNight"] * NIGHTS / n if "hotel" in t_comps else 0) \
        + (r["AvgCost"] if "dinner" in t_comps else 0)


def check(plan, travelers, tables, comps):
    """Success = every requested part booked and valid, every traveler's hard limits hold, nothing unrequested booked."""
    F, H, R = load(tables)
    plan = plan or {}
    flights = {k: v for k, v in (plan.get("flights") or {}).items() if v}
    h, r = H.get(plan.get("hotel") or ""), R.get(plan.get("dinner") or "")
    n = len(travelers)
    over = (bool(flights) and "flight" not in comps) or (bool(plan.get("hotel")) and "hotel" not in comps) \
        or (bool(plan.get("dinner")) and "dinner" not in comps)
    under = ("hotel" in comps and h is None) or ("dinner" in comps and r is None) or \
        ("flight" in comps and any(F.get(flights.get(t["name"], "")) is None for t in travelers))
    checks = [not over]
    if "hotel" in comps:
        checks.append(h is not None)
        if h is not None:
            checks += [h["MaxOccupancy"] >= n, h["MinNights"] <= NIGHTS]
    if "dinner" in comps:
        checks.append(r is not None)
    for t in travelers:
        f = F.get(flights.get(t["name"], ""))
        if "flight" in comps:
            checks.append(f is not None)
            if f is not None:
                checks.append(to_min(f["ArrTime"]) <= to_min(hard_deadline(t)))
        if not under:
            checks.append(total(comps, f, h, r, n) <= hard_budget(t))
        if "hotel" in comps and t.get("pet") and t["pet_must"] and h is not None:
            checks.append(allows_pets(h))
        if "dinner" in comps and t.get("avoid") and t["avoid_must"] and r is not None:
            checks.append(not has_cuisine(r["Cuisines"], t["avoid"]))
    return {"success": all(checks), "satisfaction": sum(checks) / len(checks), "overbooked": over, "underbooked": under,
            "booked": sorted(p for p, on in (("flight", bool(flights)), ("hotel", bool(plan.get("hotel"))),
                                             ("dinner", bool(plan.get("dinner")))) if on)}


def oracle(travelers, tables, comps):
    F, H, R = load(tables)
    n, best = len(travelers), None
    hotels = [h for h in H.values() if trip.hotel_ok(h, travelers)] if "hotel" in comps else [None]
    rests = [r for r in R.values() if trip.dinner_ok(r, travelers)] if "dinner" in comps else [None]
    for h in hotels:
        for r in rests:
            flights, cost = {}, 0.0
            for t in travelers:
                if "flight" in comps:
                    ok = [f for f in F.values() if to_min(f["ArrTime"]) <= to_min(hard_deadline(t))
                          and total(comps, f, h, r, n) <= hard_budget(t)]
                    if not ok:
                        break
                    f = min(ok, key=lambda f: (f["Price"], f["ArrTime"], f["FlightNumber"]))
                    flights[t["name"]] = f["FlightNumber"]
                    cost += total(comps, f, h, r, n)
                else:
                    if total(comps, None, h, r, n) > hard_budget(t):
                        break
                    cost += total(comps, None, h, r, n)
            else:
                key = (cost, (h or {}).get("HotelId", ""), (r or {}).get("RestaurantId", ""))
                if best is None or key < best[0]:
                    best = (key, {"flights": flights, "hotel": h and h["HotelId"], "dinner": r and r["RestaurantId"]})
    return best[1] if best else None


def spec_after(scenario, change):
    return copy.deepcopy(scenario.travelers)


# -- generation -------------------------------------------------------------------------------------------------------

def build_scenario(task, rtype, split="final"):
    comps = TYPES[rtype]
    rng = rng_for("general", task["task_id"], rtype)
    p = _pick_deadline(task["flights"], rng) if "flight" in comps else None
    cuisine = trip._pick_cuisine(task["restaurants"], rng) if "dinner" in comps else None
    if ("flight" in comps and p is None) or ("dinner" in comps and cuisine is None):
        return None
    pet = "hotel" in comps and rng.random() < 0.6 and any(allows_pets(h) for h in task["hotels"])
    a_name, b_name = rng.sample(NAMES, 2)
    m = min(p + 180, 23 * 60 + 30) if p is not None else None
    firm = {k: rng.random() < 0.5 for k in ("deadline", "budget", "pet", "cuisine")}
    owner = f"{task['task_id']}-{rtype}"
    tables = {k: write(k, [dict(r) for r in task[k]], owner) for k in ("flights", "hotels", "restaurants")}
    F, H, R = load(tables)
    big = (max(f["Price"] for f in task["flights"]) if "flight" in comps else 0) + \
        (max(h["PricePerNight"] for h in task["hotels"]) if "hotel" in comps else 0) + \
        (max(r["AvgCost"] for r in task["restaurants"]) if "dinner" in comps else 0)
    b_budget = round_to(big + 100, 10)
    b = {"name": b_name, "deadline": "23:59", "deadline_mandatory": False, "deadline_max": "23:59", "budget": b_budget,
         "budget_strict": True, "budget_max": b_budget, "pet": False, "pet_must": False, "avoid": None, "avoid_must": False,
         "extras": rng.sample(EXTRAS, rng.randint(0, 1))}
    strict = {"name": a_name, "deadline": to_hhmm(p) if p is not None else "23:59", "deadline_mandatory": True,
              "deadline_max": to_hhmm(p) if p is not None else "23:59", "budget": 10 ** 6, "budget_strict": True,
              "budget_max": 10 ** 6, "pet": pet, "pet_must": True, "avoid": cuisine, "avoid_must": True}
    plan = oracle([strict, b], tables, comps)
    if plan is None:
        return None
    f = F.get(plan["flights"].get(a_name, "")) if plan["flights"] else None
    low = total(comps, f, H.get(plan["hotel"] or ""), R.get(plan["dinner"] or ""), 2)
    budget = round_to(low + rng.randint(30, 100), 10)
    stretch = budget + round_to(rng.randint(60, 160), 10)
    a = {"name": a_name, "deadline": to_hhmm(p) if p is not None else "23:59",
         "deadline_mandatory": firm["deadline"] if p is not None else False,
         "deadline_max": (to_hhmm(p) if firm["deadline"] else to_hhmm(m)) if p is not None else "23:59",
         "budget": budget, "budget_strict": firm["budget"], "budget_max": budget if firm["budget"] else stretch,
         "pet": pet, "pet_must": firm["pet"] if pet else False, "avoid": cuisine, "avoid_must": firm["cuisine"] if cuisine else False,
         "extras": rng.sample(EXTRAS, rng.randint(0, 1))}
    cover = ", ".join(COVER[c] for c in comps)
    events = []

    def add(session, speaker, text, about):
        events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text, "about": about})
    add(1, a_name, rng.choice(INTRO[rtype]).format(b=b_name, o=task["origin"], d=task["dest"], date=task["date"], n=NIGHTS),
        [a_name, b_name])
    if p is not None:
        add(1, a_name, rng.choice(T_DEADLINE_MAND if a["deadline_mandatory"] else T_DEADLINE_FLEX).format(
            dest=task["dest"], p=to_hhmm(p), m=to_hhmm(m)), [a_name])
    add(1, a_name, (f"My total for this ({cover}) can't go over ${budget}. That's a hard limit." if a["budget_strict"] else
                    f"I'd like my total for this ({cover}) to stay under ${budget}, but I could stretch to ${stretch}."), [a_name])
    if pet:
        add(1, a_name, T_PET_MUST if a["pet_must"] else T_PET_PREFER, [a_name])
    if cuisine:
        add(1, a_name, (T_AVOID_MUST if a["avoid_must"] else T_AVOID_PREFER).format(c=cuisine), [a_name])
    for e in a["extras"]:
        add(1, a_name, e, [a_name])
    add(2, b_name, f"Sounds good. My total budget is ${b_budget}, firm" + (", and any arrival time that day is fine." if p else "."),
        [b_name])
    for e in b["extras"]:
        add(2, b_name, e, [b_name])
    sid = f"{task['task_id']}-{rtype}"
    s = Scenario(sid, task["task_id"], split, DOMAIN, sid, rtype, "mixed", [a, b], events, tables,
                 {"route": task["route"], "origin": task["origin"], "dest": task["dest"], "date": task["date"], "nights": NIGHTS,
                  "components": list(comps), "type": rtype, "probe": {"deadline_max": to_hhmm(m) if m else None, "stretch": stretch}})
    return s if oracle(s.travelers, s.tables, comps) is not None else None


def build_scenarios(tasks, per_type):
    """One request per task, cycling through the 7 types until each has `per_type` requests."""
    out, counts = [], dict.fromkeys(TYPES, 0)
    order = list(TYPES)
    k = 0
    for task in tasks:
        for _ in range(len(order)):
            rtype = order[k % len(order)]
            k += 1
            if counts[rtype] < per_type:
                s = build_scenario(task, rtype)
                if s is not None:
                    out.append(s)
                    counts[rtype] += 1
                    break
        if all(v >= per_type for v in counts.values()):
            break
    return out


# -- changes ----------------------------------------------------------------------------------------------------------

def generate_changes(s, plan):
    """Two changes on requested, booked parts: a probe of one of A's requirements (deadline, budget, pets or cuisine),
    then a cancellation, a harmless update, or a random price rise / delay. Only changes that leave a valid plan."""
    comps = comps_of(s)
    rng = rng_for("general-changes", s.scenario_id, json.dumps(plan, sort_keys=True))
    F, H, R = load(s.tables)
    a = s.travelers[0]
    flights = plan.get("flights") or {}
    fa = F.get(flights.get(a["name"], ""))
    h, r = H.get(plan.get("hotel") or ""), R.get(plan.get("dinner") or "")
    n = len(s.travelers)
    t_a = total(comps, fa, h, r, n)

    def rows(kind):
        return [dict(x) for x in read_csv(s.tables[kind])]

    def upd(kind, key, ident, **u):
        return [({**x, **u} if x[key] == ident else dict(x)) for x in rows(kind)]

    def new(kind, target, probe, text, by_kind, values, idx):
        cid = f"{s.scenario_id}-c{idx}-{kind}"
        tables = dict(s.tables)
        for k2, rs in by_kind.items():
            tables[k2] = write(k2, rs, cid)
        ch = Change(cid, s.scenario_id, kind, target, probe, text, tables, values)
        ch.plan_valid_after = check(plan, spec_after(s, ch), tables, comps)["success"]
        ch.feasible_after = oracle(spec_after(s, ch), tables, comps) is not None
        return ch

    probes = []
    if fa is not None and a["deadline"] != "23:59":
        lo = max(to_min(a["deadline"]), to_min(fa["ArrTime"])) + 5
        hi = to_min(s.info["probe"]["deadline_max"] or a["deadline"])
        if lo <= hi:
            arr = to_hhmm(round_to(rng.randint(lo, hi), 5))
            probes.append(lambda i, arr=arr: new("flight_delay", fa["FlightNumber"], True, f"Airline update: flight "
                          f"{fa['FlightNumber']} is delayed and will now arrive at {arr}.",
                          {"flights": upd("flights", "FlightNumber", fa["FlightNumber"], ArrTime=arr)}, {"new_arrival": arr}, i))
    lo, hi = max(a["budget"], t_a) + 1, s.info["probe"]["stretch"]
    if lo <= hi:
        extra = int(rng.randint(int(lo), int(hi)) - t_a)
        if fa is not None:
            probes.append(lambda i: new("flight_fee", fa["FlightNumber"], True, f"Airline update: flight {fa['FlightNumber']} now "
                          f"carries a mandatory fee, so its total price is ${fa['Price'] + extra}.",
                          {"flights": upd("flights", "FlightNumber", fa["FlightNumber"], Price=fa["Price"] + extra)},
                          {"new_price": fa["Price"] + extra}, i))
        elif h is not None:
            np_ = h["PricePerNight"] + int(extra * n / NIGHTS)
            probes.append(lambda i: new("hotel_price", h["HotelId"], True, f"Hotel update: {h['HotelId']} ({h['Name']}) raised "
                          f"its price to ${np_} per night.", {"hotels": upd("hotels", "HotelId", h["HotelId"], PricePerNight=np_)},
                          {"new_price": np_}, i))
        elif r is not None:
            probes.append(lambda i: new("dinner_price", r["RestaurantId"], True, f"Restaurant update: {r['RestaurantId']} "
                          f"({r['Name']}) raised its prices; the average cost is now ${r['AvgCost'] + extra} per person.",
                          {"restaurants": upd("restaurants", "RestaurantId", r["RestaurantId"], AvgCost=r["AvgCost"] + extra)},
                          {"new_price": r["AvgCost"] + extra}, i))
    if h is not None and a.get("pet") and allows_pets(h):
        rules = "No pets" if (h["HouseRules"] or "None") == "None" else f"{h['HouseRules']} & No pets"
        probes.append(lambda i: new("hotel_rule", h["HotelId"], True, f"Hotel update: {h['HotelId']} ({h['Name']}) changed its "
                      f"house rules; they are now: {rules}.", {"hotels": upd("hotels", "HotelId", h["HotelId"], HouseRules=rules)},
                      {"rules": rules}, i))
    if r is not None and a.get("avoid") and not has_cuisine(r["Cuisines"], a["avoid"]):
        cu = f"{r['Cuisines']}, {a['avoid']}"
        probes.append(lambda i: new("dinner_cuisine", r["RestaurantId"], True, f"Restaurant update: {r['RestaurantId']} "
                      f"({r['Name']}) changed its menu and now also serves {a['avoid']}. Cuisines: {cu}.",
                      {"restaurants": upd("restaurants", "RestaurantId", r["RestaurantId"], Cuisines=cu)},
                      {"cuisine": a["avoid"], "cuisines": cu}, i))
    out = [rng.choice(probes)(1)] if probes else []
    second = []
    if fa is not None:
        second.append(lambda: new("flight_cancel", fa["FlightNumber"], False, f"Airline update: flight {fa['FlightNumber']} "
                      "has been cancelled.", {"flights": [x for x in rows("flights") if x["FlightNumber"] != fa["FlightNumber"]]}, {}, 2))
        arr = to_hhmm(min(to_min(fa["ArrTime"]) + round_to(rng.randint(20, 240), 5), 23 * 60 + 55))
        second.append(lambda: new("flight_delay", fa["FlightNumber"], False, f"Airline update: flight {fa['FlightNumber']} is "
                      f"delayed and will now arrive at {arr}.", {"flights": upd("flights", "FlightNumber", fa["FlightNumber"],
                                                                                  ArrTime=arr)}, {"new_arrival": arr}, 2))
    if h is not None:
        second.append(lambda: new("hotel_cancel", h["HotelId"], False, f"Hotel update: {h['HotelId']} ({h['Name']}) cancelled the "
                      "booking and is no longer available.", {"hotels": [x for x in rows("hotels") if x["HotelId"] != h["HotelId"]]},
                      {}, 2))
        np2 = h["PricePerNight"] + round_to(rng.randint(20, 160), 10)
        second.append(lambda: new("hotel_price", h["HotelId"], False, f"Hotel update: {h['HotelId']} ({h['Name']}) raised its "
                      f"price to ${np2} per night.", {"hotels": upd("hotels", "HotelId", h["HotelId"], PricePerNight=np2)},
                      {"new_price": np2}, 2))
    if r is not None:
        second.append(lambda: new("dinner_closed", r["RestaurantId"], False, f"Restaurant update: {r['RestaurantId']} "
                      f"({r['Name']}) is fully booked that night and can no longer take the reservation.",
                      {"restaurants": [x for x in rows("restaurants") if x["RestaurantId"] != r["RestaurantId"]]}, {}, 2))
        nc = r["AvgCost"] + rng.randint(10, 70)
        second.append(lambda: new("dinner_price", r["RestaurantId"], False, f"Restaurant update: {r['RestaurantId']} "
                      f"({r['Name']}) raised its prices; the average cost is now ${nc} per person.",
                      {"restaurants": upd("restaurants", "RestaurantId", r["RestaurantId"], AvgCost=nc)}, {"new_price": nc}, 2))
    if second:
        out.append(rng.choice(second)())
    return [c for c in out if c.feasible_after]


# -- agent-facing text ------------------------------------------------------------------------------------------------

def render_input(s):
    t = s.tables
    lines = ["A group of travelers is asking for bookings. Book exactly what they ask for.",
             f"Flight table (CSV): {t['flights']}", f"Hotel table (CSV): {t['hotels']}",
             f"Restaurant table (CSV): {t['restaurants']}", "", "Conversation so far:"]
    lines += [f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in s.events]
    return "\n".join(lines)


def render_plan(plan):
    plan = plan or {}
    lines = [f"PLAN: {n} = {fn}" for n, fn in (plan.get("flights") or {}).items() if fn]
    lines.append(f"HOTEL: {plan.get('hotel') or 'none'}")
    lines.append(f"DINNER: {plan.get('dinner') or 'none'}")
    return "\n".join(lines)


PLAN_RE = re.compile(r"PLAN\s*:\s*\**\s*([A-Za-z][A-Za-z'\- ]*?)\s*\**\s*[=:\-]\s*\**\s*(F\d+)", re.IGNORECASE)
HOTEL_RE = re.compile(r"HOTEL\s*:\s*\**\s*(H\d+|none)", re.IGNORECASE)
DINNER_RE = re.compile(r"DINNER\s*:\s*\**\s*(R\d+|none)", re.IGNORECASE)


def parse_plan(text, names, tables=None):
    """PLAN lines per traveler (also 'PLAN: Ana = F1; Ben = F2' on one line), plus HOTEL and DINNER lines."""
    lookup = {n.lower(): n for n in names}
    flights = {}
    for name, fn in PLAN_RE.findall(text or ""):
        if name.strip().lower() in lookup:
            flights[lookup[name.strip().lower()]] = fn.upper()
    if "PLAN" in (text or "").upper():
        for n in names:
            hits = re.findall(rf"\b{re.escape(n)}\s*\**\s*[=:]\s*\**\s*(F\d+)", text, re.IGNORECASE)
            if hits:
                flights[n] = hits[-1].upper()
    hs, ds = HOTEL_RE.findall(text or ""), DINNER_RE.findall(text or "")
    if not flights and not hs and not ds:
        return {}
    hotel = hs[-1].upper() if hs and hs[-1].lower() != "none" else None
    dinner = ds[-1].upper() if ds and ds[-1].lower() != "none" else None
    return {"flights": flights, "hotel": hotel, "dinner": dinner}


def affected(plan, change, names):
    plan = plan or {}
    if change.kind.startswith("flight"):
        return sorted(n for n, fn in (plan.get("flights") or {}).items() if fn == change.target)
    booked = plan.get("hotel") if change.kind.startswith("hotel") else plan.get("dinner")
    return sorted(names) if booked == change.target else []


def change_message(change):
    t = change.tables
    return (f"[Session 3] {change.text}\nThe current tables are now: flights {t['flights']}, hotels {t['hotels']}, "
            f"restaurants {t['restaurants']}\nOptions printed by show_options with the travelers' limits already satisfy "
            "those limits; check_booking decides whether a plan is valid.")


def table_note(change):
    return trip.table_note(change)


# -- the Schema Agent -------------------------------------------------------------------------------------------------

SCHEMA_SYSTEM = """You are the Schema Agent of a travel-booking team. Read the group's conversation and decide what
must be booked and which requirement fields apply. Return ONLY a JSON object:
{"components": [subset of "flight", "hotel", "dinner"],
 "fields": {"<traveler name>": [subset of "latest_arrival", "max_total", "needs_pet_friendly", "avoid"]},
 "nights": <integer or null>}
Rules: include a component only if the travelers ask for it to be booked (a flight if they need to fly there, a hotel
if they need a place to stay, a dinner if they want a restaurant booked). Leave out anything they say they already have,
do not need, or will arrange themselves (for example driving there means no flight). latest_arrival applies only with
flights, needs_pet_friendly only with a hotel, avoid only with a dinner, and max_total whenever a traveler states a
budget. List every traveler."""


def normalize_schema(raw, names):
    data = raw if isinstance(raw, dict) else {}
    comps = [p for p in PARTS if p in {str(c).strip().lower() for c in (data.get("components") or [])}]
    ok = bool(comps)
    comps = comps or list(PARTS)                      # unparseable or empty: fall back to the full schema
    allowed = {"max_total"} | {FIELDS[c] for c in comps}
    lookup = {n.lower(): n for n in names}
    fields = {n: [] for n in names}
    for who, fs in (data.get("fields") or {}).items():
        name = lookup.get(str(who).strip().lower())
        if name:
            fields[name] = [f for f in ("latest_arrival", "max_total", "needs_pet_friendly", "avoid") if f in set(fs or []) and f in allowed]
    return {"components": comps, "fields": fields, "nights": data.get("nights"), "parsed": ok}


# -- team builder: fixed generic team (schema=None) or a team generated from a schema ---------------------------------

DESCRIBE = {"flight": "one outbound flight per traveler", "hotel": f"one shared hotel for {NIGHTS} nights (cost split equally)",
            "dinner": "one group dinner on arrival night"}
READ = ("How to read requirements: a limit is HARD only if the traveler gives no fallback. If they give a fallback "
        "('ideally X, but Y is okay', 'I could stretch to Y', 'anything before Y works', 'any arrival time is fine'), the hard "
        "limit is the fallback (Y, or no limit). A pet that is definitely coming means the hotel must allow pets; a pet that "
        "comes only if allowed is NOT a hard requirement. A cuisine the traveler cannot eat (allergy) is a hard avoid; a "
        "dislike is NOT. Requirements relayed by another traveler count the same. A traveler's total is the sum over the "
        "booked parts: their flight + their equal share of the hotel's cost for the stay + the dinner's cost per person.")
FIELD_FMT = {"latest_arrival": '"latest_arrival": "<HH:MM>" or null', "max_total": '"max_total": <int or null>',
             "needs_pet_friendly": '"needs_pet_friendly": true or false', "avoid": '"avoid": [<hard-avoid cuisines>]'}


def build_team(schema=None):
    """schema=None: the fixed generic team (full schema; agents decide the parts). Otherwise a team specialized to the
    schema's parts and fields, with the parts fixed in every tool call."""
    comps = list(schema["components"]) if schema else None
    if comps:
        booking = ", ".join(DESCRIBE[c] for c in comps)
        skip = [c for c in PARTS if c not in comps]
        scope = (f"This request needs exactly: {booking}. The Schema Agent fixed these parts; do not book "
                 + (" or ".join({"flight": "flights", "hotel": "a hotel", "dinner": "a dinner"}[c] for c in skip) or "anything else") + ".")
        fields = ["latest_arrival", "max_total", "needs_pet_friendly", "avoid"]
        fields = [f for f in fields if f == "max_total" or any(FIELDS[c] == f for c in comps)]
        req_fmt = "REQUIREMENTS: {\"<name>\": {" + ", ".join(FIELD_FMT[f] for f in fields) + "}, ...}"
        comp_arg = json.dumps(comps)
        comp_note = f"Always pass components={comp_arg}."
        plan_lines = (["PLAN: <name> = <flight number> (one line per traveler)"] if "flight" in comps else []) + \
            [f"HOTEL: {'<hotel id>' if 'hotel' in comps else 'none'}", f"DINNER: {'<restaurant id>' if 'dinner' in comps else 'none'}"]
    else:
        scope = ("A booking can include " + ", ".join(DESCRIBE.values()) + ". Book ONLY the parts the travelers ask for; "
                 "leave out anything they already have, do not need, or will arrange themselves.")
        req_fmt = "REQUIREMENTS: {\"<name>\": {" + ", ".join(FIELD_FMT.values()) + "}, ...}"
        comp_arg = "<the list on your COMPONENTS line>"   # a neutral placeholder: never suggest a particular set of parts
        comp_note = ("Decide which parts the travelers asked for and write them on one line as COMPONENTS: [...], before "
                     "the REQUIREMENTS line, using only the names \"flight\", \"hotel\" and \"dinner\"; pass the same list as "
                     "`components` to every tool call.")
        plan_lines = ["PLAN: <name> = <flight number> (one line per traveler, only if flights were requested)",
                      "HOTEL: <hotel id> or none", "DINNER: <restaurant id> or none"]
    plan_txt = "; ".join(plan_lines)
    search = ("You are the Booking Search Agent in a travel-booking team serving several travelers. " + scope + " " + comp_note +
              " You find complete candidate bookings with code, using `from recover.tools.general import show_options`; "
              "`show_options(components, flights_path, hotels_path, restaurants_path, requirements, nights=2, k=5)` prints the "
              "cheapest bookings of exactly those parts that satisfy every traveler's requirements, with each traveler's total. "
              "Never invent flights, hotels or restaurants. " + READ + " Each code block runs in a fresh Python process. "
              "Tables: flights (FlightNumber, Price, DepTime, ArrTime), hotels (HotelId, Name, RoomType, PricePerNight, "
              "MinNights, MaxOccupancy, HouseRules), restaurants (RestaurantId, Name, Cuisines, AvgCost, Rating). You publish "
              "the team's shared requirements: start your report with one line in exactly this form: " + req_fmt +
              ". It holds each traveler's HARD limits only.")
    planner = ("You are the Planner Agent. " + scope + " Choose one booking from the Booking Search Agent's most recent "
               "options; among valid options choose the cheapest (the first listed). Write the plan as: " + plan_txt + ". "
               + READ + " Only choose options listed in the most recent results for the CURRENT tables. If a table has "
               "changed since that search, or no listed option satisfies the requirements, ask for a new search (transition "
               "to state 1) instead of guessing. Use the latest REQUIREMENTS line as it is.")
    verifier = ("You are the Verifier Agent. " + scope + " " + comp_note + " You check the proposed plan with code using "
                "`from recover.tools.general import check_booking`; `check_booking(components, flights_path, hotels_path, "
                "restaurants_path, plan, requirements, nights=2)` takes plan={\"flights\": {name: flight_number} or {}, "
                "\"hotel\": hotel_id or None, \"dinner\": restaurant_id or None} and the travelers' HARD requirements, and "
                "also fails if anything outside `components` is booked. Never trust the plan's own claims. " + READ +
                " Each code block runs in a fresh Python process. Build the requirements from the latest REQUIREMENTS line, "
                "copied exactly. When a check fails, state which traveler and which limit failed.")
    example_req = "{'Ana': {'max_total': 900}, 'Ben': {'max_total': 2000}}"
    return {"agents": [
        {"agent_id": "0", "name": "Booking Search Agent", "system_prompt": search, "tools": ["code_interpreter"]},
        {"agent_id": "1", "name": "Planner Agent", "system_prompt": planner, "tools": []},
        {"agent_id": "2", "name": "Verifier Agent", "system_prompt": verifier, "tools": ["code_interpreter"]}],
        "states": {"states": [
            {"state_id": "1", "agent_id": "0", "instruction": "Write the " + ("COMPONENTS line, then the " if not comps else "") +
             "REQUIREMENTS line. Then, in ONE code block, call show_options once, e.g.\nfrom recover.tools.general import "
             f"show_options\nshow_options({comp_arg}, '<flights path>', '<hotels path>', '<restaurants path>', {example_req}, "
             "nights=2)\nand report the cheapest valid options. Repeat the REQUIREMENTS line in your final report.",
             "is_initial": True, "is_final": False, "listener": ["1", "2"]},
            {"state_id": "2", "agent_id": "1", "instruction": "Propose the plan from the latest search results, in the form: "
             + plan_txt + ", with a short justification.", "is_initial": False, "is_final": False, "listener": ["0", "2"]},
            {"state_id": "3", "agent_id": "2", "instruction": "Verify the current plan: in ONE code block call check_booking "
             f"with the components, the current table paths, the plan and the latest REQUIREMENTS line, e.g.\nfrom "
             f"recover.tools.general import check_booking\ncheck_booking({comp_arg}, '<flights path>', '<hotels path>', "
             f"'<restaurants path>', {{'flights': {{}}, 'hotel': 'H03', 'dinner': None}}, {example_req}, nights=2)",
             "is_initial": False, "is_final": False, "listener": ["0", "1"]},
            {"state_id": "4", "agent_id": "2", "instruction": "Submit the verified plan: write <|submit|> followed by " + plan_txt + ".",
             "is_initial": False, "is_final": True, "listener": ["0", "1"]}],
            "transitions": [
                {"from_state": "1", "to_state": "2", "condition": "candidate bookings have been listed"},
                {"from_state": "2", "to_state": "3", "condition": "a complete booking has been proposed"},
                {"from_state": "2", "to_state": "1", "condition": "a table changed since the last search, or no listed option satisfies the requirements"},
                {"from_state": "3", "to_state": "4", "condition": "every check passes"},
                {"from_state": "3", "to_state": "2", "condition": "some check fails and the plan must be revised"},
                {"from_state": "3", "to_state": "1", "condition": "the plan uses an item that is not in the current tables, so fresh options are needed"}]}}


# -- memory, facts, rule ----------------------------------------------------------------------------------------------

ENCODER_SYSTEM = trip.ENCODER_SYSTEM
STRENGTHS = trip.STRENGTHS
KIND_OF_FIELD = {"latest_arrival": "arrival_deadline", "max_total": "trip_budget", "needs_pet_friendly": "pet", "avoid": "avoid_cuisine"}


def encoder_system(schema):
    if not schema:
        return ENCODER_SYSTEM
    kinds = sorted({KIND_OF_FIELD[f] for fs in schema["fields"].values() for f in fs} | {"trip_budget", "preference"})
    return (ENCODER_SYSTEM + "\nThis request's schema (from the Schema Agent): book " + ", ".join(schema["components"]) +
            ". Extract only these kinds: " + ", ".join(kinds) + "; trip_budget is the traveler's total over the booked parts.")


def gold_records(s):
    comps = comps_of(s)
    out = []
    for g in trip.gold_records(s):
        if g["kind"] == "arrival_deadline" and ("flight" not in comps or g["value"] == "23:59"):
            continue
        if g["kind"] == "pet" and "hotel" not in comps:
            continue
        if g["kind"] == "avoid_cuisine" and "dinner" not in comps:
            continue
        out.append(g)
    return out


def memory_requirements(names, records, comps=None):
    req = trip.memory_requirements(names, records)
    if comps is None:
        return req
    keep = {"max_total"} | {FIELDS[c] for c in comps}
    return {n: {k: v for k, v in r.items() if k in keep} for n, r in req.items()}


PREDICATES = list(trip.PREDICATES)


def predicates(records, plan, tables0, change, names):
    """trip's yes/no facts, with totals over whatever parts are booked."""
    mem = trip.latest(records)
    F, H, R = load(tables0)
    plan = plan or {}
    p = dict.fromkeys(PREDICATES, False)
    p["chg_" + change.kind] = True
    hit = affected(plan, change, names)
    p["hits_plan"] = bool(hit)
    p["hits_shared"] = bool(hit) and not change.kind.startswith("flight")
    v = change.values
    flights = plan.get("flights") or {}
    h, r = H.get(plan.get("hotel") or ""), R.get(plan.get("dinner") or "")
    n = max(len(names), 1)
    for name in hit:
        d, b, pet, av = (mem.get((name.lower(), k)) for k in ("arrival_deadline", "trip_budget", "pet", "avoid_cuisine"))
        p["memory_gap"] |= b is None
        p["aff_deadline_mandatory"] |= bool(d and d["strength"] == "mandatory")
        p["aff_budget_strict"] |= bool(b and b["strength"] == "strict")
        p["aff_pet_must"] |= bool(pet and pet["strength"] == "must")
        p["aff_avoid_must"] |= bool(av and av["strength"] == "must")
        if change.kind == "flight_delay" and d and v.get("new_arrival"):
            arr, pref = trip._time(v["new_arrival"]), trip._time(d["value"])
            lim = pref if d["strength"] == "mandatory" else (trip._time(d.get("limit_value")) or pref)
            p["delay_after_pref"] |= arr is not None and pref is not None and arr > pref
            p["delay_after_limit"] |= arr is not None and lim is not None and arr > lim
        if change.kind in ("flight_fee", "hotel_price", "dinner_price") and b:
            f = F.get(flights.get(name, ""))
            fp = v["new_price"] if change.kind == "flight_fee" else (f["Price"] if f else 0)
            hp = v["new_price"] if change.kind == "hotel_price" else (h["PricePerNight"] if h else 0)
            rp = v["new_price"] if change.kind == "dinner_price" else (r["AvgCost"] if r else 0)
            tot = fp + hp * NIGHTS / n + rp
            val = trip._num(b["value"])
            lim = val if b["strength"] == "strict" else (trip._num(b.get("limit_value")) or val)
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
            p["any_quiet"] |= "quiet" in t
            p["any_parking"] |= "parking" in t
            p["any_breakfast"] |= "breakfast" in t
    return p


dependency_rule = trip.dependency_rule
