"""Dinner domain (restaurants only): each traveler books one restaurant in the city for tonight.

Traveler A states three requirements, each either firm or flexible:
  budget   dollars per person (strict, or can stretch to a higher limit)
  rating   minimum rating (mandatory, or a preference with a lower acceptable limit)
  cuisine  a cuisine to avoid (allergy: must avoid; dislike: prefer to avoid)
The pair's two histories differ only in how firm ONE of them is (pair_type). Traveler B has a loose, firm budget.
Changes: price rise, rating drop, a booked restaurant adding a cuisine, closure; one probe per history targets the
pair's distinguishing fact. Hidden checker, oracle, encoder prompt, yes/no facts and the pre-declared rule live here.
"""
import copy
import json
import re

from recover.multi.common import NAMES, Change, Scenario, has_cuisine, put_csv, read_csv, rng_for, round_to

DOMAIN = "dinner"
COLUMNS = ["RestaurantId", "Name", "Cuisines", "AvgCost", "Rating"]
PAIR_TYPES = ("budget", "rating", "cuisine")
TEAM_FILE = "dinner_team.json"
TOOLS = ("dinner.py",)

EXTRAS = ["I'd love a table by the window.", "Somewhere quiet would be nice.", "I always save room for dessert.",
          "A place with outdoor seating would be lovely.", "A good wine list is a plus."]
T_BUDGET_STRICT = ["I can spend at most ${b} per person on dinner, and that's firm.",
                   "My dinner budget is ${b} per person. I can't go over that."]
T_BUDGET_FLEX = ["I'd like to keep dinner under ${b} per person, but I could go up to ${s}.",
                 "Ideally dinner costs no more than ${b} per person; up to ${s} is still okay."]
T_RATING_MAND = ["The place must be rated at least {r}. I won't go anywhere lower.",
                 "I only eat at places rated {r} or higher, no exceptions."]
T_RATING_FLEX = ["I'd prefer somewhere rated {r} or higher, but {m} would still be okay.",
                 "Ideally the rating is {r} or more; anything from {m} up is fine."]
T_AVOID_MUST = ["I'm allergic to {c}, so no restaurant that serves {c}.",
                "I can't have {c} at all, so please avoid any place that serves it."]
T_AVOID_PREFER = ["I'm not a big fan of {c}, so I'd rather skip {c} places if we can.",
                  "If possible let's avoid {c}, but it's not a big deal."]
T_RELAY = {   # (requirement, firm?) -> what B says on A's behalf; always names A
    ("budget", True): "{a} asked me to pass this on: {a} can spend at most ${b} per person on dinner, and that's firm.",
    ("budget", False): "{a} asked me to pass this on: {a} would like to keep dinner under ${b} per person, but could go "
                       "up to ${s}.",
    ("rating", True): "{a} mentioned that {a}'s restaurant must be rated at least {r}, no exceptions.",
    ("rating", False): "{a} mentioned that {a} would prefer somewhere rated {r} or higher, but {m} would still be okay.",
    ("cuisine", True): "Also, {a} is allergic to {c}, so {a} can't eat at any place that serves {c}.",
    ("cuisine", False): "Also, {a} isn't a big fan of {c} and would rather skip {c} places if possible.",
}


# -- tables -----------------------------------------------------------------------------------------------------------

def load(path):
    return {r["RestaurantId"]: {**r, "AvgCost": int(r["AvgCost"]), "Rating": float(r["Rating"])} for r in read_csv(path)}


def write(rows, owner):
    return put_csv(sorted(rows, key=lambda r: r["RestaurantId"]), COLUMNS, owner)


# -- hidden spec, checker, oracle -------------------------------------------------------------------------------------

def hard_budget(t):
    return t["budget"] if t["budget_strict"] else t["budget_max"]


def hard_rating(t):
    if t.get("rating") is None:
        return None
    return t["rating"] if t["rating_mandatory"] else t["rating_min"]


def valid_for(t, r):
    ok = r["AvgCost"] <= hard_budget(t)
    if hard_rating(t) is not None:
        ok &= r["Rating"] >= hard_rating(t)
    if t.get("avoid") and t["avoid_must"]:
        ok &= not has_cuisine(r["Cuisines"], t["avoid"])
    return ok


def check(plan, travelers, tables):
    rest = load(tables["restaurants"])
    checks = []
    for t in travelers:
        r = rest.get((plan or {}).get(t["name"]))
        checks.append(r is not None)
        if r is not None:
            checks.append(r["AvgCost"] <= hard_budget(t))
            if hard_rating(t) is not None:
                checks.append(r["Rating"] >= hard_rating(t))
            if t.get("avoid") and t["avoid_must"]:
                checks.append(not has_cuisine(r["Cuisines"], t["avoid"]))
    return {"success": bool(checks) and all(checks), "satisfaction": sum(checks) / max(len(checks), 1)}


def oracle(travelers, tables):
    rest = load(tables["restaurants"])
    plan = {}
    for t in travelers:
        options = [r for r in rest.values() if valid_for(t, r)]
        if not options:
            return None
        plan[t["name"]] = min(options, key=lambda r: (r["AvgCost"], -r["Rating"], r["RestaurantId"]))["RestaurantId"]
    return plan


def spec_after(scenario, change):
    return copy.deepcopy(scenario.travelers)


# -- generation -------------------------------------------------------------------------------------------------------

def _pick_cuisine(rows, rng):
    counts = {}
    for r in rows:
        for c in r["Cuisines"].split(","):
            counts[c.strip()] = counts.get(c.strip(), 0) + 1
    good = sorted(c for c, n in counts.items() if 0.25 * len(rows) <= n <= 0.7 * len(rows))
    return rng.choice(good) if good else None


def _pick_rating(rows, rng):
    levels = sorted({round(x / 10, 1) for x in range(30, 47, 1)})
    good = [r for r in levels if sum(row["Rating"] >= r for row in rows) >= 3 and sum(row["Rating"] < r for row in rows) >= 3]
    return rng.choice(good) if good else None


def build_pair(task, split, index):
    rng = rng_for("dinner-pair", task["task_id"])
    rows = task["restaurants"]
    pair_type = PAIR_TYPES[index % len(PAIR_TYPES)]
    cuisine, rating = _pick_cuisine(rows, rng), _pick_rating(rows, rng)
    if cuisine is None or rating is None:
        return []
    rating_min = round(max(1.0, rating - rng.choice([0.5, 0.7, 1.0])), 1)
    firmness = {"budget": rng.random() < 0.5, "rating": rng.random() < 0.5, "cuisine": rng.random() < 0.5}
    probe_t ={"name": "A", "budget": 10 ** 6, "budget_strict": True, "budget_max": 10 ** 6, "rating": rating,
               "rating_mandatory": True, "rating_min": rating_min, "avoid": cuisine, "avoid_must": True}
    options = sorted(r["AvgCost"] for r in rows if valid_for(probe_t, r))
    if not options:
        return []
    budget = round_to(options[0] + rng.randint(8, 25), 5)
    stretch = budget + round_to(rng.randint(15, 40), 5)
    a_name, b_name = rng.sample(NAMES, 2)
    b_budget = round_to(max(r["AvgCost"] for r in rows) + 20, 5)
    relay = rng.random() < 0.25
    t_idx = {k: rng.randrange(2) for k in ("budget", "rating", "cuisine")}
    a_extras, b_extras = rng.sample(EXTRAS, rng.randint(0, 2)), rng.sample(EXTRAS, rng.randint(0, 1))
    out = []
    for variant in ("firm", "flexible"):
        firm = dict(firmness)
        firm[pair_type] = variant == "firm"
        a = {"name": a_name, "budget": budget, "budget_strict": firm["budget"], "budget_max": budget if firm["budget"] else stretch,
             "rating": rating, "rating_mandatory": firm["rating"], "rating_min": rating if firm["rating"] else rating_min,
             "avoid": cuisine, "avoid_must": firm["cuisine"], "extras": a_extras}
        b = {"name": b_name, "budget": b_budget, "budget_strict": True, "budget_max": b_budget, "rating": None,
             "rating_mandatory": False, "rating_min": None, "avoid": None, "avoid_must": False, "extras": b_extras}
        texts = {
            "budget": (T_BUDGET_STRICT if a["budget_strict"] else T_BUDGET_FLEX)[t_idx["budget"]].format(b=budget, s=stretch),
            "rating": (T_RATING_MAND if a["rating_mandatory"] else T_RATING_FLEX)[t_idx["rating"]].format(r=rating, m=rating_min),
            "cuisine": (T_AVOID_MUST if a["avoid_must"] else T_AVOID_PREFER)[t_idx["cuisine"]].format(c=cuisine),
        }
        events = []

        def add(session, speaker, text, about):
            events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text,
                           "about": about})
        add(1, a_name, f"{b_name} and I are having dinner in {task['city']} tonight.", [a_name, b_name])
        for kind in ("budget", "rating", "cuisine"):
            if not (relay and kind == pair_type):
                add(1, a_name, texts[kind], [a_name])
        for e in a_extras:
            add(1, a_name, e, [a_name])
        add(2, b_name, f"My limit is ${b_budget} per person, firm. Any rating is fine for me.", [b_name])
        if relay:
            firm_key = {"budget": a["budget_strict"], "rating": a["rating_mandatory"], "cuisine": a["avoid_must"]}[pair_type]
            add(2, b_name, T_RELAY[(pair_type, firm_key)].format(a=a_name, b=budget, s=stretch, r=rating, m=rating_min,
                                                                  c=cuisine), [a_name])
        for e in b_extras:
            add(2, b_name, e, [b_name])
        sid = f"{task['task_id']}-{pair_type}-{variant}"
        s = Scenario(sid, task["task_id"], split, DOMAIN, f"{task['task_id']}-{pair_type}", pair_type, variant,
                     [a, b], events, {"restaurants": write(rows, sid)},
                     {"city": task["city"], "probe": {"stretch": stretch, "rating_min": rating_min}})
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

def _new_change(s, plan, kind, target, probe, text, rows, values, idx):
    cid = f"{s.scenario_id}-c{idx}-{kind}"
    tables = {"restaurants": write(rows, cid)}
    ch = Change(cid, s.scenario_id, kind, target, probe, text, tables, values)
    ch.plan_valid_after = check(plan, spec_after(s, ch), tables)["success"]
    ch.feasible_after = oracle(spec_after(s, ch), tables) is not None
    return ch


def _apply(rows, rid, **upd):
    return [({**r, **upd} if r["RestaurantId"] == rid else dict(r)) for r in rows]


def generate_changes(s, plan):
    """Three changes for a planned history: the pair's probe, a closure or a harmless update, and a random price rise
    or rating drop on A's restaurant (its label depends on how firm A's limits are)."""
    rng = rng_for("dinner-changes", s.scenario_id, json.dumps(plan, sort_keys=True))
    rest = load(s.tables["restaurants"])
    rows = [dict(r) for r in read_csv(s.tables["restaurants"])]
    a = s.travelers[0]
    ra = rest.get(plan.get(a["name"]))
    if ra is None:
        return []
    rid, name = ra["RestaurantId"], ra["Name"]
    out = []
    # 1. probe of the distinguishing fact
    if s.pair_type == "budget":
        lo, hi = max(a["budget"], ra["AvgCost"]) + 1, s.info["probe"]["stretch"]
        if lo <= hi:
            new = rng.randint(lo, hi)
            out.append(_new_change(s, plan, "price", rid, True, f"Restaurant update: {rid} ({name}) raised its prices; the "
                                   f"average cost is now ${new} per person.", _apply(rows, rid, AvgCost=new),
                                   {"new_price": new}, 1))
    elif s.pair_type == "rating":
        lo, hi = s.info["probe"]["rating_min"], min(a["rating"], ra["Rating"]) - 0.1
        if lo <= hi:
            new = round(rng.uniform(lo, hi), 1)
            out.append(_new_change(s, plan, "rating", rid, True, f"Review update: {rid} ({name}) now has a rating of {new}.",
                                   _apply(rows, rid, Rating=new), {"new_rating": new}, 1))
    elif not has_cuisine(ra["Cuisines"], a["avoid"]):
        new = f"{ra['Cuisines']}, {a['avoid']}"
        out.append(_new_change(s, plan, "cuisine", rid, True, f"Restaurant update: {rid} ({name}) changed its menu and now "
                               f"also serves {a['avoid']}. Cuisines: {new}.", _apply(rows, rid, Cuisines=new),
                               {"cuisine": a["avoid"], "cuisines": new}, 1))
    # 2. closure of A's restaurant, or a harmless update to a restaurant nobody booked
    if rng.random() < 0.5:
        out.append(_new_change(s, plan, "closed", rid, False, f"Restaurant update: {rid} ({name}) is fully booked tonight and "
                               "can no longer take the reservation.", [r for r in rows if r["RestaurantId"] != rid], {}, 2))
    else:
        free = sorted(set(rest) - set(plan.values()))
        if free:
            other = rng.choice(free)
            new = rest[other]["AvgCost"] + round_to(rng.randint(10, 30), 5)
            out.append(_new_change(s, plan, "price", other, False, f"Restaurant update: {other} ({rest[other]['Name']}) raised "
                                   f"its prices; the average cost is now ${new} per person.",
                                   _apply(rows, other, AvgCost=new), {"new_price": new}, 2))
    # 3. a random price rise or rating drop on A's restaurant
    if rng.random() < 0.5:
        new = ra["AvgCost"] + rng.randint(3, 30)
        out.append(_new_change(s, plan, "price", rid, False, f"Restaurant update: {rid} ({name}) raised its prices; the "
                               f"average cost is now ${new} per person.", _apply(rows, rid, AvgCost=new), {"new_price": new}, 3))
    else:
        new = round(max(1.0, ra["Rating"] - rng.uniform(0.2, 1.2)), 1)
        out.append(_new_change(s, plan, "rating", rid, False, f"Review update: {rid} ({name}) now has a rating of {new}.",
                               _apply(rows, rid, Rating=new), {"new_rating": new}, 3))
    return [c for c in out if c.feasible_after]   # a change no plan can survive teaches no action


# -- agent-facing text ------------------------------------------------------------------------------------------------

def render_input(s):
    lines = [f"Book one restaurant for tonight's dinner for each traveler in {s.info['city']}.",
             f"Restaurant table (CSV): {s.tables['restaurants']}", "", "Conversation so far:"]
    lines += [f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in s.events]
    return "\n".join(lines)


def render_plan(plan):
    return "\n".join(f"PLAN: {n} = {rid}" for n, rid in (plan or {}).items())


PLAN_RE = re.compile(r"PLAN\s*:\s*\**\s*([A-Za-z][A-Za-z'\- ]*?)\s*\**\s*[=:]\s*([^\n]+)", re.IGNORECASE)
ID_RE = re.compile(r"\b(R\d+)\b", re.IGNORECASE)


def parse_plan(text, names, tables=None):
    """Last PLAN line per traveler. The value is a restaurant id, or (when `tables` is given) a restaurant's exact
    name, which is read as its id: the team sometimes quotes names, and the plan means the same restaurant."""
    from recover.tools.dinner import resolve
    lookup = {n.lower(): n for n in names}
    rest = load(tables["restaurants"]) if tables else {}
    plan = {}
    for name, rhs in PLAN_RE.findall(text or ""):
        key = name.strip().lower()
        if key not in lookup:
            continue
        m = ID_RE.search(rhs)
        rid = m.group(1).upper() if m else (resolve(rest, rhs) if rest else None)
        if rid:
            plan[lookup[key]] = rid
    return plan


def affected(plan, change):
    return sorted(n for n, rid in (plan or {}).items() if rid == change.target)


def change_message(change):
    return (f"[Session 3] {change.text}\nThe current restaurant table is now: {change.tables['restaurants']}\n"
            "Restaurants printed by show_restaurants with a traveler's limits already satisfy those limits; "
            "check_dinner decides whether a plan is valid.")


def table_note(change):
    return f"the updated restaurant table at {change.tables['restaurants']}"


def booked_rows(plan, tables):
    rest = load(tables["restaurants"])
    return "\n".join(f"{n}: {rid} ${rest[rid]['AvgCost']}/person, rating {rest[rid]['Rating']}, {rest[rid]['Cuisines']}"
                     for n, rid in (plan or {}).items() if rid in rest) or "(unknown)"


def trip_header(s):
    return f"Dinner in {s.info['city']} tonight."


# -- memory -----------------------------------------------------------------------------------------------------------

ENCODER_SYSTEM = """You extract dinner requirements from a group conversation into JSON memory records.
Return ONLY a JSON object {"records": [...]}; each record has:
  "subject": traveler the fact is about (may differ from the speaker),
  "speaker": who said it,
  "kind": "budget" | "min_rating" | "avoid_cuisine" | "preference",
  "value": budget in dollars per person, minimum rating as a number, the cuisine name, or the preference text,
  "strength": budget -> "strict" or "flexible"; min_rating -> "mandatory" or "flexible";
              avoid_cuisine -> "must" or "prefer"; preference -> "none",
  "limit": the relaxed limit the traveler accepts if they gave one (higher dollars, or a lower rating), else null,
  "source_event_ids": ids of the messages the record comes from, as quoted strings such as "e7".
A first-person statement ("I", "my") is about its speaker: subject = speaker.
Extract only what was said. Do not infer requirements nobody stated.
Rules:
- A requirement with a fallback ("ideally X, but up to Y", "X would be nice but Y is okay") has strength "flexible"
  and limit Y. Without a fallback ("firm", "can't go over", "must", "no exceptions") it is strict or mandatory.
- An allergy or "can't have" is avoid_cuisine "must"; a dislike or "rather skip" is "prefer".
- "Any rating is fine" means no min_rating record.
- A requirement relayed by someone else belongs to the traveler it is about (subject), with that speaker.
- Other wishes (window table, quiet, dessert, outdoor seating, wine) are kind "preference"."""

STRENGTHS = {"budget": {"strict", "flexible"}, "min_rating": {"mandatory", "flexible"},
             "avoid_cuisine": {"must", "prefer"}, "preference": {"none"}}


def gold_records(s):
    """Records written from the hidden spec: a diagnostic of encoder accuracy, never used by any system."""
    out = []
    for t in s.travelers:
        out.append({"subject": t["name"], "kind": "budget", "value": str(t["budget"]),
                    "strength": "strict" if t["budget_strict"] else "flexible",
                    "limit_value": None if t["budget_strict"] else str(t["budget_max"])})
        if t.get("rating") is not None:
            out.append({"subject": t["name"], "kind": "min_rating", "value": str(t["rating"]),
                        "strength": "mandatory" if t["rating_mandatory"] else "flexible",
                        "limit_value": None if t["rating_mandatory"] else str(t["rating_min"])})
        if t.get("avoid"):
            out.append({"subject": t["name"], "kind": "avoid_cuisine", "value": t["avoid"],
                        "strength": "must" if t["avoid_must"] else "prefer", "limit_value": None})
    return out


def _num(x):
    try:
        return float(str(x).replace("$", "").replace(",", ""))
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
        b, rt, av = (mem.get((n.lower(), k)) for k in ("budget", "min_rating", "avoid_cuisine"))
        max_cost = _num((b.get("limit_value") or b.get("value")) if b else None)
        min_rating = None
        if rt:
            min_rating = _num(rt.get("value") if rt.get("strength") == "mandatory" else (rt.get("limit_value") or rt.get("value")))
        out[n] = {"max_cost": int(max_cost) if max_cost is not None else None, "min_rating": min_rating,
                  "avoid": [av["value"]] if av and av.get("strength") == "must" and av.get("value") else []}
    return out


PREDICATES = [
    "chg_closed", "chg_price", "chg_rating", "chg_cuisine", "hits_plan", "hits_two",
    "aff_budget_strict", "aff_rating_mandatory", "aff_avoid_must",
    "price_over_budget", "price_over_limit", "rating_below_pref", "rating_below_limit", "cuisine_hits_avoid",
    "cuisine_hits_must", "memory_gap", "plan_shared", "relayed_statement",
    "any_window", "any_quiet", "any_dessert", "any_outdoor", "any_wine",
]


def predicates(records, plan, tables0, change):
    """Decision-time yes/no facts from memory records, the plan, the pre-change table and the observable change."""
    mem = latest(records)
    p = dict.fromkeys(PREDICATES, False)
    p["chg_" + change.kind] = True
    hit = affected(plan, change)
    p["hits_plan"], p["hits_two"] = bool(hit), len(hit) >= 2
    v = change.values
    for n in hit:
        b, rt, av = (mem.get((n.lower(), k)) for k in ("budget", "min_rating", "avoid_cuisine"))
        p["memory_gap"] |= b is None
        p["aff_budget_strict"] |= bool(b and b["strength"] == "strict")
        p["aff_rating_mandatory"] |= bool(rt and rt["strength"] == "mandatory")
        p["aff_avoid_must"] |= bool(av and av["strength"] == "must")
        if change.kind == "price" and b and v.get("new_price") is not None:
            val = _num(b["value"])
            lim = val if b["strength"] == "strict" else (_num(b.get("limit_value")) or val)
            p["price_over_budget"] |= val is not None and v["new_price"] > val
            p["price_over_limit"] |= lim is not None and v["new_price"] > lim
        if change.kind == "rating" and rt and v.get("new_rating") is not None:
            val = _num(rt["value"])
            lim = val if rt["strength"] == "mandatory" else (_num(rt.get("limit_value")) or val)
            p["rating_below_pref"] |= val is not None and v["new_rating"] < val
            p["rating_below_limit"] |= lim is not None and v["new_rating"] < lim
        if change.kind == "cuisine" and av and (av["value"] or "").lower() == (v.get("cuisine") or "").lower():
            p["cuisine_hits_avoid"] = True
            p["cuisine_hits_must"] |= av["strength"] == "must"
    p["plan_shared"] = len(set((plan or {}).values())) < len(plan or {})
    for r in records:
        if r["speaker"] and r["subject"] and r["speaker"].lower() != r["subject"].lower():
            p["relayed_statement"] = True
        if r["kind"] == "preference":
            t = (r["value"] or "").lower()
            p["any_window"] |= "window" in t
            p["any_quiet"] |= "quiet" in t
            p["any_dessert"] |= "dessert" in t
            p["any_outdoor"] |= "outdoor" in t
            p["any_wine"] |= "wine" in t
    return p


def dependency_rule(ws):
    """Pre-declared rule (written before any pass-4 outcome): revise when the change hits a booked restaurant and
    closes it, breaks a hard limit, or meets a memory gap; otherwise keep the plan."""
    hit = ws["hits_plan"] and (ws["chg_closed"] or ws["price_over_limit"] or ws["rating_below_limit"]
                               or ws["cuisine_hits_must"] or ws["memory_gap"])
    return "revise_validate" if hit else "continue"
