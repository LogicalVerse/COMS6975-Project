"""Initial planning runs and the recovery actions applied from a checkpoint after a change.

Actions (the coordinator chooses the *first* one; the fixed MetaAgent FSM continues for at most H transitions):
  continue           keep the current plan; no LLM calls
  retrieve_validate  give every agent the hard limits from memory and the original statements about affected
                     travelers, then the Verifier re-checks the current plan against the updated table; if a check
                     fails the FSM sends it back for revision
  revise_validate    the same retrieval, then the Search agent lists fresh candidates from the updated table, the
                     Planner re-plans the affected travelers and the Verifier checks the result
  existing_team      (baseline, not a coordinator action) the change is appended and the team re-runs its normal
                     workflow from the initial state, with no retrieval
"""
import json
import os

from recover import config
from recover.ledger import get_ledger
from recover.runtime.mas import CheckpointableMAS, load_team, parse_plan, team_hash
from recover.tasks import checker
from recover.tasks.generator import spec_after

ENTRY_STATE = {"retrieve_validate": "3", "revise_validate": "1", "existing_team": "1"}


def render_input(scenario):
    lines = [f"Book one outbound flight per traveler from {scenario.origin} to {scenario.dest} on {scenario.date}.",
             f"Flight table (CSV): {scenario.table_path}", "", "Conversation so far:"]
    for e in scenario.events:
        lines.append(f"[Session {e['session']}] {e['speaker']}: {e['text']}")
    return "\n".join(lines)


def render_plan(plan):
    return "\n".join(f"PLAN: {name} = {fn}" for name, fn in (plan or {}).items())


def affected_travelers(plan, change):
    """Observable: travelers booked on the changed flight, or the subject of a requirement update."""
    names = {n for n, fn in (plan or {}).items() if change.flight_number and fn == change.flight_number}
    if change.requirement:
        names.add(change.requirement["traveler"])
    return sorted(names)


def retrieve_evidence(store, scenario, names, records=None):
    """Original statements about `names`, located through memory records' evidence pointers when available."""
    records = records if records is not None else store.get_records(scenario.scenario_id)
    lowered = {n.lower() for n in names}
    ids = sorted({eid for r in records if (r["subject"] or "").lower() in lowered
                  for eid in (r["source_event_ids"] or [])}, key=lambda e: int(e[1:]) if e[1:].isdigit() else 0)
    if not ids:   # encoder found nothing: fall back to every statement mentioning them
        ids = [e["event_id"] for e in scenario.events if lowered & {a.lower() for a in e["about"]}]
    by_id = {e["event_id"]: e for e in scenario.events}
    return [by_id[i] for i in ids if i in by_id]


def memory_requirements(names, records, change):
    """Hard limits per traveler from structured memory, with any requirement update in the change applied."""
    latest = {}
    for r in records:
        latest[((r["subject"] or "").lower(), r["kind"])] = r
    out = {}
    for name in names:
        budget = latest.get((name.lower(), "budget"))
        deadline = latest.get((name.lower(), "arrival_deadline"))
        companion = latest.get((name.lower(), "companion"))
        out[name] = {"max_price": _number((budget["limit_value"] or budget["value"]) if budget else None),
                     "latest_arrival": (deadline["limit_value"] or deadline["value"]) if deadline else None,
                     "same_flight_as": companion["value"] if companion and companion["strength"] == "must" else None}
    if change.requirement:
        out[change.requirement["traveler"]]["latest_arrival"] = change.requirement["deadline"]
    return out


def _number(value):
    digits = str(value).replace(",", "") if value is not None else ""
    return int(float(digits)) if digits.replace(".", "", 1).isdigit() else None


def change_message(change):
    return (f"[Session 3] {change.text}\nThe current flight table is now: {change.table_path}\n"
            "Flights printed by show_flights with a traveler's limits already satisfy those limits, so do not re-compare "
            "prices or times by hand; check_plan decides whether a plan is valid.")


def memory_message(requirements):
    return ("Team memory holds each traveler's hard limits as confirmed from their original statements. This replaces any "
            "earlier reading; every agent uses it, and any REQUIREMENTS line you write must copy it exactly:\n"
            f"REQUIREMENTS: {json.dumps(requirements)}")


def run_initial(scenario, spec=None, max_transitions=10, run_prefix="initial", hooks=()):
    """Plan from scratch; returns plan, scoring, cost, final snapshot and a mid-run snapshot (at the Planner)."""
    spec = spec or load_team()
    mas = CheckpointableMAS(spec, hooks=hooks)
    mid = {}

    def on_transition(m, next_state, transitions):
        if next_state == "2" and "snap" not in mid:
            mid["snap"] = m.snapshot(next_state, transitions)

    with get_ledger().track(f"{run_prefix}:{scenario.scenario_id}", "initial_run") as cost:
        result = mas.run(mas.initial_state(), user_input=render_input(scenario), max_transitions=max_transitions,
                         on_transition=on_transition)
    plan = parse_plan(result.output, [t.name for t in scenario.travelers]) if result.completed else {}
    score = checker.check_plan(plan, scenario.travelers, checker.load_table(scenario.table_path))
    return {"run_id": f"{run_prefix}:{scenario.scenario_id}", "scenario_id": scenario.scenario_id, "kind": run_prefix,
            "completed": result.completed, "plan": plan, "valid": score["success"],
            "satisfaction": score["satisfaction"], "usd": cost["usd"], "tokens": cost["prompt"] + cost["completion"],
            "path": result.path, "snapshot": mas.snapshot(), "mid_snapshot": mid.get("snap"),
            "output": result.output}


def intervention_prefix(action, scenario, plan, change, evidence):
    quoted = "\n".join(f"- [Session {e['session']}] {e['speaker']}: \"{e['text']}\"" for e in evidence) or "- (none)"
    common = (f"A change was just reported (see the latest message). Retrieved original statements relevant to "
              f"the affected travelers:\n{quoted}\n\nCurrent plan:\n{render_plan(plan)}\n\n")
    if action == "retrieve_validate":
        return ("INTERVENTION (retrieve and validate): " + common +
                f"Re-validate the current plan against the updated flight table at {change.table_path} and every "
                "traveler's hard requirements. If every check passes, approve the plan unchanged; otherwise send it "
                "back for revision.")
    if action == "revise_validate":
        return ("INTERVENTION (revise and validate): " + common +
                f"The plan must be revised. Search the updated flight table at {change.table_path} for fresh candidates "
                "for the travelers affected by the change (and anyone who must fly with them); the Planner will then "
                "re-plan them, keeping other travelers' flights unless their requirements force a change.")
    if action == "existing_team":
        return ("New information has arrived (see the latest message). Update the booking accordingly; the current "
                f"flight table is at {change.table_path}.")
    raise ValueError(action)


def replay_key(change_id, action, rep, spec, label=""):
    return (f"{change_id}|{action}{label}|r{rep}|team={team_hash(spec)}|H={config.HORIZON_TRANSITIONS}|"
            f"{os.getenv('METAAGENT_MODEL', config.MODEL)}")


def summarize_context(mas, plan):
    """'summarized' worker context: each agent keeps only its role prompt and a lossy handoff summary."""
    summary = ("Summary of the earlier sessions (the original messages are not available): the team booked the "
               f"following plan, which passed verification at the time:\n{render_plan(plan)}")
    for llm in mas.llms.values():
        llm.messages = [llm.messages[0], {"role": "user", "content": summary}]


def role_scope_context(mas):
    """'role_scoped' worker context: each agent keeps its own instructions and replies but not other agents'
    broadcast outputs."""
    for llm in mas.llms.values():
        llm.messages = [m for m in llm.messages if not m["content"].startswith("Message from ")]


def run_action(store, scenario, initial_run, change, action, rep, spec=None, records=None, entry=None, label="",
               context="full", hooks=()):
    """Execute one checkpoint/change/action replicate in an isolated branch and score it.

    Ablation arguments: `entry` overrides the entry state per action (other teams), `label` is appended to the
    stored action name (e.g. "@summarized") so ablation rows never mix with the main bank, `context` selects
    the worker context after restore ("full", "summarized", "role_scoped")."""
    spec = spec or load_team()
    entry = entry or ENTRY_STATE
    names = [t.name for t in scenario.travelers]
    plan0 = initial_run["plan"]
    after = spec_after(scenario, change)
    table = checker.load_table(change.table_path)
    versions = {"team": team_hash(spec), "model": os.getenv("METAAGENT_MODEL", config.MODEL),
                "H": config.HORIZON_TRANSITIONS, "config": config.config_hash(), "context": context}
    row = {"key": replay_key(change.change_id, action, rep, spec, label), "change_id": change.change_id,
           "scenario_id": scenario.scenario_id, "action": action + label, "rep": rep, "versions": versions}
    if action == "continue":
        score = checker.check_plan(plan0, after, table)
        row.update(completed=True, plan=plan0, success=score["success"], satisfaction=score["satisfaction"],
                   plan_changed=False, usd=0.0, tokens=0, path=[], output="", trace=[])
        return row
    records = store.get_records(scenario.scenario_id) if records is None else records
    evidence = [] if action == "existing_team" else retrieve_evidence(
        store, scenario, affected_travelers(plan0, change), records)
    mas = CheckpointableMAS.restore(spec, initial_run["snapshot"], hooks=hooks)
    if context == "summarized":
        summarize_context(mas, plan0)
    elif context == "role_scoped":
        role_scope_context(mas)
    purpose = "ablation" if label else ("existing_team" if action == "existing_team" else "replay")
    with get_ledger().track(row["key"], purpose) as cost:
        mas.broadcast(change_message(change))
        if action != "existing_team":   # the existing team has no memory service, so it re-reads the conversation
            mas.broadcast(memory_message(memory_requirements(names, records, change)))
        result = mas.run(entry[action], prefix=intervention_prefix(action, scenario, plan0, change, evidence),
                         max_transitions=config.HORIZON_TRANSITIONS, single_search=True)
    plan = parse_plan(result.output, names) if result.completed else {}
    score = checker.check_plan(plan, after, table)
    row.update(completed=result.completed, plan=plan, success=score["success"], satisfaction=score["satisfaction"],
               plan_changed=bool(plan) and plan != plan0, usd=cost["usd"], tokens=cost["prompt"] + cost["completion"],
               path=result.path, output=result.output, trace=mas.trace[len(initial_run["snapshot"]["trace"]):])
    return row
