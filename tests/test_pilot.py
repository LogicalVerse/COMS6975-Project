"""Headroom pilot end to end on one dev task with the deterministic double (no API calls)."""
import importlib.util
import random
from pathlib import Path

import pytest

from baseclass import LLM as llm_module
from recover.data.travelplanner import Task, is_dev
from recover.memory.store import Store
from recover.tasks import checker
from recover.tasks.generator import build_pair, spec_after
from standin import FLIGHTS, PLAN, install, team_chat

spec = importlib.util.spec_from_file_location("pilot", Path(__file__).parent.parent / "experiments" / "pilot_headroom.py")
pilot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pilot)


def _dev_task():
    cities = ["Austin", "Denver", "Boston", "Tulsa", "Reno", "Omaha", "Fresno", "Akron"]
    origin, dest = next((o, d) for o in cities for d in cities if o != d and is_dev(f"{o}->{d}"))
    return Task("t-dev", origin, dest, "2022-03-10", FLIGHTS)


@pytest.fixture
def piloted(monkeypatch, tmp_path):
    install(monkeypatch)
    monkeypatch.setattr(pilot, "OUT", tmp_path / "pilot")
    PLAN.clear()
    store = Store(f"sqlite:///{tmp_path}/p.db")
    pair = build_pair(_dev_task(), "train", random.Random(3), "budget")
    for s in pair:
        store.put_scenario(s)
        PLAN[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
    original = pilot.generate_changes

    def changes_with_answers(s, plan):   # the double's planner needs the oracle answer for each change table
        out = original(s, plan)
        for ch in out:
            PLAN[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))
        return out
    monkeypatch.setattr(pilot, "generate_changes", changes_with_answers)
    for s in pilot.dev_scenarios(store, 1):
        pilot.run_history(store, s, reps=2, project_usd=1.0)
    pilot.run_extra(store, pair, n_changes=2, reps=2, extra_reps=1)
    return store, pair, pilot.analyze(store)


def test_pilot_runs_and_reports_every_section(piloted):
    store, pair, report = piloted
    counts = report["counts"]
    assert counts["histories"] == 2 and counts["complete_changes"] == counts["changes"] > 0 and not report["errors"]
    systems = report["systems"]
    assert set(pilot.COORDS) <= set(systems) and "best_tested_success_cross_fit" in systems
    # continue succeeds exactly when the change left the plan valid (the hidden label), so the harmless split is right
    assert systems["always_continue"]["success"] == pytest.approx(counts["harmless"] / counts["complete_changes"])
    assert report["headroom"]["baseline"] in ("always_retrieve_validate", "dependency_rule")
    assert report["replay_noise"]["extra_rep_subset"]["cells"] == 4          # 2 changes x 2 actions x 3 reps
    assert report["full_information"]["gold_memory"]
    assert report["cost"]["per_action"]["revise_validate"]["tool_calls"] > 0
    assert report["cost"]["coordinator_unparsed"]["full_history"] >= 1       # fallbacks are counted, not hidden
    assert sum(f["n"] for f in report["failures"].values()) > 0
    assert all(f["examples"] for f in report["failures"].values())
    assert (pilot.OUT / "pilot_changes.csv").exists() and (pilot.OUT / "pilot_tasks.csv").exists()


def test_rerun_is_free_and_analysis_refuses_non_dev(piloted, monkeypatch):
    store, pair, report = piloted
    n = len(store.get_outcomes())
    calls = []
    monkeypatch.setattr(llm_module.LLM, "chat", lambda *a, **k: calls.append(1) or "")
    for s in pair:   # committed branches and decisions are reused; only the coordinators' closures are rebuilt
        pilot.run_history(store, s, reps=2, project_usd=1.0)
    assert len(store.get_outcomes()) == n and not calls
    other = build_pair(Task("t-x", "Nowhere", "Elsewhere", "2022-03-10", FLIGHTS), "train", random.Random(3), "budget")[0]
    if not is_dev(other.route):
        PLAN[other.table_path] = checker.oracle_plan(other.travelers, checker.load_table(other.table_path))
        monkeypatch.setattr(llm_module.LLM, "chat", team_chat)
        pilot.harness.run_project(store, other, budget_usd=1.0)
        with pytest.raises(AssertionError, match="non-dev"):
            pilot.analyze(store)


def test_plan_cost_matches_unit_costs():
    p = pilot.plan_cost(10, 2, 0, 0)
    assert p["histories"] == 20 and 0.5 < p["usd_est"] < 1.5 and p["suggested_cap_usd"] > p["usd_est"]
