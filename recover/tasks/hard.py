"""Hard-case scenarios: the best first action cannot be read off one stored fact. See experiments/PLAN_hard_cases.md.

HEDGES base rates are PLACEHOLDERS: they must be replaced with independently collected human labels, otherwise a learner that
recovers them only proves we wrote them.
"""
import copy
import random

from recover import config
from recover.tasks import checker, generator as g
from recover.tasks.spec import Change, Scenario, Traveler, to_hhmm, to_min

# (wording, placeholder probability that the speaker means it as a hard limit)
HEDGES = [("I really should land by {p}.", 0.75), ("I need to be there around {p}.", 0.6), ("Landing by {p} would be ideal.", 0.2),
          ("Let's say {p}, my boss will be watching.", 0.7), ("I'd rather not get in after {p}.", 0.35), ("{p} is what I told them.", 0.5),
          ("Try to get me in for {p}.", 0.4), ("I promised I'd be there by {p}.", 0.85)]
FAMILIES = ("hedged", "superseded", "cascade", "no_alternative")
SUPERSEDE = {  # variant -> (first statement firm?, who speaks second, truth is firm?)
    "owner_relaxes": (True, "owner", False), "other_relaxes": (True, "other", True),
    "owner_tightens": (False, "owner", True), "other_tightens": (False, "other", False)}


def group_plan(travelers, table):
    """Cheapest valid plan for any number of travelers, keeping must-fly groups together; None if infeasible."""
    by_name = {t.name: t for t in travelers}
    root = {t.name: t.name for t in travelers}

    def find(n):
        while root[n] != n:
            n = root[n]
        return n

    for t in travelers:
        if t.companion and t.companion_must:
            root[find(t.name)] = find(t.companion)
    groups = {}
    for t in travelers:
        groups.setdefault(find(t.name), []).append(by_name[t.name])
    plan = {}
    for members in groups.values():
        options = [f for f in table.values() if all(checker.valid_for(m, f) for m in members)]
        if not options:
            return None
        best = min(options, key=lambda f: (f["Price"], f["ArrTime"]))
        plan.update({m.name: best["FlightNumber"] for m in members})
    return plan


def _event(events, session, speaker, text, about):
    events.append({"event_id": f"e{len(events) + 1}", "session": session, "speaker": speaker, "text": text, "about": about, "facts": []})


def _base(task, split, family, variant, names, travelers, events):
    sid = f"{task.task_id}-{family}-{variant}"
    path = config.TABLE_DIR / sid / "v0.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    checker.write_table(path, task.flights)
    return Scenario(sid, task.task_id, split, task.route, task.origin, task.dest, task.date, f"{task.task_id}-{family}", family, variant,
                    travelers, events, str(path), {"names": names})


def build_case(task, split, family, rng):
    p = g._pick_deadline(task.flights, rng)
    if p is None:
        return None
    m = min(p + 180, 23 * 60 + 30)
    a_name, b_name, c_name = rng.sample(g.NAMES, 3)
    top = max(f["Price"] for f in task.flights)
    budget = g._round(min(f["Price"] for f in task.flights if to_min(f["ArrTime"]) <= p) + rng.randint(60, 160))
    rich = g._round(top + 200)
    intro = f"{b_name} and I are flying from {task.origin} to {task.dest} on {task.date}."
    p_txt, m_txt = to_hhmm(p), to_hhmm(m)

    def traveler_a(firm):
        return Traveler(a_name, budget, True, budget, p_txt, firm, p_txt if firm else m_txt)

    b = Traveler(b_name, rich, True, rich, "23:00", False, "23:59")
    events = []
    _event(events, 1, a_name, intro, [a_name, b_name])
    _event(events, 1, a_name, f"My flight budget is ${budget}, firm.", [a_name])
    _event(events, 2, b_name, f"My budget is ${rich}, firm. Any time that day is fine.", [b_name])
    names = {"a": a_name, "b": b_name}
    if family == "hedged":
        wording, rate = rng.choice(HEDGES)
        firm = rng.random() < rate
        _event(events, 1, a_name, wording.format(p=p_txt), [a_name])
        s = _base(task, split, family, "firm" if firm else "flexible", names, [traveler_a(firm), b], events)
        s.probe_params = {**s.probe_params, "wording": wording, "max": m_txt}
        return s
    if family == "superseded":
        variant = rng.choice(sorted(SUPERSEDE))
        first_firm, who, truth = SUPERSEDE[variant]
        first = f"I must land by {p_txt}, no exceptions." if first_firm else f"I'd like to land by {p_txt}, but anything before {m_txt} works."
        _event(events, 1, a_name, first, [a_name])
        relax = "relaxes" in variant
        if who == "owner":
            second = f"Update: anything before {m_txt} works for me now." if relax else f"Update: I now must land by {p_txt}, no exceptions."
            _event(events, 2, a_name, second, [a_name])
        else:
            second = f"I think {a_name} is okay landing as late as {m_txt}." if relax else f"I'm pretty sure {a_name} needs to land by {p_txt}."
            _event(events, 2, b_name, second, [a_name])
        s = _base(task, split, family, variant, names, [traveler_a(truth), b], events)
        s.probe_params = {**s.probe_params, "max": m_txt}
        return s
    if family == "cascade":
        spare = sorted(f["Price"] for f in task.flights)
        c_budget = g._round(spare[len(spare) // 2] + rng.randint(20, 80))
        c = Traveler(c_name, c_budget, True, c_budget, "23:00", False, "23:59", companion=a_name, companion_must=True)
        _event(events, 1, a_name, f"I must land by {p_txt}.", [a_name])
        _event(events, 2, c_name, f"I'm {c_name}. My budget is ${c_budget}, firm. {a_name} and I have to be on the same flight.", [c_name, a_name])
        names["c"] = c_name
        s = _base(task, split, family, "chain", names, [traveler_a(True), b, c], events)
        s.probe_params = {**s.probe_params, "max": m_txt}
        return s
    _event(events, 1, a_name, f"I must land by {p_txt}.", [a_name])
    s = _base(task, split, family, "boxed_in", names, [traveler_a(True), b], events)
    s.probe_params = {**s.probe_params, "max": m_txt}
    return s


def spec_after(scenario, change):
    return copy.deepcopy(scenario.travelers)


def build_change(s, plan, rng):
    """One change for a planned case, targeting A's flight. Labels are hidden: plan_valid_after, feasible_after."""
    a = s.travelers[0]
    table = checker.load_table(s.table_path)
    fn = plan[a.name]
    ch = Change(f"{s.scenario_id}-c1-{s.pair_type}", s.scenario_id, "delay", True, flight_number=fn)
    if s.pair_type in ("hedged", "superseded"):
        lo, hi = max(to_min(a.deadline_pref), to_min(table[fn]["ArrTime"])) + 15, to_min(s.probe_params["max"]) - 15
        if lo > hi:
            return None
        ch.new_arrival = to_hhmm(g._round(rng.randint(lo, hi), 5))
        ch.text = f"Airline update: flight {fn} is delayed and will now arrive at {ch.new_arrival}."
        table[fn]["ArrTime"] = ch.new_arrival
    elif s.pair_type == "cascade":
        group_limit = min(t.hard_budget for t in s.travelers if t.name != s.travelers[1].name)
        solo_limit = max(t.hard_budget for t in s.travelers)
        over = rng.random() < 0.5                  # half the fees stay within the tightest member's budget
        price = group_limit + rng.randint(10, 40) if over else max(table[fn]["Price"] + 5, group_limit - 5)
        if price > solo_limit or price <= table[fn]["Price"]:
            return None
        ch.change_type, ch.new_price = "fee", price
        ch.text = f"Airline update: flight {fn} now carries a mandatory fee, so its total price is ${price}."
        table[fn]["Price"] = price
    else:
        ch.change_type = "cancel"
        ch.text = f"Airline update: flight {fn} has been cancelled."
        for f, row in list(table.items()):                      # the airline drops every flight A could take
            if checker.valid_for(a, row):
                table.pop(f)
    path = config.TABLE_DIR / s.scenario_id / f"{ch.change_id}.csv"
    checker.write_table(path, table.values())
    ch.table_path = str(path)
    ch.plan_valid_after = checker.check_plan(plan, s.travelers, table)["success"]
    ch.feasible_after = group_plan(s.travelers, table) is not None
    return ch


def build_cases(tasks, split, n_per_family, seed=config.SEED + 5):
    rng = random.Random(seed)
    out = []
    queue = iter(tasks)
    for family in FAMILIES:
        made = 0
        while made < n_per_family:
            task = next(queue)
            s = build_case(task, split, family, rng)
            plan = group_plan(s.travelers, checker.load_table(s.table_path)) if s else None
            ch = build_change(s, plan, rng) if plan else None
            if ch is not None:
                out.append((s, plan, ch))
                made += 1
    return out
