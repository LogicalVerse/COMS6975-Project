"""Pass 6 paraphrasing: reword each templated message with a cheap model, then check by code that nothing that decides
the hidden request was lost. A message that fails the check keeps its templated wording (and is counted).

Checks per message (original -> paraphrase):
  - every key token survives: numbers, times and dollar amounts; the travelers' and cities' names; the date; cuisine
    names; house-rule items; attraction kinds; room types; "train", "drive"/"car" and "flight"/"fly" wording;
  - firmness survives: a message with a firm cue ("must", "can't", "has to", "hard limit", "non-negotiable", "firm",
    "won't", "no exceptions", "allergic") keeps one; a message with a hedge cue ("would be nice", "prefer", "rather",
    "if possible", "ideally", "not a must", "not essential", "stretch", "but") keeps one;
  - the speaker and session are unchanged (they are not sent to the model).
The hidden request (parts, limits, oracle) is never changed, and nothing hidden is sent to the model.

  RECOVER_BUDGET_USD=... PYTHONPATH=$PWD .venv/bin/python -m recover.dyn.paraphrase dev --max-usd 0.30
  PASS6_BACKEND=claude PYTHONPATH=$PWD .venv/bin/python -m recover.dyn.paraphrase dev --sets known,new_limits --n 40 \
      --max-usd 1
"""
import argparse
import json
import os
import re

from recover.dyn import reader as R
from recover.dyn import requests as Q
from recover.dyn import world as W

SYSTEM = """You reword messages from a group chat about a trip so they sound like different real people wrote them.
Keep the meaning EXACTLY: every number, time, price, date, name, city, cuisine, rule and kind of place; whether
something is required or only a wish; who it applies to. Copy every number, date, time and price character for
character as written (keep "2022-06-05" as "2022-06-05", "2" as "2", "$300" as "$300"), and keep every name and city
spelled out. Do not add, drop or soften any requirement, and do not add new facts. Vary sentence structure and
vocabulary around those exact tokens. Return ONLY a JSON object {"messages": [{"id": "<id>",
"text": "<reworded message>"}]} with one entry per input message, in the same order."""
FIRM = ("must", "can't", "cannot", "has to", "have to", "hard limit", "non-negotiable", "firm", "won't", "no exceptions",
        "allergic", "need", "can not", "not over", "no more than", "at most", "at least", "only")
HEDGE = ("would be nice", "prefer", "rather", "if possible", "ideally", "not a must", "not essential", "stretch",
         "but", "would be great", "though", "if there", "lovely", "fine")
WORDS = ("train", "drive", "driving", "car", "fly", "flying", "flight", "dog", "pets", "smok", "part", "visit",
         "shared", "private", "entire", "whole", "museum", "park", "garden", "zoo", "beach", "rating", "rated")


def key_tokens(text, req):
    low = text.lower()
    toks = set(re.findall(r"\$?\d+(?:,\d{3})*(?::\d{2})?(?:\.\d+)?", text))     # no trailing comma or period
    toks |= {n.lower() for n in req["names"] if n.lower() in low}
    toks |= {c.lower() for c in (req["origin"], req["dest"]) if c.lower() in low}
    toks |= {w for w in WORDS if w in low}
    for r in Q.load_rows(req)["restaurants"]:
        toks |= {c.strip().lower() for c in r["Cuisines"].split(",") if c.strip().lower() in low}
    return toks


def _cue(text, cues):
    low = text.lower().replace("\u2019", "'")
    return any(c in low for c in cues)


def _same_token(tok, text):
    low = text.lower()
    if tok[:1] == "$" or tok[:1].isdigit():        # "$1,180" may become "1180 dollars"; "300" must not match "1300"
        num = re.escape(tok.lstrip("$").replace(",", ""))
        return re.search(rf"(?<![\d.:]){num}(?![\d:]|\.\d)", low.replace(",", "")) is not None
    if tok.lower() in low:
        return True
    if tok in ("fly", "flying", "flight"):
        return any(w in low for w in ("fly", "flight", "plane", "air"))
    if tok in ("drive", "driving", "car"):
        return any(w in low for w in ("drive", "driving", "car", "road"))
    return False


def accept(orig, new, req):
    """(ok, reason) for one reworded message."""
    if not isinstance(new, str) or len(new.strip()) < 8:
        return False, "empty"
    lost = sorted(t for t in key_tokens(orig, req) if not _same_token(t, new))
    if lost:
        return False, f"lost {lost[:4]}"
    if _cue(orig, FIRM) and not _cue(new, FIRM):
        return False, "lost firmness"
    if _cue(orig, HEDGE) and not _cue(new, HEDGE):
        return False, "lost hedge"
    return True, None


def paraphrase(req, ask):
    """A copy of the request with reworded events, and a per-message report."""
    msgs = [{"id": e["event_id"], "text": e["text"]} for e in req["events"]]
    raw = R.parse_json(ask(SYSTEM, json.dumps({"messages": msgs})))
    got = {str(m.get("id")): m.get("text") for m in (raw or {}).get("messages", []) if isinstance(m, dict)}
    events, report = [], []
    for e in req["events"]:
        ok, why = accept(e["text"], got.get(e["event_id"]), req)
        events.append({**e, "text": got[e["event_id"]] if ok else e["text"]})
        report.append({"event_id": e["event_id"], "kept_template": not ok, "why": why})
    return {**req, "events": events, "paraphrased": True}, report


def main(argv=None):
    from recover.dyn import run as RUN
    ap = argparse.ArgumentParser(description="Paraphrase pass-6 requests (paid, cheap model).")
    ap.add_argument("side", choices=["dev", "final"])
    ap.add_argument("--max-usd", type=float, default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--n", type=int, default=None, help="only the first N requests of each set (default: all)")
    ap.add_argument("--sets", default=None, help="comma-separated sets (default: all)")
    a = ap.parse_args(argv)
    ledger = RUN._ledger(a.max_usd)
    ask = R.openai_ask(os.environ["METAAGENT_MODEL"])
    sets = RUN.load_requests(a.side)
    if a.sets:
        sets = {k: v for k, v in sets.items() if k in a.sets.split(",")}
    if a.n is not None:
        sets = {k: v[:a.n] for k, v in sets.items()}      # runs take each set's first N, so these are the ones used
    out_path = W.CACHE / f"requests_{a.side}_para.json"
    done = json.loads(out_path.read_text()) if out_path.exists() else {s: [] for s in sets}
    have = {r["request_id"] for rs in done.values() for r in rs}
    reports = []
    from concurrent.futures import ThreadPoolExecutor

    def one(r):
        with ledger.track(f"para:{r['request_id']}", "paraphrase"):
            return paraphrase(r, ask)
    for s, reqs in sets.items():
        todo = [r for r in reqs if r["request_id"] not in have]
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            for (new, rep) in pool.map(one, todo):
                done.setdefault(s, []).append(new)
                reports.append({"request_id": new["request_id"], "messages": rep})
        done[s].sort(key=lambda r: [x["request_id"] for x in reqs].index(r["request_id"]))
        out_path.write_text(json.dumps(done))
    kept = sum(m["kept_template"] for r in reports for m in r["messages"])
    total = sum(len(r["messages"]) for r in reports)
    summary = {"side": a.side, "requests": sum(len(v) for v in done.values()), "messages_checked": total,
               "kept_template": kept, "reasons": sorted({m["why"] for r in reports for m in r["messages"] if m["why"]})[:30]}
    (RUN.OUT / f"paraphrase_{a.side}_summary.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
