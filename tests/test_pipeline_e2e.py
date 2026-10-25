"""Whole pipeline on 3 tasks per split with the scripted LLM (no API calls, SQLite)."""
from recover import config, pipeline
from recover.memory.store import Store
from recover.tasks import checker


def test_end_to_end(scripted_llm):
    store = Store()
    store.reset()
    pipeline.main(["data", "--tasks", "3"])
    for s in store.get_scenarios():   # the scripted planner proposes the oracle plan for each table
        scripted_llm[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
    for split in ("train", "heldout"):
        for stage in ("initial", "encode", "changes"):
            pipeline.main([stage, "--split", split, "--workers", "2"])
        for ch in store.get_changes():   # after a change, propose the oracle plan for the new table
            s = next(x for x in store.get_scenarios() if x.scenario_id == ch.scenario_id)
            from recover.tasks.generator import spec_after
            scripted_llm[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))
        pipeline.main(["bank", "--split", split, "--workers", "2"])
    pipeline.main(["bank", "--split", "train", "--actions", "existing_team", "--reps", "1", "--workers", "2"])
    pipeline.main(["baselines", "--workers", "2"])
    pipeline.main(["fidelity", "--n", "2", "--workers", "2"])
    pipeline.main(["memory2", "--workers", "2"])
    pipeline.main(["ablations", "--variant", "summarized,solo", "--workers", "2"])

    runs = store.get_runs("initial")
    assert runs and all(r["valid"] for r in runs)
    replays = store.get_replays()
    assert {r["action"] for r in replays} >= set(config.ACTIONS) | {"existing_team"}
    for r in replays:
        if r["action"] in ("retrieve_validate", "revise_validate"):
            assert r["success"], r["key"]          # scripted team always recovers
    from recover.analysis import run_analysis
    report = run_analysis(store, seeds=1)
    assert report["heldout_contexts"] > 0
    assert set(report["sources"]) == {"v1", "v2", "gold"}
    assert "learned_mealy" in report["sources"]["v1"]["learned"]
    assert any(k.startswith("summarized|") for k in report["ablations"])
    assert report["gates"]["fidelity"]["restored_same_plan_as_original"] == 1.0
