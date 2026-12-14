"""Frozen baseline definitions and the error model. Hashed into experiments/sem/frozen_baselines.json before any model
output is read; editing this file after that invalidates the freeze.

1. Error model (SENSITIVITY MAP ONLY, never evidence of headroom). A simulated reader turns the hidden spec into
   extracted requirement records. Errors are split by whether B5's cue-based expander can represent them:
     in-set  : hedge guess (strength of a hedged statement), flexible role swap (preferred value read as the hard
               limit or the reverse), stale value (the pre-revision number)
     out-set : strength flip on an unhedged statement, dropped requirement (often a relayed one), wrong value,
               wrong budget scope, wrong traveler
   k sampled readers share an error with probability `rho` (systematic model error), else draw independently.
2. B5 ambiguity expander: deterministic, from text cues in each requirement's source messages only.
3. Slot vocabularies: B2 = the pass-4 trip vocabulary; B4 = every public catalog kind (held-out supported kinds
   included), but not kinds over attributes introduced only on the final side.
"""
import copy
import itertools
import random
import re

from recover.sem.domain import KINDS, NEW_ATTR_KINDS

IN_SET = ("hedge_guess", "role_swap", "stale_value")
OUT_SET = ("strength_flip", "drop", "value_noise", "scope_error", "who_swap")
B2_VOCAB = {"arrive_by", "total_budget", "house_rule", "cuisine_avoid"}      # pass-4 trip: deadline, budget, pet, avoid
B4_SLOTS = set(KINDS) - set(NEW_ATTR_KINDS)
HEDGE_RE = re.compile(r"\b(I'd rather|I'd prefer|would rather|prefer to)\b", re.IGNORECASE)
FLEX_RE = re.compile(r"\b(ideally|target is|worst case|would still work|acceptable)\b", re.IGNORECASE)
REVISE_RE = re.compile(r"\b(update on my earlier|correction to what)\b", re.IGNORECASE)
MAX_INTERPRETATIONS = 64


def _record(q):
    keep = ("id", "kind", "who", "strength", "value", "limit", "scope", "relayed_by", "revised_from")
    r = {k: copy.deepcopy(q.get(k)) for k in keep}
    r["source_req"] = q["id"]
    return r


def _apply(err, r, spec, rng):
    numeric = KINDS[r["kind"]][2]
    if err == "hedge_guess":
        r["strength"] = rng.choice(["firm", "preference"])
    elif err == "role_swap" and r["strength"] == "flexible" and r["limit"] is not None:
        r["strength"], r["value"], r["limit"] = "firm", r["value"], None          # preferred value read as hard
    elif err == "stale_value" and r["revised_from"] is not None:
        r["value"] = r["revised_from"]
    elif err == "strength_flip":
        r["strength"] = {"firm": "preference", "preference": "firm", "flexible": "firm"}[r["strength"]]
    elif err == "drop":
        return None
    elif err == "value_noise" and numeric and isinstance(r["value"], (int, float)):
        r["value"] = type(r["value"])(r["value"] * rng.choice([0.85, 0.9, 1.1, 1.15]))
    elif err == "scope_error" and r["kind"] == "total_budget" and len(r["scope"] or []) > 1:
        r["scope"] = sorted(rng.sample(r["scope"], len(r["scope"]) - 1))
    elif err == "who_swap" and len(spec["travelers"]) > 1 and KINDS[r["kind"]][1]:
        r["who"] = rng.choice([t for t in spec["travelers"] if t != r["who"]])
    return r


def _eligible(err, q):
    return {"hedge_guess": q.get("hedged"), "role_swap": q["strength"] == "flexible",
            "stale_value": q.get("revised_from") is not None}.get(err, True)


def extract(spec, k=5, eps_in=0.0, eps_out=0.0, rho=0.5, seed=0):
    """k simulated extractions (lists of requirement records) of one conversation."""
    rng = random.Random(f"extract:{spec.get('conv_id')}:{seed}")
    shared = {}
    for q in spec["reqs"]:                      # systematic errors shared by all k readers
        if q.get("hedged"):
            shared[q["id"]] = "hedge_guess" if rng.random() < 0.5 else None
        elif rng.random() < rho:
            shared[q["id"]] = _draw(q, eps_in, eps_out, rng)
    out = []
    for j in range(k):
        rj = random.Random(f"extract:{spec.get('conv_id')}:{seed}:{j}")
        recs = []
        for q in spec["reqs"]:
            err = shared[q["id"]] if q["id"] in shared else _draw(q, eps_in, eps_out, rj)
            r = _record(q)
            if q.get("hedged") and q["id"] not in shared:
                err = "hedge_guess" if rj.random() < 0.5 else None
            r = _apply(err, r, spec, rj) if err else r
            if r is not None:
                r["error"] = err
                recs.append(r)
        out.append(recs)
    return out


def _draw(q, eps_in, eps_out, rng):
    u = rng.random()
    if u < eps_in:
        opts = [e for e in IN_SET if e != "hedge_guess" and _eligible(e, q)]
        return rng.choice(opts) if opts else None
    if u < eps_in + eps_out:
        return rng.choice(OUT_SET)
    return None


# -- B5: deterministic ambiguity expander (text cues only) -----------------------------------------------------------

def cue_flags(conversation, req_id):
    texts = " ".join(m["text"] for m in conversation if m.get("about") == req_id)
    return {"hedge": bool(HEDGE_RE.search(texts)), "flex": bool(FLEX_RE.search(texts)),
            "revised": bool(REVISE_RE.search(texts))}


def interpretations(records, conversation):
    """All plausible readings of an extraction: for each record whose source text carries a cue, the alternatives that
    cue allows (hedge: firm or preference; flexible: either number as the hard limit; revision: old or new value)."""
    choices = []
    for r in records:
        f = cue_flags(conversation, r["source_req"])
        alts = [r]
        if f["hedge"]:
            alts = [dict(r, strength=s) for s in ("firm", "preference")]
        if f["flex"] and r["strength"] in ("flexible", "firm"):
            nums = [x for x in (r["value"], r["limit"]) if x is not None]
            alts = [dict(r, strength="firm", value=v, limit=None) for v in nums] or alts
        if f["revised"] and r["revised_from"] is not None:
            alts = [dict(a, value=v) for a in alts for v in (r["value"], r["revised_from"])]
        choices.append(alts)
    out = []
    for combo in itertools.islice(itertools.product(*choices), MAX_INTERPRETATIONS):
        out.append(list(combo))
    return out


def unknown_fields(records, conversation):
    """B6 reading: a cue-flagged field becomes UNKNOWN instead of being guessed. A hedge makes the strength unknown
    (the constraint may not be hard); a flexible or revised statement makes the number unknown."""
    out = []
    for r in records:
        f = cue_flags(conversation, r["source_req"])
        r = dict(r)
        r["unknown_strength"] = f["hedge"]
        r["unknown_value"] = f["flex"] or (f["revised"] and r["revised_from"] is not None)
        out.append(r)
    return out


def b2_view(records):
    """Pass-4 slot vocabulary: records outside it cannot be represented (the conversation is flagged 'other')."""
    keep = [r for r in records if r["kind"] in B2_VOCAB and (r["kind"] != "house_rule" or r["value"] == "pets")]
    return keep, len(keep) < len(records)


def b4_view(records):
    return [r for r in records if r["kind"] in B4_SLOTS]
