"""Harness correctness with a deterministic test double (no API calls). The double plays the encoder and the three
team roles, runs the real code tool (show_flights / check_plan in a subprocess), and reports fake token usage so the
ledger and budget caps are exercised. Determinism here is the double's, not an LLM's."""
import copy
import io
import json
import random
from contextlib import redirect_stdout
from dataclasses import replace
from types import SimpleNamespace

import pytest

from recover import config
from recover.memory.store import Store
from recover.runtime import harness
from recover.runtime.harness import CheckpointError, branch_key, decision_view, run_branch, run_project
from recover.runtime.mas import CheckpointableMAS, team_hash
from recover.tasks import checker
from recover.tasks.generator import build_pair, generate_changes, spec_after
from recover.tools.flights import show_flights
from standin import CALLS, FAULTS, PLAN, TASK, install

@pytest.fixture
def h(monkeypatch, tmp_path):
    install(monkeypatch)
    CALLS.clear(), PLAN.clear(), FAULTS.clear()
    pair = build_pair(TASK, "train", random.Random(1), "deadline")
    for s in pair:
        PLAN[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
    store = Store(f"sqlite:///{tmp_path}/h.db")
    s = pair[0]
    ckpt = run_project(store, s, budget_usd=1.0)
    assert ckpt["initial"]["valid"]
    changes = generate_changes(s, ckpt["plan"])
    for ch in changes:
        PLAN[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))
    return SimpleNamespace(store=store, pair=pair, s=s, ckpt=ckpt, changes=changes, change=changes[0])


def _events(store, out, kind=None):
    return [e for e in store.get_run_events(out["run_id"]) if kind is None or e["kind"] == kind]


def _rehash(ckpt, **changes):
    c = {**copy.deepcopy(ckpt), **changes}
    c["checkpoint_id"] = harness._sha({k: v for k, v in c.items() if k != "checkpoint_id"})[:16]
    return c


# 1 ------------------------------------------------------------------------------------------------------------------
def test_resume_starts_from_saved_state_not_latest(h, monkeypatch):
    saved = json.loads(json.dumps(h.ckpt))
    h.store.put_records(h.s.scenario_id, 1, [])                         # memory changes after the checkpoint
    newer = copy.deepcopy(saved["mas"]["spec"])
    newer["agents"][2]["system_prompt"] += " Newer prompt."
    monkeypatch.setattr(harness.actions, "load_team", lambda *a: newer)  # and so does the team file
    CALLS.clear()
    out = run_branch(h.store, saved, h.s, h.change, "retrieve_validate")
    assert out["status"] == "ok" and out["versions"]["team"] == saved["mas"]["team_hash"] != team_hash(newer)
    first = CALLS[0]                                                    # the verifier resumes with its saved context
    saved_ctx = saved["mas"]["messages"]["2"]
    assert first["messages"][:len(saved_ctx)] == saved_ctx and "Newer prompt" not in first["sp"]
    memory = next(e for e in _events(h.store, out, "broadcast") if "REQUIREMENTS" in e["data"]["text"])
    names = [t.name for t in h.s.travelers]
    assert memory["data"]["text"] == harness.actions.memory_message(          # built from the checkpoint's records
        harness.actions.memory_requirements(names, saved["memory"]["records"], h.change))

    monkeypatch.setattr(config, "HORIZON_TRANSITIONS", 3)                # a different continuation is refused
    assert run_branch(h.store, saved, h.s, h.change, "revise_validate")["status"] == "error"


def test_tampered_artifact_is_refused(h):
    import os
    path = h.ckpt["table"]
    original = open(path).read()
    os.chmod(path, 0o644)
    try:
        with open(path, "a") as f:
            f.write("F99,1,00:00,00:01\r\n")
        out = run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate")
        assert out["status"] == "error" and "artifact changed" in out["error"]
    finally:   # tables are shared by later tests
        with open(path, "w", newline="") as f:
            f.write(original)
        os.chmod(path, 0o444)


# 2 ------------------------------------------------------------------------------------------------------------------
def test_branches_cannot_mutate_parent_or_each_other(h):
    before = copy.deepcopy(h.ckpt)
    parent_events = h.store.get_run_events(h.ckpt["run_id"])
    hashes = {p: checker.sha_file(p) for p in (h.ckpt["table"], h.change.table_path)}
    revise = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")       # writes notes.txt in its workdir
    retrieve = run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate")
    assert revise["status"] == retrieve["status"] == "ok"
    assert h.ckpt == before and h.store.get_checkpoint(h.ckpt["checkpoint_id"]) == json.loads(json.dumps(before))
    harness.verify_checkpoint(h.store.get_checkpoint(h.ckpt["checkpoint_id"]))
    assert h.store.get_run_events(h.ckpt["run_id"]) == parent_events
    assert {p: checker.sha_file(p) for p in hashes} == hashes
    notes = [e["data"]["text"] for e in _events(h.store, retrieve, "tool_result") if "NOTES" in e["data"]["text"]]
    assert notes and all(f"NOTES {h.ckpt['table']}" in n and h.change.table_path not in n for n in notes)
    assert h.change.table_path not in json.dumps(h.ckpt["mas"])


# 3 ------------------------------------------------------------------------------------------------------------------
def test_change_is_applied_exactly_once(h):
    assert h.change.text not in json.dumps(h.ckpt["mas"])
    FAULTS["planner_raise"] = 1                          # attempt 1 fails after the change was broadcast
    first = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    assert first["status"] == "error" and len(_events(h.store, first, "change")) == 1
    CALLS.clear()
    second = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    assert second["status"] == "ok" and second["attempt"] == 2 and len(_events(h.store, second, "change")) == 1
    for call in CALLS:                                   # fresh restore: no agent sees the change twice
        assert sum(h.change.text in m["content"] for m in call["messages"]) == 1


# 4, 5 ----------------------------------------------------------------------------------------------------------------
def test_unchanged_tool_calls_reproduce_and_changed_calls_use_branch_tables(h):
    parent = h.store.get_run_events(h.ckpt["run_id"])
    calls = [(c, r) for c, r in zip(parent, parent[1:]) if c["kind"] == "tool_call"]
    assert len(calls) == 2
    mas = CheckpointableMAS.restore(None, h.ckpt["mas"])
    for call, result in calls:
        assert call["data"]["inputs"] == {h.ckpt["table"]: h.ckpt["artifacts"][h.ckpt["table"]]}
        assert mas.codeinterpreter(call["data"]["text"]) == result["data"]["text"]

    out = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    search = next(e for e in _events(h.store, out, "tool_call") if "show_flights" in e["data"]["text"])
    assert search["data"]["inputs"] == {h.change.table_path: checker.sha_file(h.change.table_path)}
    result = _events(h.store, out)[search["seq"] + 1]["data"]["text"]
    expected, original = io.StringIO(), io.StringIO()
    with redirect_stdout(expected):
        show_flights(h.change.table_path)
    with redirect_stdout(original):
        show_flights(h.ckpt["table"])
    assert result == expected.getvalue() != original.getvalue()


# 6 ------------------------------------------------------------------------------------------------------------------
def test_cache_keys_include_versions(h):
    out = run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate")
    n_events, CALLS[:] = len(h.store.get_run_events()), []
    assert run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate") == out and not CALLS   # cache hit
    assert len(h.store.get_run_events()) == n_events
    key = branch_key(h.ckpt, h.change, "retrieve_validate")
    memory = {**h.ckpt["memory"], "records": h.ckpt["memory"]["records"][:-1]}
    spec = copy.deepcopy(h.ckpt["mas"])
    spec["model"]["temperature"] = 0.7
    variants = [branch_key(h.ckpt, h.change, "revise_validate"), branch_key(h.ckpt, h.change, "retrieve_validate", 2),
                branch_key(h.ckpt, replace(h.change, text=h.change.text + "!"), "retrieve_validate"),
                branch_key(_rehash(h.ckpt, memory=memory), h.change, "retrieve_validate"),
                branch_key(_rehash(h.ckpt, mas=spec), h.change, "retrieve_validate"),
                branch_key(_rehash(h.ckpt, config="other"), h.change, "retrieve_validate")]
    assert key not in variants and len(set(variants)) == len(variants)
    newer = copy.deepcopy(h.ckpt["mas"]["spec"])
    newer["agents"][0]["system_prompt"] += " v2"
    assert run_project(h.store, h.s, budget_usd=1.0, spec=newer)["checkpoint_id"] != h.ckpt["checkpoint_id"]


# 7 ------------------------------------------------------------------------------------------------------------------
def test_retries_do_not_duplicate_committed_events(h):
    rows = h.store.get_run_events(h.ckpt["run_id"])
    h.store.commit_run([{k: r[k] for k in r} for r in rows])          # a repeated commit replaces, never appends
    assert h.store.get_run_events(h.ckpt["run_id"]) == rows
    n = len(h.store.get_run_events())
    assert run_project(h.store, h.s, budget_usd=1.0) == json.loads(json.dumps(h.ckpt))   # committed: not re-run
    assert len(h.store.get_run_events()) == n
    FAULTS["planner_raise"] = 1
    failed = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    ok = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    again = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    assert failed["run_id"] != ok["run_id"] and again == ok
    a1, a2 = _events(h.store, failed), _events(h.store, ok)
    assert a1[-2]["kind"] == "error" and not any(e["kind"] == "error" for e in a2)   # failure kept, not duplicated
    keys = [(e["run_id"], e["seq"]) for e in h.store.get_run_events()]
    assert len(keys) == len(set(keys))


# 8 ------------------------------------------------------------------------------------------------------------------
def test_no_project_mixup_or_hidden_leakage(h):
    other = h.pair[1]
    ckpt2 = run_project(h.store, other, budget_usd=1.0)
    CALLS.clear()
    outs = [run_branch(h.store, h.ckpt, h.s, ch, a) for ch in h.changes for a in config.ACTIONS]
    for s, c in ((h.s, h.ckpt), (other, ckpt2)):
        ident = c["identity"]
        events = h.store.get_run_events(project_id=c["project_id"])
        msgs = [e for e in events if e["kind"] == "message"]
        assert [m["data"]["text"] for m in msgs] == [e["text"] for e in s.events]
        assert all(m["user_id"] == ident["users"][m["data"]["actor"]] for m in msgs)
        assert all(m["session_id"] in ident["sessions"] for m in msgs)
        memory = next(e for e in events if e["kind"] == "memory_write")
        assert memory["data"]["orphans"] == [] and c["memory"]["records"]
    unique = {e["text"] for e in h.s.events} ^ {e["text"] for e in other.events}
    assert unique
    for text in unique:   # each project's agents saw their own conversation and never the other project's
        mine = h.ckpt if text in {e["text"] for e in h.s.events} else ckpt2
        theirs = ckpt2 if mine is h.ckpt else h.ckpt
        assert text in json.dumps(mine["mas"]["messages"]) and text not in json.dumps(theirs["mas"]["messages"])
    assert not set(h.ckpt["identity"]["users"].values()) & set(ckpt2["identity"]["users"].values())

    hidden = {h.s.scenario_id, other.scenario_id, h.s.pair_id, "harmless", "plan_valid_after", "feasible_after",
              *(ch.change_id for ch in h.changes), f"-{h.s.variant}", f"-{other.variant}"}
    visible = json.dumps([h.ckpt["mas"]["messages"], ckpt2["mas"]["messages"], [c["messages"] for c in CALLS],
                          [decision_view(h.ckpt, ch) for ch in h.changes]])
    assert not [t for t in hidden if t in visible]
    assert set(decision_view(h.ckpt, h.change)) == {"project_id", "plan", "memory", "change", "change_text",
                                                    "working_state"}
    assert all(o["status"] == "ok" for o in outs)
    with pytest.raises(CheckpointError, match="belong"):                      # another project's scenario
        run_branch(h.store, h.ckpt, other, h.change, "retrieve_validate")


# 9 ------------------------------------------------------------------------------------------------------------------
def test_agent_tool_and_budget_failures_are_recorded(h, tmp_path):
    FAULTS["tool_raise"] = 1
    out = run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate")
    errors = [e for e in _events(h.store, out, "tool_result") if e["data"]["error"]]
    assert out["status"] == "ok" and len(errors) == 1 and "boom" in errors[0]["data"]["text"]

    FAULTS["planner_raise"] = 1
    out = run_branch(h.store, h.ckpt, h.s, h.change, "revise_validate")
    row = h.store.get_outcome(out["key"])
    assert row["status"] == "error" and "API unavailable" in row["data"]["error"]
    assert [e["kind"] for e in _events(h.store, out)][:3] == ["change", "broadcast", "broadcast"]

    FAULTS.clear()
    FAULTS["stall"] = 1
    out = run_branch(h.store, h.ckpt, h.s, h.change, "retrieve_validate", rep=2)
    assert out["status"] == "ok" and not out["completed"] and not out["success"]
    assert any(e["kind"] == "end" and e["data"]["text"] == "stalled" for e in _events(h.store, out))

    FAULTS.clear()
    poor = _rehash(h.ckpt, budget={**h.ckpt["budget"], "remaining_usd": 1e-9})
    out = run_branch(h.store, poor, h.s, h.change, "revise_validate")
    assert out["status"] == "budget" and out["calls"] == 1                       # one call, then refused

    broke = Store(f"sqlite:///{tmp_path}/broke.db")
    with pytest.raises(RuntimeError, match="failed"):
        run_project(broke, h.s, budget_usd=0.0)
    (row,) = broke.get_outcomes()
    assert row["status"] == "budget" and broke.get_run_events()[-1]["kind"] == "error"
