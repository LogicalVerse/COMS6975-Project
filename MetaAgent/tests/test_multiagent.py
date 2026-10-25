"""Offline tests for the COMS6975 fixes to MultiAgentSystem (no API calls). Run: pytest MetaAgent/tests"""
import json
import os

import pytest

os.environ["METAAGENT_MOCK"] = "1"

from baseclass.MultiAgent import MultiAgentSystem, WORKSPACE_DIR  # noqa: E402

TEAM = os.path.join(os.path.dirname(__file__), "..", "examples", "travel", "flight_team.json")


@pytest.fixture
def spec():
    with open(TEAM) as f:
        return json.load(f)


@pytest.fixture
def mas(spec):
    return MultiAgentSystem(spec["agents"], spec["states"])


@pytest.mark.parametrize("output", [
    "done <STATE_TRANS>: 3",
    "done <STATE_TRANS>:3",
    "done <STATE_TRANS>: **3**",
    "done `<STATE_TRANS>: 3`",
    "done <State_TRANS>: 3",
])
def test_transition_tag_formats(mas, output):
    assert mas.get_next_state("2", output) == "3"


def test_transition_must_be_valid_for_current_state(mas):
    # 2 -> 2 is not a transition; the gpt-4o-mini failure mode.
    assert mas.get_next_state("2", "<STATE_TRANS>: 2") is None
    assert mas.get_next_state("2", "<STATE_TRANS>: None") is None


def test_transition_options_list_valid_targets(mas):
    text = mas.transition_options("2")
    assert "<STATE_TRANS>: 3" in text and "<STATE_TRANS>: 1" in text
    assert "<STATE_TRANS>: 4" not in text


def test_extract_action_keeps_code_verbatim(mas):
    output = ('Checking.\n<execute>```python\nlabel = "python"\nprint(label)\n'
              'print("<STATE_TRANS>: 4")\n```</execute>')
    code = mas.extract_action(output)
    assert 'label = "python"' in code
    assert 'print("<STATE_TRANS>: 4")' in code
    compile(code, "<agent>", "exec")


def test_extract_action_without_code(mas):
    assert mas.extract_action("I will run the code. <STATE_TRANS>: 2") is None


def test_spec_not_mutated_by_construction(spec):
    before = json.dumps(spec, sort_keys=True)
    MultiAgentSystem(spec["agents"], spec["states"])
    second = MultiAgentSystem(spec["agents"], spec["states"])
    assert json.dumps(spec, sort_keys=True) == before
    prompt = second.llms["1"].system_prompt
    assert prompt.count("<STATE_TRANS>: None") == 1
    second.reset()
    assert second.llms["1"].system_prompt.count("<STATE_TRANS>: None") == 1


def test_mock_run_walks_fsm_from_any_cwd(mas, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result, tokens = mas.start("Maya: budget $500, must arrive before 09:00.")
    assert "mock final answer" in result and tokens == 0
    with open(os.path.join(WORKSPACE_DIR, "running_log.log")) as f:
        log = f.read()
    assert "Transition to next state: 4" in log and "<|completed|>" in log
