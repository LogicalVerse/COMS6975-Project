import collections

from recover.data import travelplanner as tp
from recover.tasks import checker, generator as g
from recover.tasks.spec import Traveler


def _scenarios():
    tp.download()
    return g.generate_scenarios(tp.make_splits(tp.load_tasks(), n_per_split=12))


def test_splits_do_not_share_routes():
    s = tp.make_splits(tp.load_tasks(), n_per_split=40)
    assert not {t.route for t in s["train"]} & {t.route for t in s["heldout"]}


def test_probe_validity_depends_only_on_the_distinguishing_fact():
    seen = collections.defaultdict(set)
    for split in _scenarios().values():
        for s in split:
            plan = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
            assert plan and checker.check_plan(plan, s.travelers, checker.load_table(s.table_path))["success"]
            for c in g.generate_changes(s, plan):
                assert c.feasible_after or c.change_type != "harmless"
                if c.change_type == "harmless":
                    assert c.plan_valid_after
                if c.change_type == "cancel":
                    assert not c.plan_valid_after
                if c.probe:
                    seen[(s.pair_type, s.variant)].add(c.plan_valid_after)
    assert seen[("deadline", "flexible")] == {True} and seen[("deadline", "strict")] == {False}
    assert seen[("budget", "flexible")] == {True} and seen[("budget", "strict")] == {False}


def test_pairs_differ_in_one_statement():
    for split in _scenarios().values():
        by_pair = collections.defaultdict(list)
        for s in split:
            by_pair[s.pair_id].append(s)
        for a, b in by_pair.values():
            diff = [(x["text"], y["text"]) for x, y in zip(a.events, b.events) if x["text"] != y["text"]]
            assert len(a.events) == len(b.events) and len(diff) == 1


def test_checker_must_companion_and_missing_traveler():
    table = {"F1": {"FlightNumber": "F1", "Price": 100, "DepTime": "06:00", "ArrTime": "08:00"},
             "F2": {"FlightNumber": "F2", "Price": 90, "DepTime": "07:00", "ArrTime": "09:30"}}
    a = Traveler("Maya", 200, True, 200, "09:00", True, "09:00")
    b = Traveler("Leo", 200, True, 200, "12:00", False, "12:00", companion="Maya", companion_must=True)
    assert checker.oracle_plan([a, b], table) == {"Maya": "F1", "Leo": "F1"}
    assert not checker.check_plan({"Maya": "F1", "Leo": "F2"}, [a, b], table)["success"]
    res = checker.check_plan({"Maya": "F1"}, [a, b], table)
    assert not res["success"] and 0 < res["satisfaction"] < 1
