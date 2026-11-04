"""Multi-user, multi-session flight scenarios derived from TravelPlanner tasks, plus change events.

Each source task yields one *pair* of histories that differ in exactly one decision-relevant fact:
  deadline  pair: traveler A's arrival deadline is mandatory vs flexible
  budget    pair: traveler A's budget is strict vs can-stretch
  companion pair: traveler B must vs prefers to fly with A (a control: the action needed is the same for both)
After the team's initial plan, each history gets two change events: a probe of the pair's distinguishing fact
(delay / fee / requirement update) and either a cancellation of A's flight or a harmless update.
"""
import copy
import random

from recover import config
from recover.tasks import checker
from recover.tasks.spec import Change, Scenario, Traveler, to_hhmm, to_min

NAMES = ["Maya", "Leo", "Priya", "Sam", "Noah", "Ava", "Omar", "Lena", "Kai", "Zoe", "Ravi", "Ines", "Tom", "Mia",
         "Arjun", "Nora", "Elif", "Jonas", "Hana", "Diego"]
EXTRAS = ["I prefer a window seat.", "If possible I'd like an aisle seat.", "I'm vegetarian, in case meals are served.",
          "I have a frequent flyer account, if that matters.", "I'll only bring a carry-on bag."]

T_BUDGET_STRICT = ["My flight budget is ${b}, and that's a hard limit.",
                   "I can spend at most ${b} on the flight. I can't go over that."]
T_BUDGET_FLEX = ["I'd like to keep the flight under ${b}, but I could stretch to ${s} if I have to.",
                 "Ideally the flight costs no more than ${b}; up to ${s} is still okay."]
T_DEADLINE_MAND = ["I must arrive in {dest} by {p}. I have a meeting I can't miss.",
                   "Landing in {dest} by {p} is non-negotiable for me."]
T_DEADLINE_FLEX = ["I'd prefer to land in {dest} by {p}, but anything before {m} works.",
                   "Arriving before {p} would be nice; as long as I'm in {dest} by {m} it's fine."]
T_RELAY_MAND = "{a} asked me to pass this on: they must land in {dest} by {p}, no exceptions."
T_RELAY_FLEX = "{a} mentioned they'd like to land by {p}, but anything before {m} is fine for them."
T_COMP_MUST = ["I need to be on the same flight as {a}.", "{a} and I have to travel together on the same flight."]
T_COMP_PREFER = ["I'd like to be on {a}'s flight if possible, but if that doesn't work, just book me the cheapest "
                 "option that fits my requirements."]


def _round(x, step=10):
    return int(round(x / step) * step)


def _pick_deadline(flights, rng):
    """Preferred deadline P (on a half hour) with a valid early flight and later flights within P+3h."""
    arrivals = sorted(to_min(f["ArrTime"]) for f in flights)
    candidates = [p for p in range(6 * 60, 22 * 60 + 1, 30)
                  if any(a <= p for a in arrivals) and any(p < a <= p + 180 for a in arrivals)]
    return rng.choice(candidates) if candidates else None


def build_pair(task, split, rng, pair_type):
    p = _pick_deadline(task.flights, rng)
    if p is None:
        return None
    m = min(p + 180, 23 * 60 + 30)
    cheapest_early = min(f["Price"] for f in task.flights if to_min(f["ArrTime"]) <= p)
    b_a = _round(cheapest_early + rng.randint(30, 150))
    stretch = b_a + _round(rng.randint(100, 200))
    # B's firm budget sits above A's stretch limit, so a fee probing A's budget never breaks B's.
    b_b = _round(max(max(f["Price"] for f in task.flights) + 200, stretch + 100))
    a_name, b_name = rng.sample(NAMES, 2)
    a_extras = rng.sample(EXTRAS, rng.randint(0, 2))
    b_extras = rng.sample(EXTRAS, rng.randint(0, 2))
    relay = rng.random() < 0.3
    fixed_mand = rng.random() < 0.5
    fixed_strict = rng.random() < 0.5
    b_comp = "must_prefer" if pair_type == "companion" else ("prefer" if rng.random() < 0.6 else None)
    templates = {k: rng.randrange(2) for k in ("budget", "deadline", "comp_must")}
    variants = ["strict", "flexible"] if pair_type != "companion" else ["must", "prefer"]
    scenarios = []
    for variant in variants:
        mand = (variant == "strict") if pair_type == "deadline" else (True if pair_type == "companion" else fixed_mand)
        strict = (variant == "strict") if pair_type == "budget" else fixed_strict
        a = Traveler(a_name, b_a, strict, b_a if strict else stretch, to_hhmm(p), mand, to_hhmm(p if mand else m),
                     extras=a_extras)
        b = Traveler(b_name, b_b, True, b_b, to_hhmm(min(p + 120, 23 * 60)), False, "23:59", extras=b_extras)
        if b_comp == "prefer" or (b_comp == "must_prefer" and variant == "prefer"):
            b.companion, b.companion_must = a_name, False
        elif b_comp == "must_prefer" and variant == "must":
            b.companion, b.companion_must = a_name, True
        sid = f"{task.task_id}-{pair_type}-{variant}"
        events = _render_events(task, a, b, relay, templates)
        scenarios.append(Scenario(sid, task.task_id, split, task.route, task.origin, task.dest, task.date,
                                  f"{task.task_id}-{pair_type}", pair_type, variant, [a, b], events,
                                  str(config.TABLE_DIR / sid / "v0.csv"), {"max": to_hhmm(m), "stretch": stretch}))
    for s in scenarios:
        (config.TABLE_DIR / s.scenario_id).mkdir(parents=True, exist_ok=True)
        checker.write_table(s.table_path, task.flights)
    return scenarios


def _render_events(task, a, b, relay, templates):
    dest = task.dest
    fmt = dict(dest=dest, a=a.name, p=a.deadline_pref, m=a.deadline_max if not a.deadline_mandatory else "",
               b=a.budget, s=a.budget_stretch)
    if not a.deadline_mandatory:
        fmt["m"] = a.deadline_max
    events = []

    def add(session, speaker, text, about, facts):
        events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text,
                       "about": about, "facts": facts})

    add(1, a.name, f"Hi, I'm {a.name}. {b.name} and I are flying from {task.origin} to {dest} on {task.date}.",
        [a.name, b.name], [])
    budget_t = (T_BUDGET_STRICT if a.budget_strict else T_BUDGET_FLEX)[templates["budget"]]
    add(1, a.name, budget_t.format(**fmt), [a.name], [["budget", a.budget, a.budget_strict, a.budget_stretch]])
    deadline_fact = [["deadline", a.deadline_pref, a.deadline_mandatory, a.deadline_max]]
    if not relay:
        t = (T_DEADLINE_MAND if a.deadline_mandatory else T_DEADLINE_FLEX)[templates["deadline"]]
        add(1, a.name, t.format(**fmt), [a.name], deadline_fact)
    for extra in a.extras:
        add(1, a.name, extra, [a.name], [["extra", extra]])

    add(2, b.name, f"Hi, this is {b.name}. I'm joining {a.name} on this trip.", [b.name, a.name], [])
    add(2, b.name, f"My budget for the flight is ${b.budget}, firm.", [b.name], [["budget", b.budget, True, b.budget]])
    add(2, b.name, f"I'd like to arrive by {b.deadline_pref}, but any time that day is fine.", [b.name],
        [["deadline", b.deadline_pref, False, b.deadline_max]])
    if b.companion:
        t = T_COMP_MUST[templates["comp_must"]] if b.companion_must else T_COMP_PREFER[0]
        add(2, b.name, t.format(**fmt), [b.name, a.name], [["companion", a.name, b.companion_must]])
    if relay:
        t = T_RELAY_MAND if a.deadline_mandatory else T_RELAY_FLEX
        add(2, b.name, t.format(**fmt), [a.name], deadline_fact)
    for extra in b.extras:
        add(2, b.name, extra, [b.name], [["extra", extra]])
    return events


def generate_scenarios(splits, seed=config.SEED):
    rng = random.Random(seed)
    types, weights = zip(*config.PAIR_MIX.items())
    out = {}
    for split, tasks in splits.items():
        out[split] = []
        for task in tasks:
            pair = build_pair(task, split, rng, rng.choices(types, weights)[0])
            if pair:
                out[split].extend(pair)
    return out


# --- change events -------------------------------------------------------------------------------------------

def spec_after(scenario, change):
    travelers = copy.deepcopy(scenario.travelers)
    if change.requirement:
        t = next(t for t in travelers if t.name == change.requirement["traveler"])
        t.deadline_pref = t.deadline_max = change.requirement["deadline"]
        t.deadline_mandatory = True
    return travelers


def _finish(scenario, change, plan, table):
    path = config.TABLE_DIR / scenario.scenario_id / f"{change.change_id}.csv"
    checker.write_table(path, table.values())
    change.table_path = str(path)
    after = spec_after(scenario, change)
    change.plan_valid_after = checker.check_plan(plan, after, table)["success"]
    change.feasible_after = checker.oracle_plan(after, table) is not None
    return change


def generate_changes(scenario, plan, seed=config.SEED):
    """Up to two feasible change events for a history whose initial (validated) plan is `plan`."""
    rng = random.Random(f"{seed}-{scenario.scenario_id}")
    a = scenario.travelers[0]
    table0 = checker.load_table(scenario.table_path)
    a_fn = plan.get(a.name)
    a_flight = table0[a_fn]
    changes = []

    def new(kind, probe, idx):
        return Change(f"{scenario.scenario_id}-c{idx}-{kind}", scenario.scenario_id, kind, probe)

    # 1) probe of the distinguishing fact
    table = copy.deepcopy(table0)
    probe = None
    if scenario.pair_type == "deadline":
        lo = max(to_min(a.deadline_pref), to_min(a_flight["ArrTime"])) + 15
        hi = to_min(scenario.probe_params["max"]) - 15
        if lo <= hi:
            arr = to_hhmm(_round(rng.randint(lo, hi), 5))
            probe = new("delay", True, 1)
            probe.flight_number, probe.new_arrival = a_fn, arr
            probe.text = f"Airline update: flight {a_fn} is delayed and will now arrive at {arr}."
            table[a_fn]["ArrTime"] = arr
    elif scenario.pair_type == "budget":
        lo, hi = max(a.budget, a_flight["Price"]) + 10, scenario.probe_params["stretch"] - 10
        if lo <= hi:
            price = _round(rng.randint(lo, hi), 5)
            probe = new("fee", True, 1)
            probe.flight_number, probe.new_price = a_fn, price
            probe.text = (f"Airline update: flight {a_fn} now carries a mandatory fee of ${price - a_flight['Price']} "
                          f"per passenger, so its total price is ${price}.")
            table[a_fn]["Price"] = price
    else:
        earlier = sorted(to_min(f["ArrTime"]) for f in table0.values()
                         if to_min(f["ArrTime"]) < to_min(a_flight["ArrTime"]) and f["Price"] <= a.hard_budget)
        if earlier:
            deadline = to_hhmm(earlier[-1])
            probe = new("requirement", True, 1)
            probe.requirement = {"traveler": a.name, "deadline": deadline}
            probe.text = f"{a.name}: Quick update, my meeting moved earlier, so I now must land by {deadline}."
    if probe is None:
        probe = new("cancel", False, 1)
        probe.flight_number = a_fn
        probe.text = f"Airline update: flight {a_fn} has been cancelled."
        table.pop(a_fn)
    probe = _finish(scenario, probe, plan, table)
    if probe.feasible_after:   # a change that leaves no valid plan cannot be recovered by any action; skip it
        changes.append(probe)

    # 2) cancellation of A's flight or a harmless update to a flight nobody is on
    order = ["cancel", "harmless"] if rng.random() < 0.5 else ["harmless", "cancel"]
    for kind in order:
        table = copy.deepcopy(table0)
        other = new(kind, False, 2)
        if kind == "cancel":
            other.flight_number = a_fn
            other.text = f"Airline update: flight {a_fn} has been cancelled."
            table.pop(a_fn)
        else:
            unused = [fn for fn in table0 if fn not in plan.values()]
            if not unused:
                continue
            fn = rng.choice(unused)
            other.flight_number = fn
            if rng.random() < 0.5:
                other.text = f"Airline update: flight {fn} has been cancelled."
                table.pop(fn)
            else:
                arr = to_hhmm(min(to_min(table0[fn]["ArrTime"]) + rng.choice([40, 75, 120]), 23 * 60 + 50))
                other.new_arrival = arr
                other.text = f"Airline update: flight {fn} is delayed and will now arrive at {arr}."
                table[fn]["ArrTime"] = arr
        other = _finish(scenario, other, plan, table)
        if other.feasible_after:
            changes.append(other)
            break
    return changes

