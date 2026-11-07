"""Live app pieces that need no API calls."""
import pytest

from recover import app, config
from recover.data import travelplanner as tp
from recover.tasks import checker


def _records():
    base = {"source_event_ids": ["e1"]}
    return [{**base, "subject": "Maya", "kind": "budget", "value": "400", "limit_value": None, "strength": "strict"},
            {**base, "subject": "Maya", "kind": "arrival_deadline", "value": "16:00", "limit_value": None, "strength": "mandatory"},
            {**base, "subject": "Leo", "kind": "budget", "value": "300", "limit_value": "600", "strength": "flexible"},
            {**base, "subject": "Leo", "kind": "companion", "value": "Maya", "limit_value": None, "strength": "must"}]


def test_unknown_route_is_refused():
    with pytest.raises(app.UserError, match="No flight table"):
        app.find_route("Atlantis", "Mordor", tp.load_tasks()[:5])


def test_travelers_come_from_memory():
    maya, leo = app.travelers_from_memory(_records(), ["Maya", "Leo"])
    assert (maya.hard_budget, maya.hard_deadline) == (400, "16:00")
    assert (leo.hard_budget, leo.hard_deadline, leo.companion, leo.companion_must) == (600, "23:59", "Maya", True)


@pytest.mark.parametrize("kind,data,field,expected", [("delay", {"new_arrival": "18:00"}, "ArrTime", "18:00"), ("fee", {"new_price": 999}, "Price", 999)])
def test_apply_change_writes_a_new_table_version(tmp_path, kind, data, field, expected):
    v0 = tmp_path / "v0.csv"
    checker.write_table(v0, [{"FlightNumber": "F1", "Price": 100, "DepTime": "06:00", "ArrTime": "08:00"}])
    change = app.apply_change(data, kind, "F1", "liveproj", "text", v0)
    assert checker.load_table(change.table_path)["F1"][field] == expected
    assert checker.load_table(v0)["F1"]["Price"] == 100                    # the earlier version is kept


def test_cancel_removes_the_flight(tmp_path):
    v0 = tmp_path / "v0.csv"
    checker.write_table(v0, [{"FlightNumber": "F1", "Price": 100, "DepTime": "06:00", "ArrTime": "08:00"},
                             {"FlightNumber": "F2", "Price": 90, "DepTime": "07:00", "ArrTime": "09:00"}])
    change = app.apply_change({}, "cancel", "F1", "liveproj2", "text", v0)
    assert list(checker.load_table(change.table_path)) == ["F2"]


def test_a_time_stored_as_a_budget_limit_cannot_remove_the_budget():
    bad = [{"subject": "Tom", "speaker": "Tom", "kind": "budget", "value": "700", "limit_value": "23:59", "strength": "flexible", "source_event_ids": ["e2"]}]
    fixed = app.repair_records(bad)
    budget = next(r for r in fixed if r["kind"] == "budget")
    deadline = next(r for r in fixed if r["kind"] == "arrival_deadline")
    assert (budget["value"], budget["limit_value"], budget["strength"]) == ("700", None, "strict")
    assert deadline["limit_value"] == "23:59"
    tom = app.travelers_from_memory(fixed, ["Tom"])[0]
    assert (tom.hard_budget, tom.hard_deadline) == (700, "23:59")


def test_a_midnight_arrival_limit_means_no_limit():
    bad = [{"subject": "Diego", "speaker": "Diego", "kind": "arrival_deadline", "value": "00:00", "limit_value": None,
            "strength": "flexible", "source_event_ids": ["e3"]}]
    diego = app.travelers_from_memory(app.repair_records(bad), ["Diego"])[0]
    assert diego.hard_deadline == "23:59"
