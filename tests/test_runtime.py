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


def test_single_search_refuses_a_repeat_search(scripted_llm, monkeypatch):
    from baseclass import LLM as llm_module
    planner_replies = iter(["need more <STATE_TRANS>: 1", "still need more <STATE_TRANS>: 1", "PLAN: Maya = F1\n<STATE_TRANS>: 3"])
    searches = []

    def chat(self, message, temperature=0.2, model=None, response_format=None):
        if self.system_prompt.startswith("You are the Flight Search Agent"):
            searches.append(1)
            reply = "<STATE_TRANS>: 2"
        elif self.system_prompt.startswith("You are the Planner Agent"):
            reply = next(planner_replies)
        else:
            reply = "<|submit|>\nPLAN: Maya = F1" if "final step" in message else "<STATE_TRANS>: 4"
        self.messages.append({"role": "assistant", "content": reply})
        return reply

    monkeypatch.setattr(llm_module.LLM, "chat", chat)
    mas = CheckpointableMAS(load_team())
    result = mas.run("1", user_input="Book.", max_transitions=8, single_search=True)
    assert result.completed and result.path == ["1", "2", "3", "4"]   # the planner's repeat requests were refused
    assert len(searches) == 1
