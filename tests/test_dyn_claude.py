"""Offline tests for the claude-cli backend (recover/dyn/claude_cli.py). A fake `claude` program stands in for the CLI,
so no test touches the network or the user's subscription."""
import json
import os
import stat
import sys
import textwrap

import pytest

from recover.dyn import claude_cli as CLI
from recover.dyn import costs

FAKE = textwrap.dedent('''\
    #!{python}
    import json, os, sys
    here = os.path.dirname(os.path.abspath(__file__))
    if sys.argv[1:3] == ["auth", "status"]:
        print(open(os.path.join(here, "auth.json")).read())
        sys.exit(0)
    prompt = sys.stdin.read()
    args = sys.argv[1:]
    model = args[args.index("--model") + 1]
    json.dump({{"argv": args, "prompt": prompt, "cwd": os.getcwd(), "cwd_files": os.listdir("."),
               "env": sorted(os.environ)}}, open(os.path.join(here, "last.json"), "w"))
    if "TRIGGER_LIMIT" in prompt:
        print(json.dumps({{"type": "result", "is_error": True, "result": "Claude AI usage limit reached|1767000000"}}))
        sys.exit(1)
    if "TRIGGER_BAD" in prompt:
        print(json.dumps({{"type": "result", "is_error": True, "result": "invalid model name"}}))
        sys.exit(1)
    reply = '{{"ok": true}}' if "JSON object" in " ".join(args) else "reply to: " + prompt[-40:]
    print(json.dumps({{"type": "result", "subtype": "success", "is_error": False, "result": reply,
                      "total_cost_usd": 0.0001, "modelUsage": {{model: {{}}}},
                      "usage": {{"input_tokens": 1000, "output_tokens": 200, "cache_read_input_tokens": 500,
                                "cache_creation_input_tokens": 0}}}}))
''')


@pytest.fixture
def fake(tmp_path, monkeypatch):
    exe = tmp_path / "claude"
    exe.write_text(FAKE.format(python=sys.executable))
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    (tmp_path / "auth.json").write_text(json.dumps({"loggedIn": True, "authMethod": "claude.ai",
                                                     "subscriptionType": "pro"}))
    monkeypatch.setenv("PASS6_CLAUDE_EXE", str(exe))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-reach-the-cli")
    monkeypatch.setenv("OPENAI_API_KEY", "should-not-reach-the-cli")
    monkeypatch.setattr(CLI, "_workdir", None)

    def last():
        return json.loads((tmp_path / "last.json").read_text())
    return tmp_path, last


def test_backend_default_and_choice(monkeypatch):
    monkeypatch.delenv("PASS6_BACKEND", raising=False)
    assert CLI.backend() == "openai"
    monkeypatch.setenv("PASS6_BACKEND", "Claude")
    assert CLI.backend() == "claude"
    monkeypatch.setenv("PASS6_BACKEND", "gemini")
    with pytest.raises(SystemExit):
        CLI.backend()


def test_render_single_and_multi_turn():
    system, prompt = CLI.render([{"role": "system", "content": "S"}, {"role": "user", "content": "hello"}])
    assert (system, prompt) == ("S", "hello")
    _, prompt = CLI.render([{"role": "system", "content": "S"}, {"role": "user", "content": "a"},
                            {"role": "user", "content": "[INFO] tool"}])
    assert prompt == "a\n\n[INFO] tool"          # consecutive user turns (tool messages) without a reply yet
    _, prompt = CLI.render([{"role": "system", "content": "S"}, {"role": "user", "content": "first"},
                            {"role": "assistant", "content": "answer"}, {"role": "user", "content": "second"}])
    assert prompt.index("first") < prompt.index("answer") < prompt.index("second")
    assert '<turn role="assistant">\nanswer\n</turn>' in prompt and prompt.rstrip().endswith("</turn>")


def test_call_is_isolated(fake):
    tmp, last = fake
    r = CLI.call("SYS", "the prompt", "claude-haiku-5-5", effort="low")
    seen = last()
    a = seen["argv"]
    for flag in ("-p", "--safe-mode", "--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in a
    assert a[a.index("--tools") + 1] == ""                     # no file, shell or web tools
    assert a[a.index("--system-prompt") + 1] == "SYS" and a[a.index("--effort") + 1] == "low"
    assert seen["prompt"] == "the prompt"                      # prompt goes on stdin, not argv
    assert "ANTHROPIC_API_KEY" not in seen["env"] and "OPENAI_API_KEY" not in seen["env"]
    assert not any(k.startswith("CLAUDE_CODE") or k == "CLAUDECODE" for k in seen["env"])
    assert seen["cwd_files"] == [] and "COMS6975" not in seen["cwd"]
    assert r["text"].startswith("reply to:") and r["models"] == ["claude-haiku-5-5"]
    u = r["usage"]
    assert (u.input_tokens, u.cache_read_input_tokens, u.prompt_tokens, u.completion_tokens, u.total_tokens) == \
        (1000, 500, 1500, 200, 1700)


def test_long_system_prompt_goes_through_a_file(fake, monkeypatch):
    tmp, last = fake
    monkeypatch.setattr(CLI, "ARGV_LIMIT", 10)
    CLI.call("S" * 50, "p", "claude-haiku-5-5")
    a = last()["argv"]
    assert "--system-prompt-file" in a and "--system-prompt" not in a
    assert not os.path.exists(a[a.index("--system-prompt-file") + 1])     # removed after the call


def test_usage_limit_is_fatal_and_matches_runner(fake):
    from recover.dyn import run as RUN
    with pytest.raises(CLI.UsageLimit) as e:
        CLI.call("S", "TRIGGER_LIMIT", "claude-haiku-5-5")
    assert RUN.FATAL.search(f"{type(e.value).__name__}: {e.value}")


def test_non_transient_error_is_not_retried(fake, monkeypatch):
    slept = []
    monkeypatch.setattr(CLI.time, "sleep", slept.append)
    with pytest.raises(RuntimeError, match="invalid model name"):
        CLI.call("S", "TRIGGER_BAD", "claude-haiku-5-5")
    assert slept == []


def test_preflight_refuses_api_login(fake):
    tmp, _ = fake
    assert CLI.preflight() == {"subscription": "pro"}
    (tmp / "auth.json").write_text(json.dumps({"loggedIn": True, "authMethod": "console"}))
    with pytest.raises(SystemExit, match="claude.ai subscription"):
        CLI.preflight()


def test_install_routes_metaagent_llm_and_ledger(fake, tmp_path, monkeypatch):
    _, last = fake
    from baseclass import LLM as llm_module
    monkeypatch.delenv("METAAGENT_MOCK", raising=False)
    monkeypatch.setenv("METAAGENT_MODEL", "claude-haiku-5-5")
    monkeypatch.setattr(llm_module, "OpenAI", llm_module.OpenAI)          # restored after the test
    monkeypatch.setattr(costs.Pass6Ledger, "billing", "api")
    CLI.install(effort="low")
    ledger = costs.Pass6Ledger(tmp_path / "ledger.jsonl", 1.0).install()
    try:
        llm = llm_module.LLM(system_prompt="SYS")
        assert llm.chat("first") .startswith("reply to:")
        llm.chat("second")
        out = llm.chat("third", response_format={"type": "json_object"})
    finally:
        ledger.uninstall()
    assert json.loads(out) == {"ok": True}
    seen = last()
    assert seen["argv"][seen["argv"].index("--system-prompt") + 1] == "SYS" + CLI.JSON_NOTE
    assert seen["prompt"].index("first") < seen["prompt"].index("second") < seen["prompt"].index("third")
    entries = [json.loads(x) for x in (tmp_path / "ledger.jsonl").read_text().splitlines()]
    assert len(entries) == 3 and all(e["billing"] == "subscription" and e["model"] == "claude-haiku-5-5" for e in entries)
    assert entries[0]["usd"] == pytest.approx((1000 * 0.10 + 500 * 0.10 + 200 * 0.50) / 1e6)
    assert llm.prompt_tokens == 3 * 1500 and llm.completion_tokens == 3 * 200


def test_coordinator_make_ask_uses_cli(fake, tmp_path, monkeypatch):
    from recover.dyn import coordinator as CO
    monkeypatch.setenv("PASS6_BACKEND", "claude")
    ledger = costs.Pass6Ledger(tmp_path / "ledger.jsonl", 5.0)
    text, meta = CO.make_ask(ledger, max_tokens=8000)("SYS", "write the catalog")
    assert text.startswith("reply to:") and meta["backend"] == "claude-cli"
    assert meta["model_requested"] == CLI.SCHEMA_MODEL and not meta["fallback"]
    assert CO.schema_model() == CLI.SCHEMA_MODEL
    with pytest.raises(costs.BudgetExceeded):          # the worst-case check still guards the call
        CO.make_ask(costs.Pass6Ledger(tmp_path / "l2.jsonl", 0.01), max_tokens=32_000)("SYS", "x")


def test_runner_ledger_under_claude_backend(fake, monkeypatch, tmp_path):
    from baseclass import LLM as llm_module
    from recover import ledger as base
    from recover.dyn import run as RUN
    from recover.dyn import world as W
    monkeypatch.setenv("PASS6_BACKEND", "claude")
    monkeypatch.delenv("METAAGENT_MOCK", raising=False)
    monkeypatch.setenv("METAAGENT_MODEL", "gpt-4o-mini")        # as .env sets it: the claude backend overrides it
    monkeypatch.delenv("RECOVER_BUDGET_USD", raising=False)
    monkeypatch.setattr(llm_module, "OpenAI", llm_module.OpenAI)
    monkeypatch.setattr(costs.Pass6Ledger, "billing", "api")
    monkeypatch.setattr(base, "_LEDGER", None)
    monkeypatch.setattr(W, "CACHE", tmp_path)
    with pytest.raises(SystemExit, match="--max-usd"):
        RUN._ledger(None)
    ledger = RUN._ledger(0.5)
    try:
        assert ledger.cap_usd == 0.5 and ledger.path == tmp_path / "ledger_subscription.jsonl"
        assert os.environ["METAAGENT_MODEL"] == CLI.TEAM_MODEL and ledger.billing == "subscription"
    finally:
        ledger.uninstall()


def test_label_never_mixes_models(tmp_path):
    from recover.dyn import run as RUN
    path = tmp_path / "x.jsonl"
    path.write_text(json.dumps({"request_id": "r1", "status": "ok"}) + "\n" +
                    json.dumps({"request_id": "r2", "status": "error", "model": "claude-haiku-5-5"}) + "\n")
    RUN._same_model(path, "gpt-4o-mini")                 # rows without a model are the OpenAI default
    with pytest.raises(SystemExit, match="another --label"):
        RUN._same_model(path, "claude-haiku-5-5")
