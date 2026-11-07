"""Learning pipeline: records, leakage, unexecuted actions, save/load, fallbacks, compact memory, online execution.
Banks come from the scripted stand-in (tests/standin.py) or are synthetic; nothing here measures LLM agents."""
import copy
import importlib.util
import json
import random
from pathlib import Path

import numpy as np
import pytest

import standin
from recover import config
from recover.learn import policy as pol
from recover.learn import train
from recover.learn.policy import FALLBACK, CompactController, CompactMemory, LearnedPolicy, load_bundle, save_bundle
from recover.learn.records import FEATURES, harness_records, load_records, save_records, train_c0
from recover.memory.state import compute_predicates, observe_change
from recover.memory.store import Store
from recover.runtime import harness
from recover.tasks import checker

_spec = importlib.util.spec_from_file_location("standin_demo", Path(__file__).parent.parent / "experiments" / "standin_demo.py")
demo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(demo)


@pytest.fixture(scope="module")
def bank(tmp_path_factory):
    d = tmp_path_factory.mktemp("bank")
    with pytest.MonkeyPatch.context() as mp:
        standin.install(mp)
        standin.PLAN.clear(), standin.FAULTS.clear()
        store = Store(f"sqlite:///{d}/bank.db")
        demo.build(store, n_tasks=14, seed=1, noise=0.15, install=False)
        rows, manifest = harness_records(store)
    return store, rows, manifest, d


def _ctx_index(store):
    ckpts = {c["checkpoint_id"]: c for c in store.get_checkpoints()}
    changes = {c.change_id: c for c in store.get_changes()}
    out = {}
    for ck in ckpts.values():
        for ch in changes.values():
            if ch.scenario_id == ck["scenario_id"]:
                out[harness._sha([ck["checkpoint_id"], ch.change_id])[:16]] = (ck, ch)
    return out


# -- records ----------------------------------------------------------------------------------------------------------
def test_records_are_complete_and_hide_every_hidden_label(bank):
    store, rows, manifest, _ = bank
    ok = [o for o in store.get_outcomes() if o["data"].get("kind") == "branch" and o["data"]["status"] == "ok"]
    assert manifest["n"] == len(rows) == len(ok) > 100
    for key in ("group", "checkpoint", "branch", "visible", "action", "continuation", "rep", "outcome", "target"):
        assert all(key in r for r in rows)
    hidden = {"plan_valid_after", "feasible_after", "harmless", "change_type", "variant", "pair_type"}
    for s in store.get_scenarios():
        hidden |= {s.scenario_id, s.pair_id, f"-{s.variant}"}
    hidden |= {c.change_id for c in store.get_changes()}
    blob = json.dumps(rows)
    assert not [t for t in hidden if t in blob]


def test_features_are_the_decision_time_view_and_ignore_outcomes_and_labels(bank):
    store, rows, _, _ = bank
    idx = _ctx_index(store)
    by_ctx = {}
    for r in rows:
        by_ctx.setdefault(r["context"], set()).add(json.dumps(r["visible"]["predicates"], sort_keys=True))
    assert all(len(v) == 1 for v in by_ctx.values())         # every action/replicate of a context: identical state
    for ctx, (ck, ch) in list(idx.items())[:10]:
        view = harness.decision_view(ck, ch)
        flipped = copy.deepcopy(ch)
        flipped.plan_valid_after, flipped.feasible_after = not ch.plan_valid_after, not ch.feasible_after
        assert harness.decision_view(ck, flipped)["working_state"] == view["working_state"]
        rec = next(r for r in rows if r["context"] == ctx)
        assert rec["visible"]["predicates"] == view["working_state"]
        assert view["plan"] == ck["plan"]                      # the plan in force before the change
        assert not ({"output", "path", "trace", "success", "usd", "completed"} & set(view))   # nothing from after


def test_unexecuted_actions_are_missing_not_failures(bank):
    store, rows, _, _ = bank
    ctx = rows[0]["context"]
    pruned = [r for r in rows if not (r["context"] == ctx and r["action"] == "revise_validate")]
    assert not any(r["context"] == ctx and r["action"] == "revise_validate" for r in pruned)
    c = CompactController().fit(pruned)
    assert c.excluded_incomplete == 1 and c.n_contexts == len({r["context"] for r in rows}) - 1
    p = LearnedPolicy().fit(pruned)
    assert p.n_train == len(pruned)                          # no synthetic zero-success rows were added


def test_failed_branches_and_diagnostic_checkpoints_are_excluded_and_counted(bank, tmp_path):
    store, rows, _, _ = bank
    ck = store.get_checkpoints()[0]
    ch = next(c for c in store.get_changes() if c.scenario_id == ck["scenario_id"])
    scen = next(s for s in store.get_scenarios() if s.scenario_id == ck["scenario_id"])
    with pytest.MonkeyPatch.context() as mp:
        standin.install(mp)
        standin.FAULTS["planner_raise"] = 1
        harness.run_branch(store, ck, scen, ch, "revise_validate", rep=9)
        standin.FAULTS.clear()
    again, manifest = harness_records(store)
    assert len(again) == len(rows) and manifest["excluded"].get("status:error") == 1


def test_c0_uses_train_pool_only():
    base = {("train", False): [1.0, 2.0, 3.0]}
    assert train_c0(base) == train_c0({**base, ("train", True): [99.0], ("final", False): [99.0]}) == 2.0


def test_learning_refuses_non_train_records(bank):
    rows = copy.deepcopy(bank[1][:5])
    rows[0]["group"]["split"] = "final"
    with pytest.raises(ValueError, match="train split only"):
        train.evaluate(rows)


# -- predictor ---------------------------------------------------------------------------------------------------------
def test_predictor_fallbacks_for_missing_unseen_and_ambiguous(bank):
    rows = bank[1]
    p = LearnedPolicy().fit(rows)
    view = {"working_state": dict(rows[0]["visible"]["predicates"])}
    if p.reads():
        missing = {"working_state": {k: v for k, v in view["working_state"].items() if k != p.reads()[0]}}
        assert p.decide(missing) == (FALLBACK, {"reason": "missing", "missing": [p.reads()[0]]})
    strict = LearnedPolicy(min_support=10 ** 6).fit(rows)
    assert strict.decide(view)[1]["reason"] in ("unseen", "missing")
    unsure = LearnedPolicy(min_confidence=1.01, min_support=0).fit(rows)
    assert unsure.decide(view)[0] == FALLBACK and unsure.decide(view)[1]["reason"] == "ambiguous"


def test_save_load_round_trip_and_refusals(bank, tmp_path, monkeypatch):
    rows = bank[1]
    bundle = train.fit_bundle(rows)
    manifest = save_bundle(bundle, tmp_path / "m", {"data_note": "test"})
    assert save_bundle(bundle, tmp_path / "m2", {"data_note": "test"})["model_id"] == manifest["model_id"]
    loaded, man = load_bundle(tmp_path / "m")
    views = [{"working_state": r["visible"]["predicates"]} for r in rows[::7]]
    for name in bundle:
        assert [bundle[name].decide(v) for v in views] == [loaded[name].decide(v) for v in views]
    (tmp_path / "m" / "manifest.json").write_text(json.dumps({**man, "features": FEATURES[:-1]}))
    with pytest.raises(ValueError, match="features"):
        load_bundle(tmp_path / "m")
    monkeypatch.setattr(pol, "predicate_code_hash", lambda: "changed")
    with pytest.raises(ValueError, match="predicate_code"):
        load_bundle(tmp_path / "m2")
    (tmp_path / "m2" / "model.pkl").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="does not match"):
        load_bundle(tmp_path / "m2")


# -- compact memory -----------------------------------------------------------------------------------------------------
def test_compact_memory_is_online_executable_from_chronological_prefixes(bank):
    store, rows, _, _ = bank
    idx = _ctx_index(store)
    for ctx, (ck, ch) in idx.items():
        records = ck["memory"]["records"]
        assert all(r["session"] <= 2 for r in records)       # memory before the change only
        table0, obs = checker.load_table(ck["table"]), observe_change(ch)
        full = compute_predicates(records, ck["plan"], table0, obs)
        mem = CompactMemory(FEATURES)                          # retaining everything reproduces the batch state
        prefix_states = []
        for session in (1, 2):
            for r in [r for r in records if r["session"] == session]:
                mem.observe(r)
            prefix_states.append(mem.size())
        assert mem.predicates(ck["plan"], table0, obs) == full
        assert prefix_states[0] <= prefix_states[1] <= len(records)
        for retained in (["delay_after_limit"], ["aff_budget_strict", "any_window"], ["hits_plan"]):
            m = CompactMemory(retained)
            for r in sorted(records, key=lambda r: r["session"]):
                m.observe(r)
            assert m.predicates(ck["plan"], table0, obs) == {p: full[p] for p in retained}
            assert m.size() <= 2 * len(ck["identity"]["users"]) + 1
        assert CompactMemory(["hits_plan", "chg_cancel"]).size() == 0   # change/plan predicates need no memory slot


def test_compact_controller_runs_online_and_reads_only_retained_predicates(bank):
    store, rows, _, _ = bank
    c = CompactController(kappa=0.0).fit(rows)
    for ctx, (ck, ch) in list(_ctx_index(store).items())[:20]:
        view = harness.decision_view(ck, ch)
        online, state, slots = c.online(ck["memory"]["records"], ck["plan"], checker.load_table(ck["table"]),
                                        observe_change(ch))
        assert online == c.decide(view)[0] and set(state) == set(c.used)
        noisy = {p: (v if p in c.used else random.Random(p).random() < 0.5) for p, v in view["working_state"].items()}
        assert c.decide({"working_state": noisy})[0] == c.decide(view)[0]   # unretained predicates are never read


def _synthetic(n_tasks, best, noise=0.0, seed=0, reps=2):
    """Records whose loss depends on predicates through `best(x) -> action`; others cost +0.4 (and 0.1 per run)."""
    rng = np.random.RandomState(seed)
    rows = []
    for t in range(n_tasks):
        for h in range(4):
            x = {p: bool(rng.rand() < 0.5) for p in FEATURES}
            for a in config.ACTIONS:
                for rep in ([1] if a == "continue" else range(1, reps + 1)):
                    J = (0.0 if a == best(x) else 0.4) + (0.0 if a == "continue" else 0.1) + rng.normal(0, noise)
                    rows.append({"context": f"t{t}h{h}", "group": {"task": f"t{t}", "split": "train", "dev": False},
                                 "visible": {"predicates": x}, "action": a, "rep": rep,
                                 "checkpoint": {"id": f"k{t}h{h}", "encoder_usd": 0.0},
                                 "target": {"J": J, "U": float(J < 0.3), "c0_usd": 1.0}, "outcome": {"usd": 0.001}})
    return rows


def test_compact_splits_only_on_evidence_and_charges_memory():
    signal = lambda x: "revise_validate" if x["hits_plan"] else "continue"
    c = CompactController().fit(_synthetic(60, signal))
    assert c.used == ["hits_plan"] and all(leaf["status"] == "resolved" for leaf in c.leaves)
    assert CompactController(kappa=1.0).fit(_synthetic(60, signal)).used == []            # memory too expensive
    noise_only = CompactController().fit(_synthetic(60, lambda x: "continue", noise=0.3))
    assert noise_only.used == [] and not any(t["accepted"] for t in noise_only.tests)


def test_compact_finds_an_interaction_by_lookahead():
    xor = lambda x: "revise_validate" if x["chg_fee"] != x["fee_over_limit"] else "continue"
    c = CompactController().fit(_synthetic(80, xor))
    assert set(c.used) == {"chg_fee", "fee_over_limit"}
    assert len(c.used) <= config.MEMORY_BUDGET


def test_indistinguishable_histories_use_retrieval_not_an_impossible_split():
    rows = _synthetic(40, lambda x: "continue")
    secret = {c: random.Random(c).random() < 0.5 for c in {r["context"] for r in rows}}   # unobservable need
    for r in rows:
        best = "revise_validate" if secret[r["context"]] else "continue"
        r["target"]["J"] = (0.0 if r["action"] == best else 0.4) + (0.0 if r["action"] == "continue" else 0.1)
    c = CompactController().fit(rows)
    assert c.used == [] and c.leaves[0]["status"] == "indistinguishable" and c.leaves[0]["action"] == FALLBACK


# -- flat controls and commands ----------------------------------------------------------------------------------------
def test_flat_controls_share_records_actions_and_budget(bank):
    b = train.fit_bundle(bank[1])
    assert b["flat_k"].memory_size() <= config.MEMORY_BUDGET
    assert set(b["flat_same"].reads()) <= set(b["compact"].used)
    assert {p.n_train for k, p in b.items() if k != "compact"} == {len(bank[1])}


def test_cli_records_evaluate_fit_decide(bank, tmp_path, capsys, monkeypatch):
    store, rows, manifest, d = bank
    path = tmp_path / "records.jsonl"
    save_records(rows, manifest, path)
    assert load_records(path) == rows
    train.main(["evaluate", "--records", str(path), "--folds", "3"])
    ev = json.loads(capsys.readouterr().out)
    assert "grouped_cv" in ev and "oracle_cross_fit" in ev["grouped_cv"]["systems"]
    train.main(["fit", "--records", str(path), "--out", str(tmp_path / "model"), "--note", "stand-in"])
    man = json.loads(capsys.readouterr().out)
    assert man["records"]["records_sha"] == manifest["records_sha"] and man["data_note"] == "stand-in"
    monkeypatch.setattr("recover.memory.store.config.DB_URL", f"sqlite:///{d}/bank.db")
    change = store.get_changes()[0].change_id
    train.main(["decide", "--model", str(tmp_path / "model"), "--change-id", change, "--records", str(path)])
    out = json.loads(capsys.readouterr().out)
    assert out["compact"]["action"] == out["compact_online"]["action"] and out["observed"]


def test_legacy_records_from_pass2_pipeline_tables(scripted_llm):
    """Arya's pass-1/2 database layout (runs, replay_results, working_states) converts to the same record schema."""
    from recover import pipeline
    from recover.learn.records import legacy_records
    from test_pipeline_e2e import _collect
    store = Store()
    store.reset()
    pipeline.main(["data", "--tasks", "3"])
    _collect(store, scripted_llm, "train")
    rows, manifest = legacy_records(store)
    assert rows and {r["action"] for r in rows} <= set(config.ACTIONS) and manifest["c0_usd"] > 0
    blob = json.dumps(rows)
    assert not [s.scenario_id for s in store.get_scenarios() if s.scenario_id in blob]
    states = store.get_working_states()
    pairs = [(r["visible"]["predicates"], states[c.change_id]["predicates"]) for c in store.get_changes()
             if c.change_id in states for r in rows
             if r["context"] == harness._sha([f"initial:{c.scenario_id}", c.change_id])[:16]]
    assert len(pairs) == len(rows) and all(a == b for a, b in pairs)   # the stored decision-time working state
    LearnedPolicy().fit(rows)
