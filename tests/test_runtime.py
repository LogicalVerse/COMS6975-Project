import json

from recover.runtime.mas import CheckpointableMAS, load_team, parse_plan


def test_parse_plan_formats():
    text = "PLAN: Maya = F12\n**PLAN:** leo: F34\nPLAN: Stranger = F9"
    assert parse_plan(text, ["Maya", "Leo"]) == {"Maya": "F12", "Leo": "F34"}


def test_snapshot_roundtrip_and_resume(scripted_llm, tmp_path):
    scripted_llm[str(tmp_path / "t.csv")] = {"Maya": "F1"}
    spec = load_team()
    mas = CheckpointableMAS(spec)
    snaps = {}
    result = mas.run(mas.initial_state(), user_input=f"Book. Flight table (CSV): {tmp_path / 't.csv'}",
                     on_transition=lambda m, nxt, n: snaps.setdefault(nxt, m.snapshot(nxt, n)))
    assert result.completed and parse_plan(result.output, ["Maya"]) == {"Maya": "F1"}
    assert result.path == ["1", "2", "3", "4"]

    snap = json.loads(json.dumps(snaps["2"]))           # survives serialization (stored as JSON)
    restored = CheckpointableMAS.restore(spec, snap)
    assert {a: l.messages for a, l in restored.llms.items()} == snap["messages"]
    resumed = restored.run(snap["next_state"], transitions=snap["transitions"])
    assert resumed.completed and resumed.path == ["2", "3", "4"]
    assert parse_plan(resumed.output, ["Maya"]) == parse_plan(result.output, ["Maya"])


def test_restore_rejects_other_team(scripted_llm):
    spec = load_team()
    snap = CheckpointableMAS(spec).snapshot()
    other = json.loads(json.dumps(spec))
    other["agents"][0]["system_prompt"] += " changed"
    try:
        CheckpointableMAS.restore(other, snap)
        raise AssertionError("expected ValueError")
    except ValueError:
        pass
