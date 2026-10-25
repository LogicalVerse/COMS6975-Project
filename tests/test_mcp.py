import asyncio
import json

from mcp import Client

from recover.memory import mcp_server
from recover.memory.store import Store
from recover.tasks.spec import Scenario, Traveler


def test_mcp_memory_tools_in_process():
    store = Store()
    s = Scenario("p1", "t1", "heldout", "A->B", "A", "B", "2022-03-01", "t1-x", "deadline", "strict",
                 [Traveler("Maya", 500, True, 500, "09:00", True, "09:00")],
                 [{"event_id": "e1", "session": 1, "speaker": "Maya", "text": "I must land by 09:00.",
                   "about": ["Maya"], "facts": []}], "/dev/null")
    store.put_scenario(s)
    store.put_records("p1", 1, [{"subject": "Maya", "speaker": "Maya", "kind": "arrival_deadline", "value": "09:00",
                                 "strength": "mandatory", "limit_value": None, "source_event_ids": ["e1"],
                                 "version": 1, "status": "confirmed"}])
    mcp_server._store = store

    async def go():
        async with Client(mcp_server.server) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            mem = await client.call_tool("get_memory", {"project_id": "p1"})
            ev = await client.call_tool("get_evidence", {"project_id": "p1", "event_ids": ["e1"]})
            new = await client.call_tool("append_event", {"project_id": "p1", "session": 3, "speaker": "Maya",
                                                           "text": "Update: I must now land by 08:00."})
            return names, mem, ev, new

    names, mem, ev, new = asyncio.run(go())
    assert {"get_memory", "get_evidence", "get_working_state", "append_event"} <= names
    text = lambda r: json.dumps([c.text for c in r.content])
    assert "mandatory" in text(mem) and "I must land by 09:00." in text(ev) and "e2" in text(new)
    assert [e["event_id"] for e in store.get_events("p1")] == ["e1", "e2"]
