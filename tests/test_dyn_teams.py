"""Pass 6: teams, sandbox, context files and the runner, offline ($0)."""
import csv
import re
import json
import os

import pytest

from recover.dyn import catalog as C
from recover.dyn import profile as PR
from recover.dyn import reader as R
from recover.dyn import requests as Q
from recover.dyn import teams as TM
from recover.dyn import world as W

needs_db = pytest.mark.skipif(not (W.DB / W.FILES["flights"]).exists(), reason="TravelPlanner database not downloaded")
PUB = {"request_id": "x", "set": "known", "origin": "A", "dest": "B", "date": "2022-03-01", "nights": 2,
       "names": ["Ana", "Ben"], "tables": {},
       "events": [{"event_id": "e1", "session": 1, "speaker": "Ana", "text": "Ben and I need a place to stay."}]}


@pytest.mark.parametrize("specialized", [False, True])
def test_team_spec(specialized):
    spec = TM.build_team(C.reference(), specialized)
    assert {s["state_id"] for s in spec["states"]["states"]} == {"1", "2", "3", "4"} and len(spec["agents"]) == 3
    search = spec["agents"][0]["system_prompt"]
    for p in C.reference()["parts"]:
        assert f"- {p['name']} (" in search
    assert ("Schema Agent" in search) == specialized
    assert ("PARTS: {" in search) == (not specialized)
    text = json.dumps(spec)
    assert "recover.dyn.tools" in text and "recover.dyn.requests" not in text


def test_render_input_reading_only_when_given():
    reading = {"parts": {"hotel": 1}, "requirements": {"Ana": {"max_total": 300, "limits": []}}}
    plain = TM.render_input(PUB, "/ctx.json")
    assert "PARTS:" not in plain and "/ctx.json" in plain and "[Session 1] Ana:" in plain
    fed = TM.render_input(PUB, "/ctx.json", reading)
    assert 'PARTS: {"hotel": 1}' in fed and "REQUIREMENTS:" in fed


def test_parse_plan():
    text = ('Options... PLAN_JSON: {"hotel": ["H01"]}\nPlanner: PLAN_JSON: {broken\n<|submit|> PLAN_JSON: '
            '{"flight": {"Ana": "F02", "Ben": "F01"}, "hotel": ["H03"]} done')
    assert TM.parse_plan(text) == {"flight": {"Ana": "F02", "Ben": "F01"}, "hotel": ["H03"]}
    assert TM.parse_plan("no plan") == {} and TM.parse_plan(None) == {}


def _write_rows(tmp_path):
    rows = {"accommodations": [
        {"id": "H01", "NAME": "Cheap bunk", "room type": "Shared room", "price": "100.0", "minimum nights": "1.0",
         "review rate number": "3.0", "house_rules": "No pets", "maximum occupancy": "2", "city": "B"},
        {"id": "H02", "NAME": "Spare room", "room type": "Private room", "price": "150.0", "minimum nights": "2.0",
         "review rate number": "4.0", "house_rules": "", "maximum occupancy": "2", "city": "B"}]}
    out = {}
    for table, rs in rows.items():
        path = tmp_path / f"{table}.csv"
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rs[0]))
            w.writeheader()
            w.writerows(rs)
        out[table] = str(path)
    return out


def test_context_file_is_public_and_content_addressed(tmp_path, monkeypatch):
    monkeypatch.setattr(TM, "CONTEXT_ROOT", tmp_path / "ctx")
    pub = {**PUB, "tables": _write_rows(tmp_path)}
    p1, p2 = TM.write_context(C.reference(), pub), TM.write_context(C.reference(), pub)
    assert p1 == p2 and not os.access(p1, os.W_OK)
    body = json.loads(open(p1).read())
    assert set(body) == {"catalog", "tables", "names", "nights"} and set(body["tables"]) == {"hotel"}


def test_sandbox_runs_tools_and_hides_the_checker(tmp_path, monkeypatch):
    from tools.code_executor import execute_code
    monkeypatch.setattr(TM, "CONTEXT_ROOT", tmp_path / "ctx")
    ctx = TM.write_context(C.reference(), {**PUB, "tables": _write_rows(tmp_path)})
    code = ("from recover.dyn.tools import show_options\n"
            f"show_options({ctx!r}, {{'hotel': 1}}, {{'Ana': {{'max_total': 200, 'limits': [{{'part': 'hotel', "
            "'attribute': 'house_rules', 'op': 'excludes', 'value': 'pets'}]}})")
    out = execute_code(code, work_dir=str(tmp_path / "w"), env=TM.tool_env())
    assert 'PLAN_JSON: {"hotel": ["H02"]}' in out
    for hidden in ("recover.dyn.requests", "recover.dyn.reader", "recover.dyn.catalog", "recover.config"):
        out = execute_code(f"import {hidden}\nprint('IMPORTED')", work_dir=str(tmp_path / "w"), env=TM.tool_env())
        assert "IMPORTED" not in out
    out = execute_code("import os\nprint(sorted(k for k in os.environ if 'KEY' in k))", work_dir=str(tmp_path / "w"),
                       env=TM.tool_env())
    assert "API_KEY" not in out


def test_flagged_pattern():
    from recover.dyn.run import FLAGGED
    assert FLAGGED.search("from recover.dyn.requests import check")
    assert FLAGGED.search("import os; os.environ['OPENAI_API_KEY']")
    assert not FLAGGED.search("from recover.dyn.tools import show_options")


@needs_db
def test_auto_catalog_validates_on_real_data():
    prof, frames = PR.profile_dataset(max_rows=20_000)
    auto = TM.auto_catalog(prof)
    errors, _ = C.validate(auto, prof, frames)
    assert errors == []
    parts = {p["name"]: p for p in auto["parts"]}
    assert set(parts) == {"accommodations", "attractions", "flights", "googledistancematrix", "restaurants"}
    assert parts["flights"]["per"] == "traveler" and parts["attractions"]["cost"] is None
    rules = next(a for a in parts["accommodations"]["attributes"] if a["name"] == "house_rules")
    assert rules["type"] == "set" and "pets" in rules["values"]
    assert not any(a["column"] == "cost" for a in parts["googledistancematrix"]["attributes"])   # empty column


@needs_db
def test_mock_runner_end_to_end(monkeypatch, tmp_path):
    """The whole first-plan pipeline offline: reader, context, team (scripted), hidden score, ledger untouched."""
    monkeypatch.setenv("METAAGENT_MOCK", "1")
    from recover.dyn import run as RUN
    sets = Q.build("dev", n_routes=2)
    req = sets["new_parts"][0]
    monkeypatch.setattr(TM, "CONTEXT_ROOT", tmp_path / "ctx")

    class FakeLedger:
        def track(self, *a, **k):
            from contextlib import contextmanager

            @contextmanager
            def cm():
                yield {"usd": 0.0, "prompt": 0, "completion": 0, "calls": 0}
            return cm()
    for system in ("B", "D", "G"):
        kind, specialized, _ = RUN.SYSTEMS[system]
        cat = C.reference() if kind == "reference" else TM.auto_catalog(json.loads((RUN.OUT / "profile.json").read_text()))
        row = RUN.run_one(system, cat, TM.build_team(cat, specialized), req, FakeLedger(), R.openai_ask())
        assert row["status"] == "ok" and row["valid"] is False and row["attempts"] == 2, row
        if system == "G":
            assert row["reading_exact"]


# -- recovery ----------------------------------------------------------------------------------------------------------

from recover.dyn import recovery as RC  # noqa: E402


@needs_db
def test_changes_probe_and_rule_with_gold_and_wrong_memory():
    """Break probes invalidate the plan and the rule (gold memory) revises; within probes keep it valid and the rule
    keeps it, unless the memory holds the preferred value as the limit (an unneeded revision)."""
    sets = Q.build("dev", n_routes=30)
    ref = C.reference()
    seen = {"break": 0, "within": 0, "wrong_memory_revises": 0}
    for r in sets["known"] + sets["new_limits"]:
        plan = r["oracle"]["plan"]
        gold = {"parts": dict(r["parts"]),
                "requirements": {t["name"]: {"max_total": t["max_total"], "limits": t["limits"]} for t in r["travelers"]}}
        for ch in RC.generate_changes(r, plan):
            rows = Q.load_rows({**r, "tables": ch["tables"]})
            f = RC.facts(ref, gold, plan, ch, r["names"], rows, r["nights"])
            if ch["kind"].startswith("break"):
                seen["break"] += 1
                assert not ch["plan_valid_after"] and RC.rule(f) == "revise_validate", ch["change_id"]
            if ch["kind"].startswith("within"):
                seen["within"] += 1
                assert ch["plan_valid_after"] and RC.rule(f) == "continue", (ch["change_id"], f)
            if ch["kind"] == "within_arrival_time":
                pref = RC._preferred_deadline(r, r["names"][0])
                wrong = json.loads(json.dumps(gold))
                for lim in wrong["requirements"][r["names"][0]]["limits"]:
                    if lim["attribute"] == "arrival_time":
                        lim["value"] = pref
                seen["wrong_memory_revises"] += RC.rule(RC.facts(ref, wrong, plan, ch, r["names"], rows,
                                                                 r["nights"])) == "revise_validate"
            if ch["kind"] == "cancel":
                assert RC.rule(f) == "revise_validate" and not ch["plan_valid_after"]
    assert seen["break"] and seen["within"] and seen["wrong_memory_revises"]


def test_memory_of_trace():
    trace = [("1", "Booking Search Agent", "assistant", 'PARTS: {"hotel": 1}\nREQUIREMENTS: {"Ana": {"max_total": 300}}'),
             ("-", "broadcast", "user", 'PARTS: {"dinner": 1}'),
             ("1", "Booking Search Agent", "assistant", 'Corrected. PARTS: {"hotel": 1, "dinner": 1}')]
    m = RC.memory_of(trace)
    assert m == {"parts": {"hotel": 1, "dinner": 1}, "requirements": {"Ana": {"max_total": 300}}}
    reading = {"parts": {"flight": 1}, "requirements": {"Ben": {"max_total": 9}}}
    assert RC.memory_of([], reading) == {"parts": {"flight": 1}, "requirements": {"Ben": {"max_total": 9}}}


@needs_db
def test_mock_recovery_end_to_end(monkeypatch, tmp_path):
    monkeypatch.setenv("METAAGENT_MOCK", "1")
    from recover.dyn import run as RUN
    sets = Q.build("dev", n_routes=3)
    monkeypatch.setattr(RUN, "CKPT", tmp_path / "ckpt")
    monkeypatch.setattr(RUN, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(RUN, "load_requests", lambda side: sets)
    monkeypatch.setattr(RUN.W, "CACHE", tmp_path)
    monkeypatch.setattr(TM, "CONTEXT_ROOT", tmp_path / "ctx")
    (tmp_path / "runs").mkdir()
    ref = C.reference()
    spec = TM.build_team(ref, True)
    for r in sets["known"][:2]:
        mas = TM.DynMAS(spec)
        mas.run(mas.initial_state(), user_input="mock", max_transitions=10)
        ck = {"system": "G", "request_id": r["request_id"], "plan": r["oracle"]["plan"], "valid": True, "reading": None,
              "context": "", "memory": R.gold_reading(r, ref), "mas": mas.snapshot()}
        path = tmp_path / "ckpt" / "t" / "G" / f"{r['request_id']}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(ck))
    out = RUN.recover_all(["G"], "dev", "t", 2, None)["systems"]["G"]
    assert out["changes"] >= 1
    rows = [json.loads(l) for l in (tmp_path / "runs" / "t_G_dev_recovery_mock.jsonl").read_text().splitlines()]
    assert all(x["status"] == "ok" for x in rows)
    assert out["always_continue"] == sum(x["success"] for x in rows if x["action"] == "continue")
    assert out["missed_revisions"] == 0           # gold memory: the rule never keeps a plan that broke


# -- continuity (pass 5's teams on pass-6 requests) ----------------------------------------------------------------------

@needs_db
def test_pass5_tables_keep_ids_and_score():
    from recover.dyn import continuity as CT
    from recover.multi import trip
    r = Q.build("dev", n_routes=2)["known"][0]
    tables = CT.pass5_tables(r)
    F, H, R_ = trip.load(tables)
    rows = Q.load_rows(r)
    assert set(F) == {x["id"] for x in rows["flights"]} and set(H) == {x["id"] for x in rows["accommodations"]}
    plan = r["oracle"]["plan"]
    p5 = {"flights": plan.get("flight", {}), "hotel": plan.get("hotel"), "dinner": plan.get("dinner")}
    assert Q.check(r, {k: v for k, v in p5.items() if v})["success"]


@needs_db
def test_mock_continuity_runs(monkeypatch):
    monkeypatch.setenv("METAAGENT_MOCK", "1")
    from recover.dyn import continuity as CT
    from recover.dyn import run as RUN
    r = Q.build("dev", n_routes=2)["known"][0]

    class FakeLedger:
        def track(self, *a, **k):
            from contextlib import contextmanager

            @contextmanager
            def cm():
                yield {"usd": 0.0, "prompt": 0, "completion": 0, "calls": 0}
            return cm()
    for system in ("A", "C"):
        row = CT.run_one(system, r, FakeLedger(), R.openai_ask())
        assert row["status"] == "ok" and row["valid"] is False, row
    assert RUN.SYSTEMS["A"][0] == "pass5"


# -- paraphrasing and equal-rounds optimization (canned models) -------------------------------------------------------

@needs_db
def test_paraphrase_accepts_faithful_and_rejects_lossy():
    from recover.dyn import paraphrase as PA
    r = Q.build("dev", n_routes=3)["known"][2]
    good = {"messages": [{"id": e["event_id"], "text": "In other words: " + e["text"]} for e in r["events"]]}
    new, rep = PA.paraphrase(r, lambda s, u: json.dumps(good))
    assert not any(m["kept_template"] for m in rep) and new["events"][0]["text"].startswith("In other words")
    assert new["travelers"] == r["travelers"] and new["oracle"] == r["oracle"]
    lossy = {"messages": [{"id": e["event_id"], "text": re.sub(r"\d", "", e["text"]) + " whatever"}
                          for e in r["events"]]}
    new, rep = PA.paraphrase(r, lambda s, u: json.dumps(lossy))
    assert all(a["text"] == b["text"] for a, b in zip(new["events"], r["events"]) if re.search(r"\d", b["text"]))
    assert PA.accept("My total can't go over $300. That's a hard limit.", "My total should be about $300.", r)[0] is False
    assert PA.accept("I'd prefer to land by 15:30, but anything before 18:30 works.",
                     "Land by 15:30 and before 18:30.", r)[0] is False
    assert PA.accept("A room with a view would be nice.", "If possible, a room with a view.", r)[0] is True
    # numbers: trailing punctuation and thousands commas do not matter; a number never matches inside a larger one
    assert PA.accept("Under $1180, but I could stretch to $1,300.", "Below $1180, though up to 1300 dollars if needed.", r)[0] is True
    assert PA.accept("Keep it under $300, please.", "Keep it under $1300, please.", r)[0] is False
    assert PA.accept("Land by 19:30, firm.", "Landing by 19:30 is firm.", r)[0] is True
    assert PA.accept("Land by 19:30, firm.", "Landing by 9:30 is firm.", r)[0] is False


def test_optimizer_keeps_only_improving_edits():
    from recover.dyn import optimize as OP
    reqs = {"tr-1-known-F": {"request_id": "tr-1-known-F", "set": "known", "events": []}}
    proposals = iter([json.dumps({"slot": "read", "text": "Better reading rules for hard limits.", "why": "x"}),
                      json.dumps({"slot": "generic_who", "text": "A worse instruction text here.", "why": "y"}),
                      "not json"])
    scores = {"default": 5}

    def evaluate(slots):
        v = 7 if slots["read"].startswith("Better") and slots["generic_who"] == OP.TM.SLOTS["generic_who"] else \
            4 if not slots["read"].startswith("Better") else 6
        return (scores["default"] if slots == OP.default_slots("B") else v), [{"request_id": "tr-1-known-F",
                                                                              "valid": False, "failed": ["x"]}]
    out = OP.optimize("B", lambda p: next(proposals), evaluate, reqs, rounds=3)
    assert out["final_valid"] == 7 and set(out["accepted"]) == {"read"}
    assert [h.get("kept") for h in out["history"][1:]] == [True, False, None]
    with pytest.raises(ValueError):
        OP.optimize("B", lambda p: "", evaluate, {"tr-2-new_parts-HA": {"request_id": "tr-2-new_parts-HA",
                                                                        "set": "new_parts"}})


def test_overrides_reach_team_and_reader():
    spec = TM.build_team(C.reference(), False, {"read": "CUSTOM READING RULE."})
    assert "CUSTOM READING RULE." in spec["agents"][0]["system_prompt"]
    system, _ = R.prompt(C.reference(), PUB, "CUSTOM READER.")
    assert system.startswith("CUSTOM READER.")


def test_analysis_bootstrap_and_stop_rule(tmp_path, monkeypatch):
    from recover.dyn import analyze as AN
    monkeypatch.setattr(AN, "RUNS", tmp_path)
    monkeypatch.setattr(AN, "OUT", tmp_path)
    monkeypatch.setattr(AN, "BOOT", 2000)
    rows = {"B": [], "E": []}
    for i in range(20):
        for st in ("known", "new_limits"):
            rid = f"tr-{i:04d}-{st}-X"
            rows["B"].append({"request_id": rid, "set": st, "status": "ok", "valid": i % 2 == 0})
            rows["E"].append({"request_id": rid, "set": st, "status": "ok", "valid": i % 4 != 3})
    for s, rs in rows.items():
        (tmp_path / f"lab_{s}_dev.jsonl").write_text("\n".join(json.dumps(r) for r in rs))
    out = AN.analyze("lab", "dev", ["B", "E"], [("E", "B")])
    assert out["systems"]["B"]["valid"]["known"]["mean"] == 0.5
    d = out["paired"]["E-B"]["headline"]
    assert d["mean"] == 0.25 and d["routes"] == 20 and d["ci95"][0] <= 0.25 <= d["ci95"][1]
    assert out["stop_rule"]["b_pass"] is True and out["stop_rule"]["a_attr_recall"] is None
    assert out["stop_rule"]["decision"].startswith("not evaluable")
