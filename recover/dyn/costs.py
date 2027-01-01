"""Pass-6 ledger: the shared spend ledger, plus Claude prices and a worst-case check before expensive calls.

recover/ledger.py and recover/config.py are hashed by the frozen pass-3 and pass-4 manifests (recover/heldout.py,
recover/multi/run.py), so neither is edited. This subclass prices Claude calls itself and leaves every OpenAI call to
the base class, so one ledger file and one hard cap cover both providers.

Claude prices: the Claude API reference bundled with Claude Code (price table cached 2026-11-03). Re-verify the
model's status and price before any paid run, as CLAUDE.md requires.
"""
from pathlib import Path

from recover import config
from recover import ledger as base
from recover.ledger import BudgetExceeded, Ledger

# USD per 1M tokens: input, cache read, cache write (1.25 x input, 5-minute cache), output.
CLAUDE_PRICES = {
    "claude-fable-5-2": (8.00, 0.20, 10.00, 40.00),
    "claude-opus-5-5": (4.00, 0.20, 5.00, 20.00),
    "claude-sonnet-5-5": (2.00, 0.10, 2.50, 10.00),
    "claude-haiku-5-5": (0.10, 0.10, 0.125, 0.50),   # cache-read price not listed: charged at the input rate (upper bound)
}
CHARS_PER_TOKEN = 3.0          # deliberately low, so prompt-size estimates err high


def claude_usd(model, usage):
    p_in, p_read, p_write, p_out = CLAUDE_PRICES[model]
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    return (usage.input_tokens * p_in + read * p_read + write * p_write + usage.output_tokens * p_out) / 1e6


def worst_case_usd(model, prompt_chars, max_tokens):
    p_in, _, _, p_out = CLAUDE_PRICES[model]
    return (prompt_chars / CHARS_PER_TOKEN * p_in + max_tokens * p_out) / 1e6


class Pass6Ledger(Ledger):
    """Records Claude calls at Claude prices (always at the requested model's price, which bounds a server-side
    fallback to a cheaper model from above); OpenAI calls go through the base class unchanged.

    billing is "api" (each call is charged) or "subscription" (claude_cli.install sets it: calls run on a claude.ai
    plan, and "usd" is the list-price equivalent, not a charge)."""

    billing = "api"

    def check_worst_case(self, model, prompt_chars, max_tokens):
        """Refuse a call whose worst case (full prompt, max_tokens of output) could cross the cap."""
        worst = worst_case_usd(model, prompt_chars, max_tokens)
        if self.spent_usd + worst > self.cap_usd:
            raise BudgetExceeded(f"{model}: worst case ${worst:.2f} would pass the cap ${self.cap_usd:.2f} "
                                 f"(spent ${self.spent_usd:.4f}).")
        ctx = getattr(self._local, "ctx", None)
        while ctx:
            if ctx[3] is not None and ctx[2]["usd"] + worst > ctx[3]:
                raise BudgetExceeded(f"{ctx[0]}: worst case ${worst:.2f} would pass the block cap ${ctx[3]:.2f}.")
            ctx = ctx[4]
        return worst

    def after_call(self, model, usage):
        if model not in CLAUDE_PRICES:
            return super().after_call(model, usage)
        import json
        import time
        read = getattr(usage, "cache_read_input_tokens", 0) or 0
        write = getattr(usage, "cache_creation_input_tokens", 0) or 0
        prompt = usage.input_tokens + read + write
        usd = claude_usd(model, usage)
        ctx = getattr(self._local, "ctx", None)
        tag, purpose = ctx[:2] if ctx else ("untracked", "untracked")
        while ctx:   # same accumulation as Ledger.after_call
            totals = ctx[2]
            totals["prompt"] += prompt
            totals["completion"] += usage.output_tokens
            totals["cached"] += read
            totals["usd"] += usd
            totals["calls"] += 1
            ctx = ctx[4]
        entry = {"t": time.time(), "model": model, "tag": tag, "purpose": purpose, "prompt": prompt,
                 "completion": usage.output_tokens, "cached": read, "usd": usd, "billing": self.billing}
        with self._lock:
            self.spent_usd += usd
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a") as f:
                f.write(json.dumps(entry) + "\n")


def install(path=None, cap_usd=None):
    """Make the pass-6 ledger the process-wide ledger (before anything calls recover.ledger.get_ledger)."""
    if base._LEDGER is not None:
        if isinstance(base._LEDGER, Pass6Ledger):
            return base._LEDGER
        raise RuntimeError("a non-pass-6 ledger is already installed; install the pass-6 ledger first")
    path = Path(path) if path else config.DATA_DIR / "pass6" / "ledger.jsonl"
    base._LEDGER = Pass6Ledger(path, config.BUDGET_CAP_USD if cap_usd is None else cap_usd).install()
    return base._LEDGER
