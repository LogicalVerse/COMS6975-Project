"""Thin MCP interface to the memory store (an integration surface, not part of the research contribution).

Agent clients can read structured memory with evidence pointers, fetch the exact original statements,
read the compact working state at a change, and append new evidence. Identity and project scoping come
from the caller's configuration, not from the model.

    python -m recover.memory.mcp_server        # stdio transport
"""
from mcp.server.mcpserver import MCPServer

from recover.memory.store import Store, events, insert

server = MCPServer("recover-memory", instructions="Shared memory for the travel-booking agent team. Records point "
                   "to original statements; fetch evidence before relying on a record's interpretation.")
_store = None


def store():
    global _store
    if _store is None:
        _store = Store()
    return _store


@server.tool()
def list_projects(split: str = "heldout") -> list[str]:
    """Project (scenario) ids in a split."""
    return [s.scenario_id for s in store().get_scenarios(split)]


@server.tool()
def get_memory(project_id: str, subject: str | None = None) -> list[dict]:
    """Structured memory records (kind, value, strength, limit, source_event_ids), optionally for one traveler."""
    rows = store().get_records(project_id)
    if subject:
        rows = [r for r in rows if (r["subject"] or "").lower() == subject.lower()]
    return [{k: r[k] for k in ("session", "subject", "speaker", "kind", "value", "strength", "limit_value",
                               "source_event_ids")} for r in rows]


@server.tool()
def get_evidence(project_id: str, event_ids: list[str]) -> list[dict]:
    """Exact original statements by event id."""
    return [{k: e[k] for k in ("event_id", "session", "speaker", "text")}
            for e in store().get_events(project_id, event_ids)]


@server.tool()
def get_plan(project_id: str) -> dict:
    """The current validated plan of a project."""
    run = store().get_run(f"initial:{project_id}")
    return {"plan": run["plan"] if run else None, "valid_when_made": bool(run and run["valid"])}


@server.tool()
def get_working_state(change_id: str) -> dict:
    """Compact working state (predicates) computed when a change arrived."""
    row = store().get_working_states().get(change_id)
    return row["predicates"] if row else {}


@server.tool()
def append_event(project_id: str, session: int, speaker: str, text: str) -> str:
    """Append a new original statement to a project's evidence history; returns its event id."""
    existing = store().get_events(project_id)
    event_id = f"e{max([int(e['event_id'][1:]) for e in existing] or [0]) + 1}"
    store()._write(lambda conn: conn.execute(insert(events).values(scenario_id=project_id, event_id=event_id,
                                                                   session=session, speaker=speaker, text=text)))
    return event_id


if __name__ == "__main__":
    server.run("stdio")
