"""Offline tests for the pass-4 domains (dinner, trip): generators, hidden checker vs agent tools, parsing, facts,
sandbox isolation, and a mock-mode end-to-end run (no API calls)."""
import io
import os
import subprocess
import sys
from contextlib import redirect_stdout

import pytest

from recover.multi import data, dinner, trip
from recover.tools import dinner as dinner_tools
from recover.tools import trip as trip_tools

pytestmark = pytest.mark.skipif(not (data.DB / "accommodations").exists(), reason="TravelPlanner database not downloaded")


@pytest.fixture(scope="module")
def scenarios():
    out = {}
    for dom, n in ((dinner, 9), (trip, 12)):
        out[dom.DOMAIN] = dom.build_scenarios(data.splits(dom.DOMAIN, n, 0)["train"], "train")
    return out


def _quiet(fn, *a, **k):
    with redirect_stdout(io.StringIO()):
        return fn(*a, **k)


def _dinner_req(t):
    return {"max_cost": dinner.hard_budget(t), "min_rating": dinner.hard_rating(t),
            "avoid": [t["avoid"]] if t.get("avoid") and t["avoid_must"] else []}


def _trip_req(t):
    d = trip.hard_deadline(t)
    return {"latest_arrival": None if d == "23:59" else d, "max_total": trip.hard_budget(t),
            "needs_pet_friendly": bool(t.get("pet") and t["pet_must"]),
            "avoid": [t["avoid"]] if t.get("avoid") and t["avoid_must"] else []}


def test_pairs_differ_in_one_firmness_and_are_feasible(scenarios):
    for dom in (dinner, trip):
        by_pair = {}
        for s in scenarios[dom.DOMAIN]:
            by_pair.setdefault(s.pair_id, []).append(s)
            assert dom.oracle(s.travelers, s.tables) is not None
        for pair in by_pair.values():
            firm, flex = sorted(pair, key=lambda s: s.variant)
            diff = [k for k in firm.travelers[0] if firm.travelers[0][k] != flex.travelers[0][k]]
            assert diff and len(diff) <= 2, diff     # the firmness flag (and its limit) only
            assert firm.travelers[1] == flex.travelers[1]


def test_agent_tools_agree_with_hidden_checker(scenarios):
    for s in scenarios["dinner"]:
        plan = dinner.oracle(s.travelers, s.tables)
        for ch in dinner.generate_changes(s, plan):
            req = {t["name"]: _dinner_req(t) for t in s.travelers}
            assert _quiet(dinner_tools.check_dinner, ch.tables["restaurants"], plan, req) == ch.plan_valid_after
    for s in scenarios["trip"]:
        plan = trip.oracle(s.travelers, s.tables)
        req = {t["name"]: _trip_req(t) for t in s.travelers}
        t = s.tables
        best = _quiet(trip_tools.show_trip_options, t["flights"], t["hotels"], t["restaurants"], req, nights=2, k=1)[0]
        assert (best["hotel"]["HotelId"], best["dinner"]["RestaurantId"]) == (plan["hotel"], plan["dinner"])
        for ch in trip.generate_changes(s, plan):
            c = ch.tables
            assert _quiet(trip_tools.check_trip, c["flights"], c["hotels"], c["restaurants"], plan, req) == ch.plan_valid_after


def test_probes_split_firm_and_flexible(scenarios):
    for dom in (dinner, trip):
        firm_broke = flex_held = total = 0
        for s in scenarios[dom.DOMAIN]:
            for ch in dom.generate_changes(s, dom.oracle(s.travelers, s.tables)):
                if ch.probe:
                    total += 1
                    firm_broke += s.variant == "firm" and not ch.plan_valid_after
                    flex_held += s.variant == "flexible" and ch.plan_valid_after
        assert total and (firm_broke + flex_held) / total >= 0.9


def test_plan_parsing():
    assert dinner.parse_plan("PLAN: Ana = R03\n**PLAN:** Ben = r11", ["Ana", "Ben"]) == {"Ana": "R03", "Ben": "R11"}
    out = trip.parse_plan("<|submit|>\nPLAN: Ana = F123\nPLAN: Ben = F9\nHOTEL: H02\nDINNER: R07", ["Ana", "Ben"])
    assert out == {"flights": {"Ana": "F123", "Ben": "F9"}, "hotel": "H02", "dinner": "R07"}
    assert trip.parse_plan("no plan here", ["Ana"]) == {}


def test_gold_memory_facts_and_rule(scenarios):
    for dom in (dinner, trip):
        for s in scenarios[dom.DOMAIN][:8]:
            mem = [{**r, "speaker": r["subject"], "session": 1, "source_event_ids": []} for r in dom.gold_records(s)]
            plan = dom.oracle(s.travelers, s.tables)
            for ch in dom.generate_changes(s, plan):
                ws = dom.predicates(mem, plan, s.tables, ch)
                assert set(ws) == set(dom.PREDICATES) and all(isinstance(v, bool) for v in ws.values())
                assert (dom.dependency_rule(ws) != "continue") == (not ch.plan_valid_after)


def test_memory_requirements_from_gold(scenarios):
    for s in scenarios["trip"][:6]:
        mem = [{**r, "speaker": r["subject"], "session": 1, "source_event_ids": []} for r in trip.gold_records(s)]
        assert trip.memory_requirements(s.names, mem) == {t["name"]: _trip_req(t) for t in s.travelers}
    for s in scenarios["dinner"][:6]:
        mem = [{**r, "speaker": r["subject"], "session": 1, "source_event_ids": []} for r in dinner.gold_records(s)]
        got = dinner.memory_requirements(s.names, mem)
        for t in s.travelers:
            want = _dinner_req(t)
            assert got[t["name"]]["max_cost"] == want["max_cost"] and got[t["name"]]["avoid"] == want["avoid"]


def test_sandbox_exposes_tools_but_not_the_evaluator(tmp_path):
    from recover.multi.runtime import tool_env
    env = tool_env()
    probe = ("import importlib\nfor m in ['recover.tools.trip', 'recover.tools.dinner', 'recover.multi.trip', "
             "'recover.multi.runtime', 'recover.tasks.checker']:\n    try:\n        importlib.import_module(m); print(m, 'OK')\n"
             "    except Exception as e:\n        print(m, 'BLOCKED')\nimport os\nprint('KEY', bool(os.getenv('OPENAI_API_KEY')))")
    out = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, env=env, capture_output=True, text=True).stdout
    assert "recover.tools.trip OK" in out and "recover.tools.dinner OK" in out
    assert "recover.multi.trip BLOCKED" in out and "recover.tasks.checker BLOCKED" in out and "KEY False" in out


def test_mock_end_to_end(scenarios, tmp_path, monkeypatch):
    """The whole bank path runs offline (scripted LLM replies): project, checkpoint, changes, every action."""
    monkeypatch.setenv("METAAGENT_MOCK", "1")
    from recover.multi import runtime
    store = runtime.MultiStore(f"sqlite:///{tmp_path / 'm.db'}")
    for dom in (dinner, trip):
        s = scenarios[dom.DOMAIN][0]
        store.put_scenario(s)
        store.put_records(s.scenario_id, 1, [{**r, "speaker": r["subject"], "source_event_ids": []} for r in dom.gold_records(s)])
        ckpt = runtime.run_project(store, dom, s)
        assert ckpt["checkpoint_id"] and store.get_scenarios()[0].domain
        ch = dom.generate_changes(s, dom.oracle(s.travelers, s.tables))[0]
        for action in (*runtime.ACTIONS, "existing_team"):
            row = runtime.run_branch(store, dom, ckpt, s, ch, action)
            assert row["status"] == "ok", row.get("error")
        view = runtime.decision_view(dom, ckpt, ch)
        assert set(view["working_state"]) == set(dom.PREDICATES)


def test_encoder_normalization_rules():
    from recover.multi.runtime import _normalize
    events = [{"event_id": "e1", "session": 1, "speaker": "Ines", "text": "I'd prefer to land by 16:30, but anything before 19:30 works."},
              {"event_id": "e2", "session": 1, "speaker": "Omar", "text": "Ines asked me to pass this on: their total can't go over $520."},
              {"event_id": "e3", "session": 1, "speaker": "Ines", "text": "Ideally rated 4.2 or more; anything from 3.5 up is fine."}]
    raw = [{"subject": "Ines", "speaker": "Ines", "kind": "arrival_deadline", "value": "19:30", "strength": "mandatory",
            "limit_value": "16:30", "source_event_ids": ["e1"]},
           {"subject": "ines", "speaker": "Omar", "kind": "trip_budget", "value": "$520", "strength": "strict",
            "limit_value": "520", "source_event_ids": ["e2"]},
           {"subject": "Omar", "speaker": "Ines", "kind": "min_rating", "value": "3.5", "strength": None,
            "limit_value": "4.2", "source_event_ids": ["e3"]}]
    d, b, r = _normalize(raw, events, ["Ines", "Omar"])
    assert (d["value"], d["limit_value"], d["strength"]) == ("16:30", "19:30", "flexible")
    assert (b["subject"], b["speaker"], b["strength"], b["limit_value"]) == ("Ines", "Omar", "strict", None)
    assert (r["subject"], r["value"], r["limit_value"], r["strength"]) == ("Ines", "4.2", "3.5", "flexible")


def test_learner_and_acquisition_on_synthetic_bank(monkeypatch):
    """Analysis code runs end to end on a synthetic bank where revising is right exactly when a fact is set."""
    import numpy as np
    from types import SimpleNamespace
    from recover.multi import learn
    rng = np.random.RandomState(0)

    def ctx(i):
        x = {p: bool(rng.rand() < 0.3) for p in dinner.PREDICATES}
        broken = x["price_over_limit"]
        cells = {"continue": {1: {"success": not broken, "usd": 0.0}},
                 "retrieve_validate": {r: {"success": True, "usd": 0.002} for r in (1, 2)},
                 "revise_validate": {r: {"success": True, "usd": 0.004} for r in (1, 2)}}
        return {"x": x, "cells": cells, "broken": broken, "task": f"t{i // 3}", "change": SimpleNamespace(kind="price")}
    train, final = [ctx(i) for i in range(90)], [ctx(i) for i in range(30)]
    model = learn.FlatController(dinner.PREDICATES).fit(train, c0=0.004)
    acc = np.mean([model.decide(c["x"]) in learn.best_actions(c, 0.004) for c in final])
    assert acc >= 0.9
    monkeypatch.setitem(learn.ACQ, "seeds", 2)
    monkeypatch.setitem(learn.ACQ, "fractions", [0.2, 0.5])
    out = learn.acquisition(train, final, 0.004, dinner, list(dinner.PREDICATES))
    assert set(out["auc_mean"]) == set(learn.ACQ["strategies"]) and "decision_aware - random" in out["differences_auc"]


def test_dinner_names_are_read_as_ids(scenarios):
    s = scenarios["dinner"][0]
    rest = dinner.load(s.tables["restaurants"])
    rid, row = sorted(rest.items())[0]
    text = f"PLAN: {s.names[0]} = {row['Name']}. (cheapest)\nPLAN: {s.names[1]} = **{rid}**"
    assert dinner.parse_plan(text, s.names, s.tables) == {s.names[0]: rid, s.names[1]: rid}
    req = {n: {"max_cost": None, "min_rating": None, "avoid": []} for n in s.names}
    assert _quiet(dinner_tools.check_dinner, s.tables["restaurants"], {s.names[0]: row["Name"], s.names[1]: rid}, req)
