"""The schema coordinator: Claude Fable 5.2 reads the data profile once per dataset and writes the task catalog.

It sees only the task description and the code-computed profile (profile.py): never the test requests, the hidden
checker or the reference catalog. Its catalog is checked by catalog.validate against the real data; any errors go back
to it, for at most MAX_REPAIRS repair rounds. Each attempt is one single-turn request (the previous catalog and the
errors are pasted into the new request), so no thinking blocks are replayed between calls.

  python -m recover.dyn.coordinator prompt                  # $0: write the exact prompt and an upper-bound cost
  python -m recover.dyn.coordinator reference               # $0: validate the hand-written catalog on the real data
  RECOVER_BUDGET_USD=<cap> python -m recover.dyn.coordinator build --max-usd <cap>      # PAID: one Fable build

`build` needs the anthropic package, Anthropic credentials (`ant auth login` or ANTHROPIC_API_KEY), an explicit
RECOVER_BUDGET_USD for the pass-6 ledger (data/pass6/ledger.jsonl) and an explicit --max-usd for this build.

With PASS6_BACKEND=claude, `build` instead runs through the Claude Code CLI on a claude.ai subscription
(claude_cli.py). The model is claude-opus-5-5 by default (PASS6_CLAUDE_SCHEMA_MODEL), because Fable 5.2 is not part of
a Pro plan. It needs only --max-usd, a cap on the list-price equivalent, and uses data/pass6/ledger_subscription.jsonl.
  PASS6_BACKEND=claude python -m recover.dyn.coordinator build --max-usd 2
"""
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path

from recover import config
from recover.dyn import catalog as C
from recover.dyn import claude_cli as CLI
from recover.dyn import costs
from recover.dyn import profile as PR

MODEL = os.getenv("RECOVER_SCHEMA_MODEL", "claude-fable-5-2")
EFFORT = os.getenv("RECOVER_SCHEMA_EFFORT", "high")
MAX_TOKENS = 32_000
MAX_REPAIRS = 2
OUT = config.ROOT / "experiments" / "pass6"

# Fixed before the new tables were considered, and kept generic: it must not hint at any table, column or part, or the
# held-out parts stop being unseen (tests/test_dyn.py checks this).
TASK = ("A team of agents books trips for small groups of travelers (usually two). Each traveler describes, in their "
        "own words, what the group needs and the limits that matter to them. The team searches the tables below, picks "
        "rows that satisfy every traveler's hard limits, and must not book anything nobody asked for.")

SYSTEM = """You are the schema coordinator for a booking system. You get a description of the task and a profile of
a dataset: for each table, its columns with statistics computed by code over the data, and a few sample rows. Write
the task catalog: the vocabulary a cheaper model will use to turn each traveler's words into checkable constraints,
and that the team's tools will execute. Everything in it must be supported by the data.

Return ONE JSON object and nothing else:
{"parts": [{
   "name": lowercase identifier for something that can be booked or chosen,
   "table": the table it is chosen from,
   "label": short description for the team,
   "phrases": words travelers use when they want it (and none of these when they do not),
   "per": "traveler" (each traveler gets their own row) or "group" (one shared row),
   "count": rows to choose (integer 1-5),
   "scope": [{"column": ..., "binds": "origin" | "destination" | "date"}]  columns that tie a row to the trip,
   "cost": {"column": ..., "parser": ..., "unit": ..., "basis": ...} or null if the data has no price,
   "attributes": [{"name": ..., "column": ..., "parser": ..., "type": ..., "ops": [...],
                   "values": [...] (required for type "set"; for "str" only when the values form a closed list),
                   "unit": ... or null, "meaning": what the value means, "phrases": how travelers express limits on it}]}],
 "notes": ["anything a traveler might ask that this data cannot express"]}

Parsers (the only ones that exist; give parameters as an object, e.g. {"name": "list", "sep": ","}):
  number -> num (strips $, thousands commas and a trailing unit)    time_hhmm -> time (minutes after midnight)
  duration_minutes -> duration ("1 day 2 hours", "3 hours 5 mins")   date -> date (YYYY-MM-DD)
  text, category -> str        list {sep} -> set        prefixed_list {sep, prefix} -> set (strips e.g. "No ")
Comparisons by type:
  num, duration: at_most, at_least, equals      time: at_most (by/before), at_least (after)
  date: at_most, at_least, equals               str: equals, one_of, not_one_of, contains, not_contains
  set: includes (has all), excludes (has none), includes_any
Cost basis, one traveler's share of a chosen row: per_traveler (their own row), per_person (the price is already per
person), shared_per_night (price x nights / travelers), shared_total (price / travelers), none.

Code will check that every table and column exists, that each parser reads at least 95% of the column's non-missing
values, that listed values occur in the data and cover at least 90% of it, and that every comparison runs. Use the
statistics, not guesses, for units and value lists. Think about what each value means to a traveler, which direction
of comparison expresses the limits they would state, and what a missing value means."""


def profile_text(profile):
    """The profile as compact JSON (sample rows included); the model reads this and nothing else about the data."""
    return json.dumps(profile, separators=(",", ":"), default=str)


def first_prompt(profile, task=TASK):
    return f"Task:\n{task}\n\nDataset profile (JSON):\n{profile_text(profile)}\n\nWrite the catalog."


def repair_prompt(profile, previous, errors, task=TASK):
    return (first_prompt(profile, task) + "\n\nYour previous catalog:\n" + previous.strip() +
            "\n\nThe checker found these problems. Return the full corrected catalog, as one JSON object:\n- " +
            "\n- ".join(errors))


def parse_json(reply):
    """The JSON object in a reply (fenced or bare). Returns (object, None) or (None, error message for the model)."""
    text = re.sub(r"^```(?:json)?|```$", "", (reply or "").strip(), flags=re.MULTILINE).strip()
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None, "the reply contained no JSON object"
    try:
        return json.loads(text[start:end + 1]), None
    except json.JSONDecodeError as e:
        return None, f"the reply was not valid JSON: {e}"


def build(profile, frames, ask, task=TASK, max_repairs=MAX_REPAIRS):
    """Ask for a catalog, validate it on the data, and repair up to `max_repairs` times.

    `ask(system, user) -> (text, meta)` makes one model call (canned in tests). Returns a record with the final
    catalog, whether it validated, and every attempt's errors, warnings and metadata."""
    attempts, catalog, previous = [], None, None
    for k in range(max_repairs + 1):
        user = first_prompt(profile, task) if k == 0 else repair_prompt(profile, previous, errors, task)
        reply, meta = ask(SYSTEM, user)
        catalog, perr = parse_json(reply)
        errors, warnings = ([perr], []) if perr else C.validate(catalog, profile, frames)
        attempts.append({"round": k, "errors": errors, "warnings": warnings, "meta": meta,
                         "prompt_sha": hashlib.sha256(user.encode()).hexdigest()[:16]})
        if not errors:
            return {"catalog": catalog, "valid": True, "rounds": k + 1, "attempts": attempts}
        previous = reply
    return {"catalog": catalog, "valid": False, "rounds": max_repairs + 1, "attempts": attempts}


def make_claude_ask(ledger, model=MODEL, effort=EFFORT, max_tokens=MAX_TOKENS, fallback=True):
    """One streamed Messages call per attempt, through the pass-6 ledger.

    Server-side refusal fallback is on (Claude API guidance for Fable 5.2); the model that actually served the reply
    and any fallback are recorded in the attempt metadata, so a catalog written by another model is visible.
    Untested against the live SDK: check one call before relying on it."""
    import anthropic        # not in requirements-lock.txt yet: `pip install anthropic` before a paid run
    client = anthropic.Anthropic()

    def ask(system, user):
        ledger.check_worst_case(model, len(system) + len(user), max_tokens)
        ledger.before_call(model)
        kwargs = {"model": model, "max_tokens": max_tokens, "system": system, "output_config": {"effort": effort},
                  "messages": [{"role": "user", "content": user}]}
        if fallback:
            kwargs.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
        start = time.time()
        with client.beta.messages.stream(**kwargs) as stream:
            resp = stream.get_final_message()
        ledger.after_call(model, resp.usage)
        iterations = getattr(resp.usage, "iterations", None) or []
        meta = {"model_requested": model, "model_served": resp.model, "stop_reason": resp.stop_reason,
                "fallback": any(getattr(e, "type", "") == "fallback_message" for e in iterations),
                "input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens,
                "usd": round(costs.claude_usd(model, resp.usage), 4), "seconds": round(time.time() - start, 1),
                "request_id": getattr(resp, "_request_id", None)}
        if resp.stop_reason == "refusal":
            raise RuntimeError(f"the schema coordinator declined: {getattr(resp, 'stop_details', None)}")
        return "".join(b.text for b in resp.content if b.type == "text"), meta
    return ask


def schema_model():
    """The coordinator's model under the selected backend."""
    return CLI.SCHEMA_MODEL if CLI.backend() == "claude" else MODEL


def make_ask(ledger, effort=EFFORT, max_tokens=MAX_TOKENS):
    """The coordinator's ask under the selected backend: the Claude API (default) or the Claude Code CLI."""
    if CLI.backend() == "claude":
        return CLI.make_ask(ledger, model=CLI.SCHEMA_MODEL, effort=effort, max_tokens=max_tokens)
    return make_claude_ask(ledger, effort=effort, max_tokens=max_tokens)


def estimate(profile, model=MODEL, max_tokens=MAX_TOKENS):
    """Upper-bound cost of one build: first prompt plus two repairs, each at max_tokens of output."""
    chars = len(SYSTEM) + len(first_prompt(profile))
    catalog_chars = len(json.dumps(C.reference(), separators=(",", ":")))
    p_in, _, _, p_out = costs.CLAUDE_PRICES[model]
    expected_out = catalog_chars / costs.CHARS_PER_TOKEN + 8_000          # catalog plus an assumed 8K thinking tokens
    expected = (chars / costs.CHARS_PER_TOKEN * p_in + expected_out * p_out) / 1e6
    worst_one = costs.worst_case_usd(model, chars + catalog_chars, max_tokens)
    return {"model": model, "prompt_chars": chars, "prompt_tokens_upper": int(chars / costs.CHARS_PER_TOKEN),
            "expected_first_call_usd": round(expected, 3), "worst_case_per_call_usd": round(worst_one, 3),
            "worst_case_build_usd": round(worst_one * (MAX_REPAIRS + 1), 3)}


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:16]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["prompt", "reference", "build"])
    ap.add_argument("--max-usd", type=float, help="hard cap for this build (required for build)")
    ap.add_argument("--max-rows", type=int, default=PR.MAX_ROWS)
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    profile, frames = PR.profile_dataset(max_rows=args.max_rows)
    (OUT / "profile.json").write_text(json.dumps(profile, indent=1, default=str))
    if args.cmd == "prompt":
        (OUT / "coordinator_prompt.txt").write_text("SYSTEM:\n" + SYSTEM + "\n\nUSER:\n" + first_prompt(profile))
        est = estimate(profile)
        (OUT / "coordinator_estimate.json").write_text(json.dumps(est, indent=1))
        print(json.dumps(est, indent=1))
        return
    if args.cmd == "reference":
        ref = C.reference()
        errors, warnings = C.validate(ref, profile, frames)
        out = {"valid": not errors, "errors": errors, "warnings": warnings, "self_agreement": C.agreement(ref, ref),
               "profile_sha": _sha(profile)}
        (OUT / "reference_check.json").write_text(json.dumps(out, indent=1))
        print(json.dumps({k: out[k] for k in ("valid", "errors", "warnings")}, indent=1))
        return
    if CLI.backend() == "claude":
        if args.max_usd is None:
            raise SystemExit("pass --max-usd: under PASS6_BACKEND=claude it caps the build's list-price equivalent.")
        CLI.preflight()
        costs.Pass6Ledger.billing = "subscription"
        ledger = costs.install(config.DATA_DIR / "pass6" / "ledger_subscription.jsonl", cap_usd=args.max_usd)
    else:
        if args.max_usd is None or "RECOVER_BUDGET_USD" not in os.environ:
            raise SystemExit("build is a paid call: set RECOVER_BUDGET_USD and pass --max-usd explicitly.")
        ledger = costs.install(cap_usd=float(os.environ["RECOVER_BUDGET_USD"]))
    with ledger.track("catalog:build", "schema_coordinator", cap_usd=args.max_usd) as spent:
        record = build(profile, frames, make_ask(ledger))
    record.update(usd=round(spent["usd"], 4), calls=spent["calls"], model=schema_model(), effort=EFFORT,
                  backend=CLI.backend(), billing=ledger.billing,
                  profile_sha=_sha(profile), system_sha=_sha(SYSTEM), date=time.strftime("%Y-%m-%d"),
                  agreement=C.agreement(record["catalog"]) if isinstance(record["catalog"], dict) else None)
    (OUT / "catalog_generated.json").write_text(json.dumps(record, indent=1, default=str))
    print(json.dumps({k: record[k] for k in ("valid", "rounds", "usd", "agreement")}, indent=1, default=str))


if __name__ == "__main__":
    main()
