"""Calendar scheduling (NATURAL PLAN, arXiv 2406.04520) for SEM: parse feasibility check.

    python -m recover.sem.calendar check data/natural_plan_untrusted/calendar_scheduling.json

The downloaded file is untrusted data: it is only read with json.load, never executed. Constraints exist only as
templated text, so a deterministic checker needs a parser. This module measures how much of the benchmark a regex
parser recovers: every task sentence must match a known template, and the golden slot must satisfy the parsed
constraints (busy intervals, work hours, duration, day restrictions, before/after preferences). It writes
experiments/sem/calendar_parse.json.
"""
import argparse
import json
import re
from collections import Counter

from recover import config

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
TIME = r"(\d{1,2}):(\d{2})"
DUR = {"half an hour": 30, "one hour": 60, "an hour": 60, "one and a half hours": 90, "two hours": 120}
RE_TASK = re.compile(r"schedule a meeting for (.+?) for (half an hour|one hour|an hour|one and a half hours|two hours)"
                     r" between the work hours of " + TIME + r" to " + TIME + r" on (.+?)\.", re.I)
RE_BUSY = re.compile(r"^(.+?) (?:has meetings|has blocked their calendar|is busy) on (.+)$", re.I)
RE_FREE = re.compile(r"^(.+?)(?:'s calendar is wide open the entire (?:day|week)| is free the entire (?:day|week)|\s?has "
                     r"no meetings the whole (?:day|week)| has a wide open calendar)", re.I)   # "Xhas": dataset typo
_AVOID = (r"(?:would rather not meet|do not want to meet|does not want to meet|can not meet|cannot meet|"
          r"would like to avoid more meetings)")
RE_NOT_DAY = re.compile(r"^(.+?) (?:do|does|would) not want to meet on (\w+)(?: and (\w+))?$|^(.+?) " + _AVOID +
                        r" on (\w+)(?: and (\w+))?$", re.I)
RE_NOT_AFTER = re.compile(r"^(.+?) " + _AVOID + r" on (\w+) after " + TIME, re.I)
RE_NOT_BEFORE = re.compile(r"^(.+?) " + _AVOID + r" on (\w+) before " + TIME, re.I)
RE_GOLD = re.compile(r"(\w+), " + TIME + r" - " + TIME)


def _m(h, m):
    return int(h) * 60 + int(m)


def _intervals(text):
    return [(_m(a, b), _m(c, d)) for a, b, c, d in re.findall(TIME + r" to " + TIME, text)]


def parse(prompt):
    """Parsed constraints of one 0-shot prompt, plus the sentences no template matched."""
    task = prompt.split("TASK:")[-1].split("SOLUTION:")[0]
    head = RE_TASK.search(task)
    if not head:
        return None, ["<task header>"]
    people = [p.strip() for p in re.split(r",| and ", head.group(1)) if p.strip()]
    days = [d for d in DAYS if d in head.group(7)]
    cons = {"people": people, "duration": DUR[head.group(2).lower()], "work": (_m(*head.group(3, 4)),
            _m(*head.group(5, 6))), "days": days, "busy": [], "not_day": [], "not_after": [], "not_before": []}
    unmatched, last = [], None
    body = task[head.end():]
    for sent in re.split(r";\s*|\.\s+|\n", body):
        s = sent.strip().rstrip(".")
        if not s or s.lower().startswith(("here are the existing schedules", "find a time", "you would like to",
                                          "the group would like", "note there exists")):
            continue
        cont = re.match(r"^(" + "|".join(DAYS) + r")(?: (before|after) " + TIME + r")?$", s)
        if cont and last:            # elliptical continuation of the previous person's preference
            day, side = cont.group(1), cont.group(2)
            if side:
                cons["not_" + side].append((last, day, _m(cont.group(3), cont.group(4))))
            else:
                cons["not_day"].append(day)
            continue
        if RE_FREE.match(s):
            continue
        b = RE_BUSY.match(s)
        if b:
            for chunk in re.split(r",\s*(?=(?:" + "|".join(DAYS) + r") during)", b.group(2)):
                day = next((d for d in DAYS if chunk.strip().startswith(d)), None)
                for iv in _intervals(chunk):
                    cons["busy"].append((b.group(1), day or days[0], iv))
            continue
        for rx, key in ((RE_NOT_AFTER, "not_after"), (RE_NOT_BEFORE, "not_before")):
            mm = rx.match(s)
            if mm:
                cons[key].append((mm.group(1), mm.group(2), _m(mm.group(3), mm.group(4))))
                last = mm.group(1)
                break
        else:
            nd = RE_NOT_DAY.match(s)
            if nd:
                cons["not_day"] += [d for d in nd.group(2, 3, 5, 6) if d in DAYS]
                last = nd.group(1) or nd.group(4)
            else:
                unmatched.append(s[:120])
    return cons, unmatched


def slot_ok(cons, day, start, end):
    """Deterministic checker for one slot under parsed constraints (preferences treated as hard, as the benchmark's
    golden slots satisfy them)."""
    if day not in cons["days"] or day in cons["not_day"]:
        return False
    if end - start != cons["duration"] or start < cons["work"][0] or end > cons["work"][1]:
        return False
    if any(d == day and start < b and a < end for _, d, (a, b) in cons["busy"]):
        return False
    if any(d == day and end > t for _, d, t in cons["not_after"]):
        return False
    return not any(d == day and start < t for _, d, t in cons["not_before"])


# -- the same DSL and executor on calendars --------------------------------------------------------------------------

def tables_and_plan(cons, gold_text, step=30):
    """Candidate slots (every start on a `step`-minute grid in work hours on allowed days) and busy rows as DSL tables;
    the plan books the golden slot."""
    g = RE_GOLD.search(gold_text)
    gday, gs, ge = g.group(1), _m(*g.group(2, 3)), _m(*g.group(4, 5))
    meetings, plan_id = {}, None
    for day in cons["days"]:
        for start in range(cons["work"][0], cons["work"][1] - cons["duration"] + 1, step):
            sid = f"S{day[:2]}{start:04d}"
            meetings[sid] = {"id": sid, "day": day, "start": start, "end": start + cons["duration"]}
            if day == gday and start == gs and start + cons["duration"] == ge:
                plan_id = sid
    busy = {f"K{i:03d}": {"id": f"K{i:03d}", "person": p, "day": d, "start": a, "end": b}
            for i, (p, d, (a, b)) in enumerate(cons["busy"])}
    return {"meetings": meetings, "busy": busy}, {"meeting": plan_id}


def gold_program(cons):
    """DSL program for the parsed constraints (preferences treated as hard, as the benchmark's golden slots satisfy them)."""
    st, en, day = ["attr", "meeting", "start"], ["attr", "meeting", "end"], ["attr", "meeting", "day"]
    exprs = [["booked", "meeting"], [">=", st, ["const", cons["work"][0]]], ["<=", en, ["const", cons["work"][1]]],
             ["==", ["-", en, st], ["const", cons["duration"]]],
             ["or", *[["==", day, ["const", d]] for d in cons["days"]]]]
    exprs += [["no_overlap", "busy", "person", p] for p in cons["people"]]
    exprs += [["!=", day, ["const", d]] for d in cons["not_day"]]
    exprs += [["or", ["!=", day, ["const", d]], ["<=", en, ["const", t]]] for _, d, t in cons["not_after"]]
    exprs += [["or", ["!=", day, ["const", d]], [">=", st, ["const", t]]] for _, d, t in cons["not_before"]]
    return {"travelers": cons["people"], "parts": ["meeting"], "nights": 1, "requirements": [],
            "constraints": [{"id": f"k{i}", "req": None, "expr": e} for i, e in enumerate(exprs)], "abstain": []}


def calendar_events(cons, tables, plan, rng, n=10):
    """Busy blocks added (sometimes over the booked slot) or removed, and a new no-meeting-day preference (a
    requirement change the compiled program cannot see). Returns (event, cons_after, tables_after) triples."""
    import copy
    m = tables["meetings"][plan["meeting"]]
    out = []
    for i in range(n):
        c2, t2 = copy.deepcopy(cons), copy.deepcopy(tables)
        kind = rng.choice(["busy_add", "busy_add", "busy_remove", "pref_no_day"])
        if kind == "busy_add":
            p = rng.choice(cons["people"])
            a = rng.choice([m["start"], m["start"] - 30, m["end"], cons["work"][0]])
            row = {"id": f"E{i}", "person": p, "day": m["day"], "start": a, "end": a + 30}
            t2["busy"][row["id"]] = row
            c2["busy"].append((p, m["day"], (a, a + 30)))
            ev = {"kind": "busy_add", "part": "busy", "row": row["id"], "column": None, "row_data": row}
        elif kind == "busy_remove" and tables["busy"]:
            rid = rng.choice(sorted(tables["busy"]))
            r = t2["busy"].pop(rid)
            c2["busy"].remove((r["person"], r["day"], (r["start"], r["end"])))
            ev = {"kind": "busy_remove", "part": "busy", "row": rid, "column": None}
        else:
            c2["not_day"].append(m["day"] if rng.random() < 0.5 else rng.choice(cons["days"]))
            ev = {"kind": "pref_no_day", "part": None}
        out.append((ev, c2, t2))
    return out


def apply_event(tables, ev):
    """Tables after a calendar event (busy blocks added or removed; preference events change only the hidden spec)."""
    import copy
    t2 = copy.deepcopy(tables)
    if ev["kind"] == "busy_add":
        t2["busy"][ev["row"]] = dict(ev["row_data"])
    elif ev["kind"] == "busy_remove":
        t2["busy"].pop(ev["row"], None)
    return t2


def check_file(path):
    data = json.loads(open(path).read())
    stats, unmatched_examples, gold_fail = Counter(), Counter(), []
    for key, rec in data.items():
        cons, unmatched = parse(rec["prompt_0shot"])
        stats["instances"] += 1
        if cons is None:
            stats["header_unparsed"] += 1
            continue
        if unmatched:
            stats["with_unmatched_sentences"] += 1
            for u in unmatched:
                unmatched_examples[re.sub(r"[A-Z][a-z]+", "X", u)[:80]] += 1
        g = RE_GOLD.search(rec["golden_plan"])
        if not g:
            stats["gold_unparsed"] += 1
            continue
        ok = slot_ok(cons, g.group(1), _m(*g.group(2, 3)), _m(*g.group(4, 5)))
        stats["gold_satisfies_parsed"] += int(ok)
        if not ok and len(gold_fail) < 5:
            gold_fail.append(key)
        if not unmatched and ok:
            stats["fully_parsed_and_gold_consistent"] += 1
            # the same DSL and executor: gold program vs independent slot checker, on the booked slot and events
            from recover.sem import dsl
            import random
            tabs, plan = tables_and_plan(cons, rec["golden_plan"])
            prog = dsl.validate(gold_program(cons))
            world = {"plan": plan, "tables": tabs, "nights": 1, "travelers": cons["people"]}
            stats["dsl_booked_valid"] += int(dsl.verdict(prog, world) == 1)
            m = tabs["meetings"][plan["meeting"]]
            for ev, c2, t2 in calendar_events(cons, tabs, plan, random.Random(key), n=10):
                truth = slot_ok(c2, m["day"], m["start"], m["end"])
                w2 = dict(world, tables=t2)
                p2 = dsl.validate(gold_program(c2))          # a program recompiled with the change agrees with truth
                stats["dsl_events"] += 1
                stats["dsl_recompiled_agrees"] += int((dsl.verdict(p2, w2) == 1) == truth)
                stats["dsl_stale_program_agrees"] += int((dsl.verdict(prog, w2) == 1) == truth)
                stats["events_broken"] += int(not truth)
        stats["n_busy_intervals"] += len(cons["busy"])
        stats["n_preferences"] += len(cons["not_after"]) + len(cons["not_before"]) + len(cons["not_day"])
    out = {"source": "google-deepmind/natural-plan data/calendar_scheduling.json (untrusted, read-only)",
           "stats": dict(stats),
           "fully_parsed_rate": stats["fully_parsed_and_gold_consistent"] / max(stats["instances"], 1),
           "top_unmatched_sentence_shapes": unmatched_examples.most_common(10), "gold_failures": gold_fail,
           "constraint_kinds": ["busy interval", "work hours", "duration", "allowed days", "no-meeting day",
                                "not after HH:MM", "not before HH:MM"],
           "dsl_check": {"booked_slot_valid_under_gold_program": stats["dsl_booked_valid"],
                         "events": stats["dsl_events"], "broken_events": stats["events_broken"],
                         "recompiled_program_agrees_with_checker": stats["dsl_recompiled_agrees"],
                         "stale_compiled_program_agrees_with_checker": stats["dsl_stale_program_agrees"],
                         "note": "busy-table events are visible to a compiled program (it reads the busy table); "
                                 "preference events are not, so a stale program errs on them unless it abstains"},
           "note": "Heterogeneity is low: every instance uses the same few kinds, which fit a fixed slot schema. "
                   "Use as a program-level control, not as a domain where open-vocabulary induction is needed."}
    return out


def main():
    ap = argparse.ArgumentParser(prog="python -m recover.sem.calendar")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("path")
    args = ap.parse_args()
    out = check_file(args.path)
    (config.ROOT / "experiments" / "sem" / "calendar_parse.json").write_text(json.dumps(out, indent=1))
    print(json.dumps({k: out[k] for k in ("stats", "fully_parsed_rate", "top_unmatched_sentence_shapes")}, indent=1))


if __name__ == "__main__":
    main()
