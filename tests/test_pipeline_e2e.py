"""Whole second-pass protocol on a few tasks with the scripted LLM (no API calls, SQLite)."""
import json

import pytest

from recover import config, figures, freeze, pipeline
from recover.memory.store import Store
from recover.tasks import checker
from recover.tasks.generator import spec_after


def _script_plans(store, scripted_llm):
    scen = {s.scenario_id: s for s in store.get_scenarios()}
    for s in scen.values():
        scripted_llm[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
    for ch in store.get_changes():
        s = scen[ch.scenario_id]
        scripted_llm[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))


def _collect(store, scripted_llm, split):
    _script_plans(store, scripted_llm)
    for stage in ("initial", "encode", "changes"):
        pipeline.main([stage, "--split", split, "--workers", "2"])
    _script_plans(store, scripted_llm)
    pipeline.main(["bank", "--split", split, "--workers", "2"])
    pipeline.main(["memory2", "--split", split])


def test_protocol_end_to_end(scripted_llm, tmp_path):
    store = Store()
    store.reset()
    pipeline.main(["data", "--tasks", "3"])

    # the final split is locked before the freeze, at every entry point
    for stage in ("initial", "bank"):
        with pytest.raises(freeze.ProtocolError):
            pipeline.main([stage, "--split", "final"])
    with pytest.raises(freeze.ProtocolError):
        pipeline.main(["baselines"])
    assert not store.get_runs("initial")

    _collect(store, scripted_llm, "train")
    pipeline.main(["bank", "--split", "train", "--actions", "existing_team", "--reps", "1", "--workers", "2"])
    pipeline.main(["fidelity", "--n", "2", "--workers", "2"])
    pipeline.main(["tune"])
    assert config.TUNED_PATH.exists()
    pipeline.main(["freeze", "--note", "test"])

    # a settings change after the freeze re-locks the final split
    old = config.LAMBDA
    config.LAMBDA = 0.5
    with pytest.raises(freeze.ProtocolError, match="changed since the freeze"):
        pipeline.main(["initial", "--split", "final"])
    config.LAMBDA = old

    _collect(store, scripted_llm, "final")
    pipeline.main(["baselines", "--workers", "2"])
    from recover.analysis import run_final
    report = run_final(store, seeds=2)
    assert report["final_contexts"] > 0 and set(report["sources"]) == {"encoder", "gold"}
    assert "learned_mealy" in report["sources"]["encoder"]["learned"]
    assert "overhead_sensitivity" in report["sources"]["encoder"]
    assert "supported" in report["primary"]
    assert not {s.route for s in store.get_scenarios("train")} & {s.route for s in store.get_scenarios("final")}

    # every figure renders from the saved report alone
    first = json.loads((config.ROOT / "experiments" / "results_first_pass.json").read_text())
    saved = json.loads((config.DATA_DIR / "results" / "final_report.json").read_text())
    pngs = figures.render(saved, first, tmp_path / "figs")
    assert len(pngs) == len(figures.ALL)

    # the sealed analysis can only run once
    with pytest.raises(freeze.ProtocolError, match="only run once"):
        pipeline.main(["final", "--seeds", "2"])
    config.TUNED_PATH.unlink()
