"""Claude through the Claude Code CLI on a claude.ai subscription (Pro or Max): no API key, nothing billed per call.

Select it with PASS6_BACKEND=claude. The OpenAI backend stays the default and is unchanged.

Why the CLI: a claude.ai subscription has no API access. The only program that can use it is Claude Code itself, so each
model call here is one `claude -p` run.

How it plugs in: MetaAgent's LLM class (MetaAgent/baseclass/LLM.py) builds an OpenAI client and calls
client.chat.completions.create. That file is hashed in the sealed held-out manifests, so it is not edited. Instead,
install() points that module's OpenAI name at a small client that answers each call with `claude -p`. The team, the
reader and the paraphraser therefore need no other change, and the ledger hooks still see every call.

Each call:
  - runs in an empty working folder, with a minimal environment: no API keys reach the CLI, so it can only use the
    subscription login, and the agents cannot reach this repository;
  - passes --safe-mode (no CLAUDE.md, skills, plugins, hooks or MCP servers), --tools "" (no file, shell or web tools:
    the agents cannot read the hidden checker), --strict-mcp-config, --disable-slash-commands and
    --no-session-persistence (nothing is added to the user's Claude Code history);
  - sends the agent's own system prompt with --system-prompt, and the conversation so far as one user turn on stdin.
    The CLI takes a single prompt, so render() quotes earlier turns in order. This differs from the OpenAI chat
    format and is recorded in the design doc (section 11).

Differences from the OpenAI backend, all recorded in the design doc:
  - no temperature control (the CLI has no sampling flags), so replies are not deterministic;
  - JSON mode becomes an instruction in the system prompt;
  - the ledger records the CLI's list-price-equivalent cost. Nothing is billed per call on a subscription. The cap still
    bounds the run, and the numbers stay comparable with API runs. Subscription runs use their own ledger file, so
    they never count against the real-money budget.

Subscription limits: Pro has a usage limit per 5-hour window and a weekly one. When a limit is reached the CLI returns
an error; UsageLimit is raised, the runner stops the batch, and a rerun after the reset retries the errored rows.
If "extra usage" is turned on in claude.ai settings, calls past the limit are billed at API rates, and preflight()
cannot see that setting. Turn it off, or keep --max-usd at an amount you would pay.
"""
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from types import SimpleNamespace

TEAM_MODEL = os.getenv("PASS6_CLAUDE_MODEL", "claude-haiku-5-5")          # team, reader, paraphraser
SCHEMA_MODEL = os.getenv("PASS6_CLAUDE_SCHEMA_MODEL", "claude-opus-5-5")  # coordinator, prompt optimizer's proposer
TEAM_EFFORT = os.getenv("PASS6_CLAUDE_EFFORT", "low")
TIMEOUT = int(os.getenv("PASS6_CLAUDE_TIMEOUT", "600"))
RETRIES = 3
BACKOFF = (5, 20, 60)
ARGV_LIMIT = 100_000           # longer system prompts go through --system-prompt-file
ENV_KEEP = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TMPDIR", "SHELL", "CLAUDE_CONFIG_DIR")
JSON_NOTE = "\n\nReply with a single JSON object and nothing else."
LIMIT = re.compile(r"usage limit|hit your limit|limit reached|limit will reset|resets at|out of extra usage|"
                   r"credit balance|rate.?limit", re.IGNORECASE)
TRANSIENT = re.compile(r"overloaded|529|500|502|503|504|timed? ?out|ECONNRESET|network|socket", re.IGNORECASE)


class UsageLimit(RuntimeError):
    """The subscription's usage limit was reached; stop the batch and rerun after the reset."""


def backend():
    b = os.getenv("PASS6_BACKEND", "openai").strip().lower()
    if b not in ("openai", "claude"):
        raise SystemExit(f"PASS6_BACKEND must be openai or claude, not {b!r}")
    return b


def exe():
    path = os.getenv("PASS6_CLAUDE_EXE") or shutil.which("claude")
    if not path:
        raise SystemExit("the claude CLI was not found: install Claude Code and log in with your claude.ai account")
    return path


_workdir, _workdir_lock = None, threading.Lock()


def workdir():
    """One empty folder per process, outside the repository."""
    global _workdir
    with _workdir_lock:
        if _workdir is None:
            _workdir = tempfile.mkdtemp(prefix="pass6_claude_")
    return _workdir


def isolated_env():
    return {k: os.environ[k] for k in ENV_KEEP if k in os.environ}


def preflight():
    """Refuse unless the CLI is logged in with a claude.ai subscription. A Console login would bill the API."""
    p = subprocess.run([exe(), "auth", "status"], capture_output=True, text=True, timeout=60,
                       cwd=workdir(), env=isolated_env())
    try:
        status = json.loads(p.stdout)
    except json.JSONDecodeError:
        raise SystemExit("could not read `claude auth status`; run `claude` once and log in with your claude.ai account")
    if not status.get("loggedIn") or status.get("authMethod") != "claude.ai":
        raise SystemExit(f"the claude CLI must be logged in with a claude.ai subscription (found authMethod="
                         f"{status.get('authMethod')!r}); otherwise calls would be billed to an API account")
    return {"subscription": status.get("subscriptionType")}


def render(messages):
    """(system prompt, single user prompt) for an OpenAI-style message list."""
    system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
    turns = [m for m in messages if m["role"] != "system"]
    if not any(m["role"] == "assistant" for m in turns):
        return system, "\n\n".join(m["content"] for m in turns)
    parts = ["Our conversation so far is quoted below, oldest turn first. Write only your next reply, as the "
             "assistant, to the last user turn. Do not repeat the turn markers."]
    parts += [f'<turn role="{m["role"]}">\n{m["content"]}\n</turn>' for m in turns]
    return system, "\n\n".join(parts)


def usage_of(u):
    """A usage object with both the Anthropic fields (Pass6Ledger) and the OpenAI fields (MetaAgent's LLM.chat)."""
    inp, out = u.get("input_tokens", 0) or 0, u.get("output_tokens", 0) or 0
    read, write = u.get("cache_read_input_tokens", 0) or 0, u.get("cache_creation_input_tokens", 0) or 0
    prompt = inp + read + write
    return SimpleNamespace(input_tokens=inp, output_tokens=out, cache_read_input_tokens=read,
                           cache_creation_input_tokens=write, prompt_tokens=prompt, completion_tokens=out,
                           total_tokens=prompt + out, prompt_tokens_details=SimpleNamespace(cached_tokens=read))


def _command(system, model, effort, sysfile):
    cmd = [exe(), "-p", "--output-format", "json", "--model", model, "--safe-mode", "--tools", "",
           "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"]
    cmd += ["--system-prompt-file", sysfile] if sysfile else ["--system-prompt", system]
    if effort:
        cmd += ["--effort", effort]
    return cmd


def call(system, prompt, model, effort=None, timeout=TIMEOUT):
    """One `claude -p` run: {"text", "usage", "list_usd", "models", "seconds"}. Raises UsageLimit or RuntimeError."""
    sysfile = None
    if len(system) > ARGV_LIMIT:
        fd, sysfile = tempfile.mkstemp(suffix=".txt", dir=workdir())
        with os.fdopen(fd, "w") as f:
            f.write(system)
    try:
        last = ""
        for attempt in range(RETRIES + 1):
            start = time.time()
            try:
                p = subprocess.run(_command(system, model, effort, sysfile), input=prompt, capture_output=True,
                                   text=True, timeout=timeout, cwd=workdir(), env=isolated_env())
            except subprocess.TimeoutExpired:
                last = f"claude -p timed out after {timeout}s"
            else:
                try:
                    out = json.loads(p.stdout)
                except json.JSONDecodeError:
                    out = None
                text = (out or {}).get("result") or ""
                if out is not None and not out.get("is_error") and p.returncode == 0:
                    return {"text": text, "usage": usage_of(out.get("usage") or {}),
                            "list_usd": out.get("total_cost_usd"), "models": sorted(out.get("modelUsage") or {}),
                            "seconds": round(time.time() - start, 1)}
                last = (text or p.stdout[-400:] or p.stderr[-400:] or f"exit code {p.returncode}").strip()
                if LIMIT.search(last) or (out or {}).get("api_error_status") == 429:
                    raise UsageLimit(f"Claude subscription usage limit reached: {last[:300]}")
                if not TRANSIENT.search(last):
                    break
            if attempt < RETRIES:
                time.sleep(BACKOFF[min(attempt, len(BACKOFF) - 1)])
        raise RuntimeError(f"claude -p failed: {last[:300]}")
    finally:
        if sysfile:
            os.unlink(sysfile)


class _Completions:
    def __init__(self, effort):
        self.effort = effort

    def create(self, model, messages, temperature=None, response_format=None, **_):
        system, prompt = render(messages)
        if (response_format or {}).get("type") == "json_object":
            system += JSON_NOTE
        r = call(system, prompt, model, effort=self.effort)
        msg = SimpleNamespace(content=r["text"])
        return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=r["usage"], model=model)


class Client:
    """Stands in for openai.OpenAI inside MetaAgent's LLM class."""

    def __init__(self, effort=TEAM_EFFORT):
        self.chat = SimpleNamespace(completions=_Completions(effort))


def install(effort=TEAM_EFFORT):
    """Route every MetaAgent LLM call in this process through `claude -p`; mark ledger entries as subscription."""
    from baseclass import LLM as llm_module
    from recover.dyn import costs
    client = Client(effort)
    llm_module.OpenAI = lambda *a, **k: client
    costs.Pass6Ledger.billing = "subscription"
    return client


def make_ask(ledger, model=SCHEMA_MODEL, effort="high", max_tokens=32_000, timeout=1800):
    """ask(system, user) -> (text, meta) for the schema coordinator and the prompt optimizer, through the ledger.
    The CLI cannot cap output tokens, so max_tokens only feeds the ledger's worst-case check."""
    def ask(system, user):
        ledger.check_worst_case(model, len(system) + len(user), max_tokens)
        ledger.before_call(model)
        r = call(system, user, model, effort=effort, timeout=timeout)
        ledger.after_call(model, r["usage"])
        from recover.dyn import costs
        meta = {"model_requested": model, "model_served": ",".join(r["models"]), "backend": "claude-cli",
                "fallback": r["models"] != [model], "input_tokens": r["usage"].prompt_tokens,
                "output_tokens": r["usage"].output_tokens, "usd": round(costs.claude_usd(model, r["usage"]), 4),
                "billed": "subscription", "seconds": r["seconds"]}
        return r["text"], meta
    return ask
