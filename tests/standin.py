"""Deterministic stand-in for every LLM role (no API calls), shared by the harness/pilot/learning tests and the
stand-in demo. It runs the real code tool (show_flights / check_plan in a subprocess) and reports fake token usage
so the ledger and budget caps are exercised. Importing it has no side effects; `install()` patches MetaAgent's LLM.

Behaviour: a rule-based encoder that misses relayed statements; a Search agent that lists flights; a Planner that
proposes the cheapest valid plan for the current table (from PLAN); a Verifier that runs check_plan with the team's
latest REQUIREMENTS and sends failures back. FAULTS injects failures and FAULTS["noise"] skipped verifications.
Anything learned from it is about this script, not about LLM agents."""
import copy
import json
import random
import re
from types import SimpleNamespace

from baseclass import LLM as llm_module

from recover.data.travelplanner import Task


def fake_init(self, system_prompt="You are a helpful assistant", use_azure=False):
    self.messages = [{"role": "system", "content": system_prompt}]
    self.system_prompt = system_prompt
    self.token_cost = self.prompt_tokens = self.completion_tokens = 0
    self.mock = True


FLIGHTS = [{"FlightNumber": f"F{i}", "Price": p, "DepTime": d, "ArrTime": a} for i, (p, d, a) in enumerate([
    (180, "05:00", "07:00"), (150, "06:00", "08:00"), (210, "07:00", "09:00"), (130, "08:00", "10:00"),
    (120, "09:30", "11:30"), (260, "11:00", "13:00"), (110, "14:00", "16:00"), (300, "17:00", "19:00")], 1)]
TASK = Task("t-1", "Austin", "Denver", "2022-03-10", FLIGHTS)
CALLS, PLAN, FAULTS = [], {}, {}
RNG = random.Random(0)   # only used when FAULTS["noise"] is set (stand-in replay noise)
NAME = r"([A-Z][a-z]+)"


def _path(messages):
    """Current flight table: last table path outside tool output (tool output may echo older paths)."""
    text = "\n".join(m["content"] for m in messages if not m["content"].startswith("Action result"))
    paths = re.findall(r"(/\S+?\.csv)", text)
    return paths[-1] if paths else None


def _last_plan(messages):
    plan = {}
    for m in messages:
        for name, fn in re.findall(r"PLAN: (\w+) = (F\d+)", m["content"]):
            plan[name] = fn
    return plan


def _last_requirements(messages):
    found = {}
    for m in messages:
        for js in re.findall(r"REQUIREMENTS: (\{.*\})", m["content"]):
            try:
                found = json.loads(js)
            except json.JSONDecodeError:
                pass
    return found


def encode_double(message):
    """Rule-based stand-in encoder for the generator's templates. Deliberately misses relayed statements
    (a realistic memory gap), so memory can be wrong in a way the predicates can observe (memory_gap)."""
    recs = []
    for eid, speaker, text in re.findall(r"(e\d+) \| (\w+): (.*)", message):
        if "pass this on" in text or "mentioned they" in text:
            continue
        dollars, times = re.findall(r"\$(\d+)", text), re.findall(r"\b(\d{2}:\d{2})\b", text)
        base = {"subject": speaker, "speaker": speaker, "source_event_ids": [eid]}
        if dollars:
            flexible = len(dollars) > 1
            recs.append({**base, "kind": "budget", "value": dollars[0], "strength": "flexible" if flexible else "strict",
                         "limit": dollars[1] if flexible else None})
        elif times:
            flexible = len(times) > 1 or "any time" in text
            limit = times[1] if len(times) > 1 else ("23:59" if "any time" in text else None)
            recs.append({**base, "kind": "arrival_deadline", "value": times[0],
                         "strength": "flexible" if flexible else "mandatory", "limit": limit})
        elif "same flight" in text:
            other = re.findall(rf"same flight as {NAME}", text) or re.findall(rf"^{NAME} and I", text)
            recs.append({**base, "kind": "companion", "value": other[0] if other else None, "strength": "must", "limit": None})
        elif "'s flight" in text:
            recs.append({**base, "kind": "companion", "value": re.findall(rf"{NAME}'s flight", text)[0],
                         "strength": "prefer", "limit": None})
        elif not text.startswith("Hi"):
            recs.append({**base, "kind": "preference", "value": text, "strength": "none", "limit": None})
    return recs


def team_chat(self, message, temperature=0.2, model=None, response_format=None):
    for hook in llm_module.PRE_CALL_HOOKS:
        hook("gpt-4o-mini")
    self.messages.append({"role": "user", "content": message})
    CALLS.append({"sp": self.system_prompt, "messages": copy.deepcopy(self.messages)})
    sp, path = self.system_prompt, _path(self.messages)
    if "living specification" in sp:
        reply = "spec: travelers and limits"
    elif "recovery coordinator" in sp:
        reply = '{"action": "retrieve_validate", "reason": "scripted"}' if "cancel" in message else "no json here"
    elif "memory records" in sp:
        reply = json.dumps({"records": encode_double(message)})
    elif sp.startswith("You are the Flight Search Agent"):
        reply = ("REQUIREMENTS: {} Candidates listed. <STATE_TRANS>: 2" if message.startswith("Action result") else
                 "<execute>```python\nfrom recover.tools.flights import show_flights\n"
                 f"open('notes.txt', 'w').write({path!r})\nshow_flights({path!r})\n```</execute>")
    elif sp.startswith("You are the Planner Agent"):   # competent planner: the cheapest valid plan for the current table
        if FAULTS.get("planner_raise"):
            FAULTS["planner_raise"] -= 1
            raise RuntimeError("API unavailable")
        reply = "\n".join(f"PLAN: {k} = {v}" for k, v in PLAN.get(path, {}).items()) + "\n<STATE_TRANS>: 3"
    elif "final step" in message:                      # the verifier submits the last proposed plan
        reply = "<|submit|>\n" + "\n".join(f"PLAN: {k} = {v}" for k, v in _last_plan(self.messages).items())
    elif FAULTS.get("stall"):
        reply = "Still thinking."
    elif message.startswith("Action result"):
        reply = ("A check failed; the plan must be revised. <STATE_TRANS>: 2" if "SOME CHECKS FAIL" in message
                 else "All checks pass. <STATE_TRANS>: 4")
    elif FAULTS.get("tool_raise"):
        FAULTS["tool_raise"] -= 1
        reply = "<execute>```python\nraise ValueError('boom')\n```</execute>"
    elif FAULTS.get("noise") and RNG.random() < FAULTS["noise"]:
        reply = "The plan looks fine to me. <STATE_TRANS>: 4"   # skipped verification (stand-in replay noise)
    else:                                              # checks the last plan against the team's shared requirements
        reply = ("<execute>```python\nfrom recover.tools.flights import check_plan\n"
                 f"print('NOTES', open('notes.txt').read())\n"
                 f"check_plan({path!r}, {_last_plan(self.messages)!r}, {_last_requirements(self.messages)!r})\n"
                 "```</execute>")
    usage = SimpleNamespace(prompt_tokens=sum(len(m["content"]) for m in self.messages) // 4,
                            completion_tokens=len(reply) // 4, prompt_tokens_details=None)
    for hook in llm_module.USAGE_HOOKS:
        hook("gpt-4o-mini", usage)
    self.messages.append({"role": "assistant", "content": reply})
    return reply


def install(monkeypatch=None):
    if monkeypatch:
        monkeypatch.setattr(llm_module.LLM, "chat", team_chat)
        monkeypatch.setattr(llm_module.LLM, "__init__", fake_init)
    else:
        llm_module.LLM.chat, llm_module.LLM.__init__ = team_chat, fake_init
