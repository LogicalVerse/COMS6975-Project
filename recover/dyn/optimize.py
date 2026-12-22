"""Pass 6 equal-rounds prompt optimization (gate 2): the same optimizer, the same number of rounds and the same
development requests for the baseline and for our system, so neither gets more prompt engineering than the other.

Each round: show the proposer the system's failed development cases (conversation, the team's or reader's lines, the
plan and the hidden checker's failed checks, as text) and the current text of the system's editable slots; it returns
new text for ONE slot; code re-runs the development subset with it and keeps the edit only if valid first plans go up.

Editable slots: B (Fixed+) the generic team's "generic_who" and "read" (teams.SLOTS); E the reader's system prompt
("reader_system") and the specialized team's "specialized_who". Everything else (tools, catalogs, checker, FSM) is fixed.
Development only: the optimizer never sees final-side requests, and New parts are excluded (they stay zero-shot).
Accepted text goes to experiments/pass6/prompts_<system>.json, which run.py loads; freeze it before the final run.

The proposer is injected (`propose(prompt) -> text`); the default is Claude Fable 5.2 via coordinator.make_claude_ask
(paid, needs Anthropic credentials). `evaluate(slots) -> (valid_count, failures)` runs the team on the dev subset.
"""
import json

from recover.dyn import reader as R
from recover.dyn import teams as TM

SLOTS_OF = {"B": ("generic_who", "read"), "E0": ("generic_who", "read"), "E": ("reader_system", "specialized_who"),
            "D": ("reader_system", "specialized_who")}
ROUNDS = 3
MAX_FAILURES_SHOWN = 8
MAX_SLOT_CHARS = 2500

PROPOSER = """You improve the instructions of one component of a travel-booking agent team. Below are the current
texts of the parts you may edit and development cases where the team's first plan failed, with the checker's reasons.
Propose ONE edit that would fix a general cause of these failures (not a single case). Do not mention specific
travelers, cities, prices, row ids or dates; do not describe a dataset's columns or values (the team already sees its
menu). Keep the text under {limit} characters. Return ONLY a JSON object: {{"slot": "<one of {slots}>", "text":
"<the complete new text of that slot>", "why": "<one sentence>"}}"""


def default_slots(system):
    base = {**TM.SLOTS, "reader_system": R.SYSTEM}
    return {k: base[k] for k in SLOTS_OF[system]}


def describe_failures(rows, requests_by_id):
    """Failed development cases as text for the proposer (nothing from the final side)."""
    out = []
    for r in [x for x in rows if not x.get("valid")][:MAX_FAILURES_SHOWN]:
        req = requests_by_id.get(r["request_id"])
        if req is None:
            continue
        convo = "\n".join(f"  {e['speaker']}: {e['text']}" for e in req["events"])
        out.append(f"CASE {len(out) + 1} ({req['set']})\n{convo}\n  plan: {json.dumps(r.get('plan') or {})}\n"
                   f"  failed checks: {r.get('failed') or ['no plan']}\n"
                   + (f"  reading problems: {r.get('reading_detail')}\n" if r.get("reading_detail") else ""))
    return "\n".join(out)


def proposer_prompt(system, slots, failures):
    head = PROPOSER.format(limit=MAX_SLOT_CHARS, slots=list(SLOTS_OF[system]))
    cur = "\n\n".join(f"SLOT {k}:\n{v}" for k, v in slots.items())
    return f"{head}\n\n{cur}\n\nFAILED DEVELOPMENT CASES:\n{failures or '(none)'}"


def optimize(system, propose, evaluate, requests_by_id, rounds=ROUNDS):
    """Greedy equal-rounds loop. Returns {"accepted": slots, "history": [...]}"""
    if any(r["set"] == "new_parts" or "-new_parts-" in r["request_id"] for r in requests_by_id.values()):
        raise ValueError("New parts never enter optimization (they stay zero-shot)")
    slots = default_slots(system)
    best, rows = evaluate(slots)
    history = [{"round": 0, "valid": best, "edit": None}]
    for k in range(1, rounds + 1):
        raw = R.parse_json(propose(proposer_prompt(system, slots, describe_failures(rows, requests_by_id))))
        edit = raw if raw and raw.get("slot") in SLOTS_OF[system] and isinstance(raw.get("text"), str) \
            and 20 <= len(raw["text"]) <= MAX_SLOT_CHARS else None
        if edit is None:
            history.append({"round": k, "valid": None, "edit": None, "note": "no usable edit"})
            continue
        trial = {**slots, edit["slot"]: edit["text"]}
        score, trial_rows = evaluate(trial)
        kept = score > best
        history.append({"round": k, "valid": score, "edit": {"slot": edit["slot"], "why": edit.get("why")}, "kept": kept})
        if kept:
            slots, best, rows = trial, score, trial_rows
    changed = {k: v for k, v in slots.items() if v != default_slots(system)[k]}
    return {"system": system, "rounds": rounds, "accepted": changed, "final_valid": best, "history": history}


def main(argv=None):
    import argparse
    from concurrent.futures import ThreadPoolExecutor
    import os
    from recover.dyn import coordinator as CO
    from recover.dyn import run as RUN
    ap = argparse.ArgumentParser(description="Equal-rounds prompt optimization on development (paid).")
    ap.add_argument("system", choices=sorted(SLOTS_OF))
    ap.add_argument("--rounds", type=int, default=ROUNDS)
    ap.add_argument("--n", type=int, default=10, help="development requests per set (known, new_limits)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--max-usd", type=float, default=None)
    a = ap.parse_args(argv)
    ledger = RUN._ledger(a.max_usd)
    dev = RUN.load_requests("dev")
    reqs = [r for s in ("known", "new_limits") for r in dev[s][-a.n:]]     # the END of each dev list: runs use the start
    catalog = RUN.catalog_for(RUN.SYSTEMS[a.system][0])
    specialized = RUN.SYSTEMS[a.system][1]
    ask = R.openai_ask(os.environ["METAAGENT_MODEL"])

    def evaluate(slots):
        spec = TM.build_team(catalog, specialized, slots)
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            rows = list(pool.map(lambda r: RUN.run_one(a.system, catalog, spec, r, ledger, ask, None, slots), reqs))
        return sum(bool(r.get("valid")) for r in rows), rows
    claude = CO.make_claude_ask(ledger, max_tokens=8000)
    result = optimize(a.system, lambda p: claude("You edit agent instructions carefully.", p)[0], evaluate,
                      {r["request_id"]: r for r in reqs}, a.rounds)
    result.update(n_dev=len(reqs), spent_usd=round(ledger.spent_usd, 4))
    (RUN.OUT / f"prompts_{a.system}.json").write_text(json.dumps(result, indent=1))
    print(json.dumps({k: result[k] for k in ("system", "rounds", "final_valid", "history")}, indent=1))


if __name__ == "__main__":
    main()
