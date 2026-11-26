"""Offline tests for pass 5 (general requests: fixed-schema team vs Schema Agent). No API calls."""
import io
from contextlib import redirect_stdout

import pytest

from recover.multi import data, general
from recover.tools import general as tools

pytestmark = pytest.mark.skipif(not (data.DB / "accommodations").exists(), reason="TravelPlanner database not downloaded")


@pytest.fixture(scope="module")
def scenarios():
    tasks = data.splits("trip", 0, 400)["final"][100:160]
    return general.build_scenarios(tasks, 3)


def _quiet(fn, *a, **k):
    with redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def _req(t, comps):
    d = general.hard_deadline(t)
    r = {"max_total": general.hard_budget(t)}
    if "flight" in comps:
        r["latest_arrival"] = None if d == "23:59" else d
    if "hotel" in comps:
        r["needs_pet_friendly"] = bool(t.get("pet") and t["pet_must"])
    if "dinner" in comps:
        r["avoid"] = [t["avoid"]] if t.get("avoid") and t["avoid_must"] else []
    return r


def test_every_request_type_is_built_and_feasible(scenarios):
    assert {s.info["type"] for s in scenarios} == set(general.TYPES)
    for s in scenarios:
        comps = general.comps_of(s)
        plan = general.oracle(s.travelers, s.tables, comps)
        sc = general.check(plan, s.travelers, s.tables, comps)
        assert sc["success"] and not sc["overbooked"] and sc["booked"] == sorted(comps)


def test_scope_overbooking_fails_the_hidden_checker(scenarios):
    for s in scenarios:
        comps = general.comps_of(s)
        if "hotel" in comps:
            continue
        plan = general.oracle(s.travelers, s.tables, comps)
        F, H, R = general.load(s.tables)
        extra = dict(plan, hotel=sorted(H)[0])
        sc = general.check(extra, s.travelers, s.tables, comps)
        assert sc["overbooked"] and not sc["success"]


def test_agent_tools_agree_with_hidden_checker(scenarios):
    for s in scenarios:
        comps = general.comps_of(s)
        req = {t["name"]: _req(t, comps) for t in s.travelers}
        plan = general.oracle(s.travelers, s.tables, comps)
        t = s.tables
        best = _quiet(tools.show_options, list(comps), t["flights"], t["hotels"], t["restaurants"], req, nights=2, k=1)[0]
        assert ((best["hotel"] or {}).get("HotelId"), (best["dinner"] or {}).get("RestaurantId")) == (plan["hotel"], plan["dinner"])
        for ch in general.generate_changes(s, plan):
            c = ch.tables
            ok = _quiet(tools.check_booking, list(comps), c["flights"], c["hotels"], c["restaurants"], plan, req)
            assert ok == ch.plan_valid_after


def test_plan_parsing_with_none_parts():
    out = general.parse_plan("<|submit|>\nPLAN: Ana = F12\nPLAN: Ben = F7\nHOTEL: none\nDINNER: R03", ["Ana", "Ben"])
    assert out == {"flights": {"Ana": "F12", "Ben": "F7"}, "hotel": None, "dinner": "R03"}
    assert general.parse_plan("HOTEL: H02\nDINNER: none", ["Ana"]) == {"flights": {}, "hotel": "H02", "dinner": None}


def test_schema_normalization():
    s = general.normalize_schema({"components": ["Hotel", "dinner", "spa"], "fields": {"ana": ["max_total", "latest_arrival", "avoid"]},
                                  "nights": 2}, ["Ana", "Ben"])
    assert s["components"] == ["hotel", "dinner"] and s["fields"] == {"Ana": ["max_total", "avoid"], "Ben": []} and s["parsed"]
    fb = general.normalize_schema("not json", ["Ana"])
    assert fb["components"] == list(general.PARTS) and not fb["parsed"]


def test_team_builder_for_every_schema():
    for comps in [None] + [list(c) for c in general.TYPES.values()]:
        spec = general.build_team({"components": comps, "fields": {}} if comps else None)
        states = {x["state_id"] for x in spec["states"]["states"]}
        assert states == {"1", "2", "3", "4"} and len(spec["agents"]) == 3
        text = spec["agents"][0]["system_prompt"]
        assert ("COMPONENTS" in text) == (comps is None)
        if comps and "flight" not in comps:
            assert "do not book flights" in text


def test_mock_end_to_end_both_arms(scenarios, tmp_path, monkeypatch):
    monkeypatch.setenv("METAAGENT_MOCK", "1")
    from recover.multi import general_run
    from recover.multi.runtime import MultiStore
    s = next(x for x in scenarios if x.info["type"] == "HD")
    for arm in general_run.ARMS:
        store = MultiStore(f"sqlite:///{tmp_path / (arm + '.db')}")
        store.put_scenario(s)
        store.put_records(s.scenario_id, 1, [{**r, "speaker": r["subject"], "source_event_ids": []} for r in general.gold_records(s)])
        ckpt = general_run.run_project(store, arm, s)
        assert (ckpt["schema"] is not None) == (arm == "schema")
        ch = general.generate_changes(s, general.oracle(s.travelers, s.tables, general.comps_of(s)))[0]
        for action in general_run.ACTIONS:
            assert general_run.run_branch(store, arm, ckpt, s, ch, action)["status"] == "ok"


def test_fixed_team_examples_do_not_suggest_a_set_of_parts():
    spec = general.build_team(None)
    text = " ".join([a["system_prompt"] for a in spec["agents"]] + [x["instruction"] for x in spec["states"]["states"]])
    assert '["flight", "hotel", "dinner"]' not in text and "<the list on your COMPONENTS line>" in text


def test_tool_accepts_common_part_names():
    assert tools._parts(["flights", "Hotels", "restaurants"]) == ["flight", "hotel", "dinner"]
    assert tools._parts(["outbound flight", "shared hotel for 2 nights"]) == ["flight", "hotel"]
    assert tools._parts(["dinner"]) == ["dinner"] and tools._parts([]) == []


def test_plan_on_one_line_is_read_for_every_traveler():
    out = general.parse_plan("<|submit|> PLAN: Hana = F3478907; Zoe = F3476639; HOTEL: none; DINNER: none.", ["Hana", "Zoe"])
    assert out == {"flights": {"Hana": "F3478907", "Zoe": "F3476639"}, "hotel": None, "dinner": None}


def test_check_booking_accepts_none_for_unrequested_tables(scenarios):
    s = next(x for x in scenarios if x.info["type"] == "FD")
    comps = general.comps_of(s)
    plan = general.oracle(s.travelers, s.tables, comps)
    req = {t["name"]: _req(t, comps) for t in s.travelers}
    assert _quiet(tools.check_booking, list(comps), s.tables["flights"], None, s.tables["restaurants"], plan, req)
    h = next(x for x in scenarios if x.info["type"] == "H")
    hp = general.oracle(h.travelers, h.tables, ("hotel",))
    assert _quiet(tools.check_booking, ["hotel"], None, h.tables["hotels"], None, hp, {t["name"]: _req(t, ("hotel",)) for t in h.travelers})
