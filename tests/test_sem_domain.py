"""SEM domain: generator, independent checker vs gold program, oracle, events, program-side solver.

Uses small synthetic tasks (no database download needed)."""
import random

import pytest

from recover.sem import catalog, domain, dsl, events, solver
from recover.sem.calibrate import V
from recover.sem.checker import check, oracle

CUISINES = ["Thai", "Pizza", "Indian", "Seafood", "Mexican", "Cafe", "Bakery", "Chinese"]


def fake_task(i, side="train"):
    rng = random.Random(i)
    flights = [{"id": f"F{i}{k:02d}", "price": rng.randint(60, 400), "dep": d, "arr": d + rng.randint(60, 240)}
               for k, d in enumerate(rng.sample(range(300, 1100, 20), 8))]
    hotels = [{"id": f"H{k + 1:02d}", "name": f"h{k}", "price": rng.randint(60, 600),
               "room_type": rng.choice(catalog.ROOM_TYPES[:2]),
               "rules": sorted(rng.sample(catalog.RULE_WORDS, rng.randint(0, 2))), "min_nights": rng.choice([1, 2]),
               "max_occ": rng.choice([2, 3, 4]), "rating": float(rng.randint(1, 5))} for k in range(8)]
    rests = [{"id": f"R{k + 1:02d}", "name": f"r{k}", "cuisines": sorted(rng.sample(CUISINES, 3)),
              "cost": rng.randint(10, 80), "rating": round(rng.uniform(2.5, 4.9), 1)} for k in range(12)]
    return {"task_id": f"fake-{i}", "route": f"A{i}->B{i}", "side": side, "flights": flights, "hotels": hotels,
            "restaurants": rests}


@pytest.fixture(scope="module")
def convs():
    out = []
    for i in range(60):
        t = fake_task(i, "final" if i % 3 == 0 else "train")
        s = domain.generate(t, seed=0)
        if s is not None:
            out.append((t, s))
    assert len(out) >= 40
    return out


def test_booked_plan_is_valid_and_cheapest_among_checked(convs):
    for t, s in convs:
        tabs = catalog.tables_of(t)
        assert check(s["plan"], s, tabs)["valid"]
        assert oracle(s, tabs) == s["plan"]


def test_gold_program_agrees_with_independent_checker(convs):
    """Differential test: DSL interpreter on the gold program vs the per-kind checker, on table events."""
    n = 0
    for t, s in convs:
        tabs = catalog.tables_of(t)
        gold = dsl.validate(domain.gold_program(s))
        for e in events.sample_events(s, tabs, 15, seed="t", final=True, p_req=0.0):
            if not all(k in events.TABLE_KINDS for k in e["kinds"]):
                continue
            _, t2 = events.apply_event(s, tabs, e["event"])
            assert (dsl.verdict(gold, domain.world(s, t2)) == V) == bool(e["y"]), e
            n += 1
    assert n > 300


def test_heldout_kinds_and_family_only_on_final(convs):
    for _, s in convs:
        kinds = {q["kind"] for q in s["reqs"]}
        if s["side"] != "final":
            assert not kinds & (domain.HELDOUT_KINDS | domain.NEW_ATTR_KINDS)
            assert s["family"] == "A"
        else:
            assert s["family"] == "B"


def test_render_mentions_every_requirement(convs):
    for _, s in convs:
        about = {m["about"] for m in s["conversation"]}
        assert {q["id"] for q in s["reqs"]} <= about


def test_events_change_only_declared_state(convs):
    for t, s in convs[:20]:
        tabs = catalog.tables_of(t)
        for e in events.sample_events(s, tabs, 15, seed="d", final=True):
            s2, t2 = events.apply_event(s, tabs, e["event"])
            leaves = e["event"].get("events", [e["event"]])
            touched = {(events.TABLE_OF[x["part"]], x["row"]) for x in leaves if x.get("part")}
            for name in tabs:
                for rid, row in tabs[name].items():
                    if (name, rid) not in touched:
                        assert t2[name].get(rid) == row
            if not any(x["kind"] in events.REQ_KINDS for x in leaves):
                assert s2 == s


def test_event_sampler_mixes_labels(convs):
    ys = [e["y"] for t, s in convs[:30] for e in events.sample_events(s, catalog.tables_of(t), 20, seed="m")]
    share = 1 - sum(ys) / len(ys)
    assert 0.2 < share < 0.6


def test_calendar_runs_through_the_same_dsl():
    """Calendar constraints compiled to the travel DSL agree with the independent slot checker on every slot."""
    from recover.sem import calendar as cal_dom
    prompt = ("TASK: You need to schedule a meeting for Ana, Ben and Cy for half an hour between the work hours of "
              "9:00 to 17:00 on either Monday or Tuesday. \n\nHere are the existing schedules for everyone during "
              "the days: \nAna has meetings on Monday during 9:00 to 10:00, 13:00 to 14:00, Tuesday during 9:00 to "
              "9:30; \nBenhas no meetings the whole day.\nCy is busy on Monday during 10:00 to 12:00; \n\n"
              "Ben would rather not meet on Monday after 15:00. Find a time that works for everyone's schedule.")
    cons, unmatched = cal_dom.parse(prompt)
    assert cons is not None and not unmatched and cons["days"] == ["Monday", "Tuesday"]
    tabs, plan = cal_dom.tables_and_plan(cons, "Here is the proposed time: Monday, 12:00 - 12:30")
    prog = dsl.validate(cal_dom.gold_program(cons))
    world = {"plan": plan, "tables": tabs, "nights": 1, "travelers": cons["people"]}
    for sid, m in tabs["meetings"].items():
        got = dsl.verdict(prog, dict(world, plan={"meeting": sid})) == V
        assert got == cal_dom.slot_ok(cons, m["day"], m["start"], m["end"]), m


def test_solver_plan_is_accepted_by_program_and_valid_for_gold(convs):
    for t, s in convs[:25]:
        tabs = catalog.tables_of(t)
        gold = dsl.validate(domain.gold_program(s))
        plan = solver.solve(gold, tabs)
        assert plan is not None
        assert dsl.verdict(gold, domain.world(s, tabs, plan=plan)) == V
        assert check(plan, s, tabs)["valid"]
