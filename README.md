# COMS6975-Project

Learning what to remember and when to intervene in multi-agent systems. Built on a vendored copy of
[SaFo-Lab/MetaAgent](https://github.com/SaFo-Lab/MetaAgent) in `MetaAgent/` (see `MetaAgent/UPSTREAM.md` for the pinned commit and local changes).

## Setup

```bash
/Library/Frameworks/Python.framework/Versions/3.11/bin/python3.11 -m venv .venv   # any Python 3.10+
.venv/bin/pip install -r MetaAgent/requirements.txt pytest
cp .env.example .env    # then add OPENAI_API_KEY
```

## Running MetaAgent

Logs always go to `MetaAgent/workspace/`, whatever folder you run from:

```bash
cd MetaAgent
../.venv/bin/python cli.py show examples/travel/flight_team.json                  # inspect an FSM, no API calls
../.venv/bin/python cli.py run examples/travel/flight_team.json "..." --mock      # walk the FSM offline
../.venv/bin/python cli.py run examples/travel/flight_team.json "..."             # real LLM run
../.venv/bin/python cli.py generate "Build a multi-agent system that ..." -o my_mas.json
```

After a run: `workspace/running_log.log` is the state-by-state trace and `workspace/agent_messages.json`
is the full message history each agent saw.
