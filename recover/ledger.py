"""Cost ledger with a hard spending cap.

Every LLM call made through MetaAgent's LLM class is recorded (tokens, estimated USD, run tag, purpose).
`track(tag, purpose)` attributes calls made by the current thread to a run, so the replay bank can store the
recovery cost of each action, and acquisition and deployment costs stay in separate ledgers.
"""
import json
import threading
import time
from contextlib import contextmanager

from baseclass import LLM as llm_module

from recover import config


class BudgetExceeded(RuntimeError):
    pass


def estimate_usd(model, prompt_tokens, completion_tokens, cached_tokens=0):
    p_in, p_cached, p_out = config.PRICES.get(model, config.PRICES["gpt-4o"])
    fresh = max(prompt_tokens - cached_tokens, 0)
    return (fresh * p_in + cached_tokens * p_cached + completion_tokens * p_out) / 1e6


class Ledger:
    def __init__(self, path=config.LEDGER_PATH, cap_usd=config.BUDGET_CAP_USD):
        self.path = path
        self.cap_usd = cap_usd
        self._lock = threading.Lock()
        self._local = threading.local()
        self.spent_usd = 0.0
        if path.exists():
            with open(path) as f:
                self.spent_usd = sum(json.loads(line)["usd"] for line in f if line.strip())

    # -- attribution -------------------------------------------------------------------------------------
    @contextmanager
    def track(self, tag, purpose, cap_usd=None):
        """Attribute calls in this thread to `tag`; yields a dict accumulating tokens and USD for the block.
        Blocks nest: a call counts toward every enclosing block (attribution goes to the innermost tag).
        `cap_usd` also refuses calls once this block has spent that much (e.g. a branch's remaining budget);
        the call that crosses the cap still completes, so a block can overshoot by one call."""
        totals = {"prompt": 0, "completion": 0, "cached": 0, "usd": 0.0, "calls": 0}
        previous = getattr(self._local, "ctx", None)
        self._local.ctx = (tag, purpose, totals, cap_usd, previous)
        try:
            yield totals
        finally:
            self._local.ctx = previous

    # -- hooks --------------------------------------------------------------------------------------------
    def before_call(self, model):
        if self.spent_usd >= self.cap_usd:
            raise BudgetExceeded(f"Budget cap ${self.cap_usd:.2f} reached (spent ${self.spent_usd:.4f}).")
        ctx = getattr(self._local, "ctx", None)
        while ctx:
            if ctx[3] is not None and ctx[2]["usd"] >= ctx[3]:
                raise BudgetExceeded(f"{ctx[0]}: block cap ${ctx[3]:.4f} reached (spent ${ctx[2]['usd']:.4f}).")
            ctx = ctx[4]

    def after_call(self, model, usage):
        cached = getattr(getattr(usage, "prompt_tokens_details", None), "cached_tokens", 0) or 0
        usd = estimate_usd(model, usage.prompt_tokens, usage.completion_tokens, cached)
        ctx = getattr(self._local, "ctx", None)
        tag, purpose = ctx[:2] if ctx else ("untracked", "untracked")
        while ctx:
            totals = ctx[2]
            totals["prompt"] += usage.prompt_tokens
            totals["completion"] += usage.completion_tokens
            totals["cached"] += cached
            totals["usd"] += usd
            totals["calls"] += 1
            ctx = ctx[4]
        entry = {"t": time.time(), "model": model, "tag": tag, "purpose": purpose, "prompt": usage.prompt_tokens,
                 "completion": usage.completion_tokens, "cached": cached, "usd": usd}
        with self._lock:
            self.spent_usd += usd
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a") as f:
                f.write(json.dumps(entry) + "\n")

    def install(self):
        if self.before_call not in llm_module.PRE_CALL_HOOKS:
            llm_module.PRE_CALL_HOOKS.append(self.before_call)
            llm_module.USAGE_HOOKS.append(self.after_call)
        return self

    def uninstall(self):
        if self.before_call in llm_module.PRE_CALL_HOOKS:
            llm_module.PRE_CALL_HOOKS.remove(self.before_call)
            llm_module.USAGE_HOOKS.remove(self.after_call)

    def summary(self):
        by_purpose = {}
        if self.path.exists():
            with open(self.path) as f:
                for line in f:
                    e = json.loads(line)
                    s = by_purpose.setdefault(e["purpose"], {"usd": 0.0, "calls": 0, "tokens": 0})
                    s["usd"] += e["usd"]
                    s["calls"] += 1
                    s["tokens"] += e["prompt"] + e["completion"]
        return {"spent_usd": self.spent_usd, "cap_usd": self.cap_usd, "by_purpose": by_purpose}


_LEDGER = None


def get_ledger():
    global _LEDGER
    if _LEDGER is None:
        _LEDGER = Ledger().install()
    return _LEDGER
