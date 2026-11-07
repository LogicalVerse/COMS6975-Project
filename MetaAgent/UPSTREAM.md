# Vendored copy of SaFo-Lab/MetaAgent

- Source: https://github.com/SaFo-Lab/MetaAgent
- Commit: 597469fc7d296d95da41196c0f5a663c6a77982e (cloned 2026-10-23)
- Paper: arXiv:2507.22606 (ICML 2025)

## Local changes

`baseclass/LLM.py`
- Model from `METAAGENT_MODEL` (upstream hardcoded gpt-4o); honours `OPENAI_BASE_URL`.
- Azure only when `AZURE_OPENAI_API_KEY` is set (upstream forced Azure for every worker agent).
- Separate prompt/completion token counters; `METAAGENT_MOCK=1` offline mode with scripted replies.
- `PRE_CALL_HOOKS` / `USAGE_HOOKS` (used by our cost ledger and spending cap); `max_retries` via `METAAGENT_MAX_RETRIES`.

`baseclass/MultiAgent.py`
- Transition tags parsed with a tolerant, case-insensitive regex (`<STATE_TRANS>:3`, `**3**`, `<State_TRANS>`).
- Every step and every re-prompt lists the valid transitions for the current state (upstream said only
  "use <STATE_TRANS>: <fill in states id>", so models often emitted their own state id and stalled).
- Code blocks are extracted verbatim: upstream deleted every "python" substring and truncated code at any
  `<STATE_TRANS>`, which caused syntax errors.
- Clearer code-tool prompt (`</execute>`, "runs after your reply"); final states ask for plain text, no code,
  because final states return the first reply without executing tools.
- Agent/state specs are deep-copied and system prompts built without mutating them (upstream appended the tool
  and transition text in place, so `reset()` or a second construction duplicated it).
- Logs go to `MetaAgent/workspace/` regardless of cwd (`METAAGENT_WORKSPACE` overrides).
- `max_turns_per_state` constructor argument (upstream hardcoded 4).

`tools/code_executor.py`
- `execute_code(..., env=None)`: optional environment for the subprocess (the study passes a scrubbed one, so agent
  code cannot read API keys or reach the evaluator/store modules).

Other
- `baseclass/MultiAgent.py`, `config.yaml`: removed API keys that were committed upstream.
- `requirements.txt`: added packages the code imports but upstream did not list.
- `pyproject.toml`: `pip install -e MetaAgent` makes `baseclass`, `tools`, `autodesign` importable anywhere.
- Added `cli.py`, `tests/test_multiagent.py` (offline), and `examples/travel/` team specs (hand-written).

Unchanged on purpose: FSM semantics (first matching transition wins, listeners receive the full reply,
recursive state execution), FSM generation, optimisation, and evolution code.
