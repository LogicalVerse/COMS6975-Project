"""Offline test setup: temporary data dir + SQLite, and a scripted LLM that plays every role without API calls."""
import json
import os
import re
import sys
import tempfile

_TMP = tempfile.mkdtemp(prefix="recover_test_")
os.environ["RECOVER_DATA_DIR"] = _TMP
os.environ["RECOVER_DB_URL"] = f"sqlite:///{_TMP}/test.db"
os.environ["RECOVER_TASKS_PER_SPLIT"] = "3"
os.environ["RECOVER_FINAL_TASKS"] = "3"
os.environ["RECOVER_LEDGER_PATH"] = f"{_TMP}/ledger.jsonl"
os.environ["RECOVER_FREEZE_PATH"] = f"{_TMP}/freeze.json"
os.environ["RECOVER_SEAL_PATH"] = f"{_TMP}/seal.json"
os.environ["RECOVER_ANALYSIS_WORKERS"] = "1"
os.environ["OPENAI_API_KEY"] = "test-key-not-used"

import pytest  # noqa: E402

from baseclass import LLM as llm_module  # noqa: E402

PLAN_ANSWER = {}   # scenario table path -> plan the scripted planner proposes


def _table_path(messages):
    paths = re.findall(r"(/\S+?\.csv)", "\n".join(m["content"] for m in messages))
    return paths[-1] if paths else None


def scripted_chat(self, message, temperature=0.2, model=None, response_format=None):
    """Plays the encoder, coordinators and the three team roles from the system prompt."""
    self.messages.append({"role": "user", "content": message})
    sp = self.system_prompt
    if "memory records" in sp:
        facts = []
        for line in message.splitlines():
            m = re.match(r"(e\d+) \| (\w+): (.*)", line)
            if m and "budget" in m.group(3).lower():
                facts.append({"subject": m.group(2), "speaker": m.group(2), "kind": "budget",
                              "value": re.findall(r"\$(\d+)", m.group(3))[0], "strength": "strict",
                              "limit": None, "source_event_ids": [m.group(1)]})
        reply = json.dumps({"records": facts})
    elif "living specification" in sp:
        reply = "spec: travelers and limits"
    elif "recovery coordinator" in sp:
        reply = '{"action": "retrieve_validate", "reason": "scripted"}'
    elif sp.startswith("You are the Flight Search Agent"):
        reply = "REQUIREMENTS: {} Candidates listed. <STATE_TRANS>: 2"
    elif sp.startswith("You are the Planner Agent"):
        plan = PLAN_ANSWER.get(_table_path(self.messages), {})
        reply = "\n".join(f"PLAN: {k} = {v}" for k, v in plan.items()) + "\n<STATE_TRANS>: 3"
    elif sp.startswith("You are the Verifier Agent"):
        if "final step" in message:
            plan = PLAN_ANSWER.get(_table_path(self.messages), {})
            reply = "<|submit|>\n" + "\n".join(f"PLAN: {k} = {v}" for k, v in plan.items())
        else:
            reply = "All checks pass. <STATE_TRANS>: 4"
    else:
        reply = "ok"
    self.messages.append({"role": "assistant", "content": reply})
    return reply


@pytest.fixture
def scripted_llm(monkeypatch):
    monkeypatch.setattr(llm_module.LLM, "chat", scripted_chat)
    monkeypatch.setattr(llm_module.LLM, "__init__", _fake_init)
    return PLAN_ANSWER


def _fake_init(self, system_prompt="You are a helpful assistant", use_azure=False):
    self.messages = [{"role": "system", "content": system_prompt}]
    self.system_prompt = system_prompt
    self.token_cost = self.prompt_tokens = self.completion_tokens = 0
    self.mock = True
