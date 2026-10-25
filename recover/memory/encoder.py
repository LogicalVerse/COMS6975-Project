"""Frozen event encoder: session messages -> typed memory records with evidence pointers.

Runs once per session (sessions 1 and 2, before any change). Records keep the speaker and the subject
separately, because a traveler's requirement can be relayed by someone else.
"""
import json
import re

from baseclass.LLM import LLM

from recover.ledger import get_ledger

SYSTEM = """You extract travel requirements from a group conversation into JSON memory records.
Return ONLY a JSON object {"records": [...]}; each record has:
  "subject": traveler the fact is about (may differ from the speaker),
  "speaker": who said it,
  "kind": "budget" | "arrival_deadline" | "companion" | "preference",
  "value": budget in dollars, deadline as HH:MM, companion's name, or the preference text,
  "strength": budget -> "strict" or "flexible"; arrival_deadline -> "mandatory" or "flexible";
              companion -> "must" or "prefer"; preference -> "none",
  "limit": the relaxed maximum the traveler accepts if they gave one (dollars or HH:MM), else null,
  "source_event_ids": ids of the messages the record comes from.
Extract only what was said. Do not infer requirements nobody stated."""

STRENGTHS = {"budget": {"strict", "flexible"}, "arrival_deadline": {"mandatory", "flexible"},
             "companion": {"must", "prefer"}, "preference": {"none"}}


def _parse(text):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return []
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return []
    out = []
    for r in data.get("records", []):
        kind = r.get("kind")
        if kind not in STRENGTHS or not r.get("subject"):
            continue
        strength = str(r.get("strength") or "").lower()
        out.append({"subject": str(r["subject"]), "speaker": str(r.get("speaker") or ""), "kind": kind,
                    "value": None if r.get("value") is None else str(r["value"]).lstrip("$"),
                    "strength": strength if strength in STRENGTHS[kind] else None,
                    "limit_value": None if r.get("limit") in (None, "", "null") else str(r["limit"]).lstrip("$"),
                    "source_event_ids": [f"e{m.group(1)}" for e in r.get("source_event_ids") or []
                                         if (m := re.search(r"(\d+)", str(e)))],
                    "version": 1, "status": "confirmed"})
    return out


# Encoder v2 (post-hoc, added after the v1 audit on 2026-10-25): explicit strength rules, time-of-day only
# deadlines, every traveler covered, and a consistency rule (a record with a relaxed limit is flexible).
SYSTEM_V2 = SYSTEM + """
Rules:
- A requirement with a fallback ("ideally X, but up to Y", "I could stretch to Y", "anything before Y works")
  has strength "flexible" and "limit" Y. "Any time that day is fine" -> flexible with limit "23:59".
- Without a fallback ("hard limit", "can't go over", "must", "non-negotiable"), strength is strict/mandatory and
  limit is null.
- arrival_deadline values are times of day (HH:MM, 24-hour). Never record the trip date as a deadline.
- Requirements relayed by another person belong to the traveler they are about (subject), with that speaker.
- Emit a budget and an arrival_deadline record for every traveler who states one in these messages."""

TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})$")


def normalize_v2(records):
    out = []
    for r in records:
        if r["kind"] == "arrival_deadline":
            m = TIME_RE.match(r["value"] or "")
            if not m:
                continue
            r["value"] = f"{int(m.group(1)):02d}:{m.group(2)}"
        if r["kind"] in ("budget", "arrival_deadline"):
            if r["limit_value"]:
                r["strength"] = "flexible"
            elif r["strength"] is None:
                r["strength"] = "strict" if r["kind"] == "budget" else "mandatory"
        out.append(r)
    return out


def encode_session(scenario, session, prior_records=(), version="v1"):
    msgs = [e for e in scenario.events if e["session"] == session]
    known = sorted({r["subject"] for r in prior_records})
    body = "\n".join(f'{e["event_id"]} | {e["speaker"]}: {e["text"]}' for e in msgs)
    prompt = (f"Travelers mentioned so far: {', '.join(known) or 'none'}.\n"
              f"Messages from session {session} (id | speaker: text):\n{body}")
    llm = LLM(system_prompt=SYSTEM if version == "v1" else SYSTEM_V2)
    with get_ledger().track(f"encode:{scenario.scenario_id}:s{session}", "encoder" if version == "v1" else "encoder_v2"):
        reply = llm.chat(prompt, temperature=0.0)
    records = _parse(reply)
    return records if version == "v1" else normalize_v2(records)


STATUS = {"v1": "confirmed", "v2": "enc_v2"}


def encode_scenario(store, scenario, version="v1"):
    records = []
    for session in sorted({e["session"] for e in scenario.events}):
        new = encode_session(scenario, session, records, version)
        store.put_records(scenario.scenario_id, session, new, status=STATUS[version])
        records += new
    return records


def gold_records(scenario):
    """Records written from the hidden spec: a DIAGNOSTIC upper bound on encoding, never used by our method."""
    out = []
    by_fact = {}
    for e in scenario.events:
        for f in e["facts"]:
            subject = e["about"][0] if f[0] in ("budget", "deadline", "extra") else e["speaker"]
            by_fact.setdefault((subject, f[0], str(f[1])), e)
    for t in scenario.travelers:
        def ev(kind):
            return [x["event_id"] for (subj, k, _), x in by_fact.items() if subj == t.name and k == kind]
        speaker_of = {k: by_fact[key]["speaker"] for key in by_fact for k in [key[1]] if key[0] == t.name}
        out.append({"subject": t.name, "speaker": speaker_of.get("budget", t.name), "kind": "budget",
                    "value": str(t.budget), "strength": "strict" if t.budget_strict else "flexible",
                    "limit_value": None if t.budget_strict else str(t.budget_stretch), "source_event_ids": ev("budget")})
        out.append({"subject": t.name, "speaker": speaker_of.get("deadline", t.name), "kind": "arrival_deadline",
                    "value": t.deadline_pref, "strength": "mandatory" if t.deadline_mandatory else "flexible",
                    "limit_value": None if t.deadline_mandatory else t.deadline_max, "source_event_ids": ev("deadline")})
        if t.companion:
            out.append({"subject": t.name, "speaker": t.name, "kind": "companion", "value": t.companion,
                        "strength": "must" if t.companion_must else "prefer", "limit_value": None,
                        "source_event_ids": ev("companion")})
        for extra in t.extras:
            out.append({"subject": t.name, "speaker": t.name, "kind": "preference", "value": extra, "strength": "none",
                        "limit_value": None, "source_event_ids": ev("extra")})
    for r in out:
        r.update(version=1, session=2)
    return out


def audit(scenario, records):
    """Compare extracted strengths/values with the hidden spec (possible because scenarios are generated)."""
    results = {}
    for t in scenario.travelers:
        recs = {r["kind"]: r for r in records if r["subject"].lower() == t.name.lower()}
        dl, bg = recs.get("arrival_deadline"), recs.get("budget")
        results[f"{t.name}:deadline_strength"] = bool(dl) and dl["strength"] == (
            "mandatory" if t.deadline_mandatory else "flexible")
        results[f"{t.name}:deadline_value"] = bool(dl) and (dl["value"] or "").zfill(5) == t.deadline_pref
        results[f"{t.name}:budget_strength"] = bool(bg) and bg["strength"] == ("strict" if t.budget_strict else "flexible")
        results[f"{t.name}:budget_value"] = bool(bg) and (bg["value"] or "").replace(",", "") == str(t.budget)
        if t.companion:
            cp = recs.get("companion")
            results[f"{t.name}:companion"] = bool(cp) and cp["strength"] == ("must" if t.companion_must else "prefer")
    return results
