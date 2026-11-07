"""LLM coordinator baselines that choose the same first actions as the learned controllers.

full_history  reads every original message, the current plan and the change notice
living_spec   maintains a requirements document (rewritten after each session) and reads it plus the change
Both see the same action menu and the booked flights' rows from the pre-change table (the same table evidence the
rule and learned controllers read); their decision calls are charged as deployment cost. An unparseable reply falls
back to retrieve_validate and is marked "[unparsed]" in the stored rationale so fallbacks can be counted.
"""
import json
import re

from baseclass.LLM import LLM

from recover import config
from recover.ledger import get_ledger
from recover.runtime.actions import render_plan
from recover.tools.flights import load_flights

MENU = """Choose the first recovery action:
- continue: keep the current plan unchanged (no cost). Right when the change cannot make the plan violate any
  traveler's hard requirement.
- retrieve_validate: re-read the travelers' original statements and re-check the current plan against the updated
  flight table (moderate cost); the plan is revised only if a check fails.
- revise_validate: re-plan the affected travelers and verify the result (highest cost).
The goal is a final plan that satisfies every traveler's hard requirements, without unnecessary work.
Reply with JSON only: {"action": "<continue|retrieve_validate|revise_validate>", "reason": "<one sentence>"}"""

SPEC_SYSTEM = ("You maintain a concise living specification of a group trip: for each traveler, their budget, "
               "arrival deadline and companion requirements, and for each whether it is a hard limit or flexible "
               "(with the relaxed limit). Keep it short and factual. Output only the updated specification.")


def _parse_action(text):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = {}
    action = data.get("action")
    if action not in config.ACTIONS:   # unparseable -> the cautious middle option, marked so it can be counted
        return "retrieve_validate", "[unparsed] " + (text or "")[:200]
    return action, data.get("reason", "")


def booked_rows(plan, table_path):
    """The booked flights as listed in the (agent-visible) pre-change table."""
    rows = {r["FlightNumber"]: r for r in load_flights(table_path)} if table_path else {}
    return "\n".join(f"{name}: {fn} ${rows[fn]['Price']} dep {rows[fn]['DepTime']} arr {rows[fn]['ArrTime']}"
                     for name, fn in (plan or {}).items() if fn in rows) or "(unknown)"


def full_history_decide(scenario, plan, change):
    history = "\n".join(f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in scenario.events)
    prompt = (f"Trip: {scenario.origin} -> {scenario.dest} on {scenario.date}.\nFull conversation:\n{history}\n\n"
              f"Current plan:\n{render_plan(plan)}\nBooked flights before the change:\n"
              f"{booked_rows(plan, scenario.table_path)}\n\nNew event:\n{change.text}\n\n{MENU}")
    llm = LLM(system_prompt="You are the recovery coordinator of a travel-booking agent team.")
    with get_ledger().track(f"full_history:{change.change_id}", "coordinator") as cost:
        reply = llm.chat(prompt, temperature=0.0, model=config.COORDINATOR_MODEL)
    action, reason = _parse_action(reply)
    return action, cost["usd"], reason


def build_living_spec(scenario):
    spec, usd = "(empty)", 0.0
    for session in sorted({e["session"] for e in scenario.events}):
        msgs = "\n".join(f"{e['speaker']}: {e['text']}" for e in scenario.events if e["session"] == session)
        llm = LLM(system_prompt=SPEC_SYSTEM)
        with get_ledger().track(f"living_spec:{scenario.scenario_id}:s{session}", "coordinator") as cost:
            spec = llm.chat(f"Current specification:\n{spec}\n\nNew messages (session {session}):\n{msgs}",
                            temperature=0.0, model=config.COORDINATOR_MODEL)
        usd += cost["usd"]
    return spec, usd


def living_spec_decide(spec, plan, change, table_path=None):
    prompt = (f"Trip specification:\n{spec}\n\nCurrent plan:\n{render_plan(plan)}\nBooked flights before the change:\n"
              f"{booked_rows(plan, table_path)}\n\nNew event:\n{change.text}\n\n{MENU}")
    llm = LLM(system_prompt="You are the recovery coordinator of a travel-booking agent team.")
    with get_ledger().track(f"living_spec:{change.change_id}", "coordinator") as cost:
        reply = llm.chat(prompt, temperature=0.0, model=config.COORDINATOR_MODEL)
    action, reason = _parse_action(reply)
    return action, cost["usd"], reason
