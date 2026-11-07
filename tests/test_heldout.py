"""Held-out protocol end to end with the stand-in team (no API calls): guards, stages, sealed analysis, outputs."""
import csv
import json
import random

import pytest

import standin
from recover import heldout
from recover.data.travelplanner import Task
from recover.memory.store import Store
from recover.tasks import checker
from recover.tasks.generator import build_pair, spec_after
from standin import FLIGHTS

PREREG = {
    "data": {"n_train_tasks": 6, "n_final_tasks": 4, "route_list_sha": {}, "sha256": {}},
    "primary_metric": "J", "primary_policy": "argmin", "primary_contrast": "cost_random",
    "primary_hypothesis": "decision minus cost_random AUC < 0", "acquisition_seeds": 2, "learner_training_seeds": 2,
    "budget_fractions": [0.2, 0.5], "cpu_usd_per_hour": 0.05, "replicates": 2, "existing_team_replicates": 2,
    "pilot_rule": {"pairs": 2, "min_successes": 1},
    "ablations": {"context": {"n_tasks": 1, "variants": ["summarized", "role_scoped"]}, "single_agent": {"n_tasks": 1}},
    "spending_cap_usd": 5.0,
}


def _scenarios(split, n, seed):
    rng = random.Random(seed)
    out = []
    for i in range(n):
        flights = [dict(f, Price=f["Price"] + rng.randrange(0, 40, 5)) for f in FLIGHTS]
        pair = build_pair(Task(f"{split}-{i}", f"O{split}{i}", f"D{i}", "2022-03-10", flights), split, rng,
                          ["deadline", "budget", "companion"][i % 3])
        out += pair or []
    return out


@pytest.fixture
def proto(tmp_path, monkeypatch):
    monkeypatch.setattr(heldout, "HDIR", tmp_path / "heldout")
    (tmp_path / "heldout").mkdir()
    (tmp_path / "heldout" / "preregistration.json").write_text(json.dumps(PREREG))
    standin.install(monkeypatch)
    standin.PLAN.clear(), standin.FAULTS.clear()
    store = Store(f"sqlite:///{tmp_path}/h.db")
    train, final = _scenarios("train", 6, 1), _scenarios("final", 4, 2)
    for s in train + final:
        standin.PLAN[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
    import recover.tasks.generator as gen
    original = gen.generate_changes

    def with_answers(s, plan):
        out = original(s, plan)
        for ch in out:
            standin.PLAN[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))
        return out
    monkeypatch.setattr(gen, "generate_changes", with_answers)
    return store, train, final, monkeypatch


def _ready(monkeypatch):
    monkeypatch.setattr(heldout, "audit", lambda store=None, run_tests=False: {
        "ready": True, "checks": [], "commit": "test", "model_config": {}, "dataset": {}, "date": "test",
        "fingerprint": heldout.fingerprint()})


def test_pending_decisions_block_the_freeze_and_paid_stages(proto):
    store, train, _, mp = proto
    pre = dict(PREREG, primary_metric="PENDING: J or success")
    heldout._p("preregistration.json").write_text(json.dumps(pre))
    assert "primary_metric" in heldout._pending(pre)
    with pytest.raises(heldout.ProtocolError, match="not ready"):
        heldout.freeze("x", store)
    with pytest.raises(heldout.ProtocolError, match="locked"):
        heldout.run_stage(store, "train", train, pre)


def test_full_protocol_runs_once_and_reports_everything(proto):
    store, train, final, mp = proto
    _ready(mp)
    heldout.freeze("test", store)
    heldout.run_stage(store, "train", train, PREREG, workers=2)
    heldout.run_stage(store, "final", final, PREREG, workers=2)
    R = heldout.analyze(store, workers=1)
    for section in ("protocol", "primary", "acquisition_cost", "systems", "paired", "oracle_gap", "replay_variance",
                    "errors", "memory", "ablations", "not_supported", "claims"):
        assert section in R
    assert R["primary"]["comparison"] == "model_argmin:decision_minus_cost_random"
    table = R["systems"]["table"]
    for k in ("always_continue", "existing_team", "dependency_rule", "full_history", "living_spec", "learned_flat",
              "learned_compact", "oracle_cross_fit"):
        assert k in table and table[k]["success"] is not None
    assert R["errors"]["identity_violations"] == 0 and R["errors"]["evaluator_access"]["flagged"] == 0
    assert any(k.startswith("summarized|") for k in R["ablations"])
    assert R["protocol"]["final_records"] > 0 and R["protocol"]["train_records"] > 0
    out = heldout._p("results")
    for name in ("report.json", "systems.csv", "acquisition_curves.csv", "claims.csv"):
        assert (out / name).exists()
    assert (heldout._p("figures") / "outcome_vs_acquisition_cost.png").exists()
    with open(out / "claims.csv") as f:
        rows = list(csv.DictReader(f))
    assert rows[0]["type"] == "confirmatory (primary)" and sum(r["type"].startswith("confirmatory") for r in rows) == 1
    with pytest.raises(heldout.ProtocolError, match="once"):
        heldout.analyze(store, workers=1)


def test_any_change_after_the_freeze_locks_the_run(proto):
    store, train, _, mp = proto
    _ready(mp)
    heldout.freeze("test", store)
    real = heldout.fingerprint()
    mp.setattr(heldout, "fingerprint", lambda: {**real, "files": {**real["files"], "recover/learn/acquire.py": "edited"}})
    with pytest.raises(heldout.ProtocolError, match="acquire.py"):
        heldout.run_stage(store, "train", train, PREREG)
    mp.setattr(heldout, "fingerprint", lambda: real)
    heldout._p("preregistration.json").write_text(json.dumps(dict(PREREG, acquisition_seeds=3)))
    with pytest.raises(heldout.ProtocolError, match="preregistration"):
        heldout.run_stage(store, "train", train, PREREG)


def test_plan_cost_and_pending_scan():
    p = heldout.plan_cost(150, 150)
    assert p["total_usd"] == pytest.approx(p["train_usd"] + p["final_usd"] + p["ablations_usd"], abs=0.02)
    assert heldout._pending({"a": {"b": "PENDING: x"}, "c": ["ok", "PENDING y"]}) == ["a.b", "c[1]"]
