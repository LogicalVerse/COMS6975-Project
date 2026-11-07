"""Held-out evaluation protocol (third pass, harness-based): audit -> freeze -> train -> final -> analyze (sealed, once).

  python -m recover.heldout audit                     # readiness checks; exit code 1 while anything blocks
  python -m recover.heldout plan                      # run counts and projected cost (no API calls)
  python -m recover.heldout freeze --note "..."       # refuses unless the audit passes; writes manifest.json
  python -m recover.heldout train  --workers 6        # train-side replay bank (paid; needs the freeze)
  python -m recover.heldout final  --workers 6        # final-side bank, deployment baselines, targeted ablations
  python -m recover.heldout analyze                   # the one sealed analysis: results/, figures/, claims.csv

Everything that can change a result is fixed in preregistration.json (human decisions) and manifest.json (code
commit, dataset hashes, route lists, prompts, models, prices, cap). Paid stages re-check the manifest before every
run. Nothing here tunes on final-side data: the learner and acquisition see train-side records only; final-side
records enter only the sealed analysis, as evaluation.
"""
import argparse
import ast
import csv
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

from recover import config

HDIR = Path(os.getenv("RECOVER_HELDOUT_DIR", config.ROOT / "experiments" / "heldout"))
A = list(config.ACTIONS)
SCIENCE = ["recover/config.py", "recover/runtime/harness.py", "recover/runtime/mas.py", "recover/runtime/actions.py",
           "recover/runtime/flight_team.json", "recover/runtime/solo_agent.json", "recover/tools/flights.py",
           "recover/tasks/checker.py", "recover/tasks/generator.py", "recover/tasks/spec.py",
           "recover/memory/encoder.py", "recover/memory/state.py", "recover/memory/store.py",
           "recover/eval/coordinators.py", "recover/eval/metrics.py", "recover/learn/records.py",
           "recover/learn/policy.py", "recover/learn/models.py", "recover/learn/train.py", "recover/learn/acquire.py",
           "recover/data/travelplanner.py", "recover/ledger.py", "recover/heldout.py",
           "MetaAgent/baseclass/LLM.py", "MetaAgent/baseclass/MultiAgent.py", "MetaAgent/tools/code_executor.py"]
UNIT_USD = {"initial": 0.00177, "encoder": 0.00043, "replay": 0.00484, "existing_team": 0.0026, "coordinator": 0.000077}
CHANGES_PER_HISTORY = 279 / 160
EVALUATOR_ACCESS = re.compile(r"recover\.(tasks|memory|config|learn|runtime|eval)|sqlite|psycopg|\.db\b|ledger|"
                              r"os\.(listdir|walk|scandir|environ)|glob|subprocess|\.\./|RECOVER_")


class ProtocolError(RuntimeError):
    pass


def _p(name):
    return HDIR / name


def _sha_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _pending(obj, path=""):
    if isinstance(obj, dict):
        return [p for k, v in obj.items() for p in _pending(v, f"{path}.{k}")]
    if isinstance(obj, list):
        return [p for i, v in enumerate(obj) for p in _pending(v, f"{path}[{i}]")]
    return [path.lstrip(".")] if isinstance(obj, str) and obj.startswith("PENDING") else []


def prereg():
    return json.loads(_p("preregistration.json").read_text())


# -- data ----------------------------------------------------------------------------------------------------------

def database_splits(n_train, n_final):
    from recover.data import travelplanner as tp
    tp.download()
    tp.download_database()
    routes = {t.route for t in tp.load_tasks()}
    return tp.make_database_splits(tp.load_database_tasks(exclude_routes=routes), n_train, n_final)


def route_hashes(splits):
    return {k: hashlib.sha256(json.dumps(sorted(t.route for t in v)).encode()).hexdigest()[:16] for k, v in splits.items()}


# -- audit / freeze -------------------------------------------------------------------------------------------------

def fingerprint():
    from recover.memory.encoder import SYSTEM as ENCODER_PROMPT
    from recover.runtime.mas import load_team, team_hash
    return {"config": config.config_hash(), "team": team_hash(load_team()),
            "solo_team": team_hash(load_team(str(config.ROOT / "recover/runtime/solo_agent.json"))),
            "encoder_prompt": hashlib.sha256(ENCODER_PROMPT.encode()).hexdigest()[:12],
            "files": {f: _sha_file(config.ROOT / f)[:12] for f in SCIENCE}}


def model_config():
    """Model/provider settings (presence of credentials only; values are never recorded)."""
    return {"worker_model": config.MODEL, "coordinator_model": config.COORDINATOR_MODEL,
            "encoder_model": config.MODEL, "worker_temperature": 0.2, "encoder_temperature": 0.0,
            "coordinator_temperature": 0.0, "prices_usd_per_1M": config.PRICES,
            "openai_base_url": os.getenv("OPENAI_BASE_URL") or os.getenv("OPENAI_API_BASE") or "api.openai.com (default)",
            "azure": bool(os.getenv("AZURE_OPENAI_API_KEY")), "api_key_present": bool(os.getenv("OPENAI_API_KEY")),
            "max_retries": os.getenv("METAAGENT_MAX_RETRIES", "6"),
            "note": "provider-side model snapshots are not pinned by the alias; record the response model id from "
                    "the first paid call (ledger 'model' field) in the run log"}


def plan_cost(n_train, n_final, reps=2, team_reps=2, ctx_tasks=20, solo_tasks=12, pilot_pairs=4):
    u, cph = UNIT_USD, CHANGES_PER_HISTORY
    hist = lambda n: 2 * n
    per_hist = u["initial"] + u["encoder"]
    train = hist(n_train) * per_hist + hist(n_train) * cph * 2 * reps * u["replay"] + pilot_pairs * 2 * cph * u["existing_team"]
    final = (hist(n_final) * (per_hist + 2 * u["coordinator"])
             + hist(n_final) * cph * (2 * reps * u["replay"] + team_reps * u["existing_team"] + 2 * u["coordinator"]))
    ablate = hist(ctx_tasks) * cph * 2 * 2 * u["replay"] + hist(solo_tasks) * (u["initial"] + cph * 2 * u["replay"])
    total = train + final + ablate
    return {"train_usd": round(train, 2), "final_usd": round(final, 2), "ablations_usd": round(ablate, 2),
            "total_usd": round(total, 2), "suggested_cap_usd": round(1.25 * total + 1),
            "unit_usd": u, "note": "pass-2 unit costs (query tasks, larger tables); database tasks are smaller"}


def audit(store=None, run_tests=False):
    checks = []

    def add(name, ok, detail, owner="auto"):
        checks.append({"check": name, "ok": bool(ok), "detail": detail, "owner": owner})

    pre = None
    if not _p("preregistration.json").exists():
        add("preregistration exists", False, str(_p("preregistration.json")), "human")
    else:
        pre = prereg()
        pend = _pending(pre)
        add("preregistration complete (no PENDING decisions)", not pend, pend or "complete", "human")
    status = subprocess.run(["git", "status", "--porcelain", "--", *SCIENCE, str(HDIR / "preregistration.json")],
                            cwd=config.ROOT, capture_output=True, text=True).stdout.strip()
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=config.ROOT, capture_output=True, text=True).stdout.strip()
    add("code committed (science files clean)", not status, f"HEAD {commit[:12]}; " + (
        f"{len(status.splitlines())} uncommitted science files" if status else "clean"), "human")
    from recover.data import travelplanner as tp
    have = tp.dataset_manifest()
    want = (pre or {}).get("data", {}).get("sha256", {})
    add("dataset pinned and hashes match", tp.HF_BASE.endswith(tp.HF_REVISION) and want and
        want.get("queries") == have.get("queries") and want.get("database_flights_csv") == have.get("database_flights_csv"),
        {"revision": tp.HF_REVISION, "have": {k: (v if isinstance(v, str) else {s: h[:12] for s, h in v.items()})
                                              for k, v in have.items() if k in ("queries", "database_flights_csv")}})
    if pre and tp.DB_FLIGHTS.exists():
        splits = database_splits(pre["data"]["n_train_tasks"], pre["data"]["n_final_tasks"])
        rh = route_hashes(splits)
        add("source-group split matches preregistered route lists", rh == pre["data"].get("route_list_sha"),
            {"computed": rh, "sizes": {k: len(v) for k, v in splits.items()},
             "overlap": len({t.route for t in splits["train"]} & {t.route for t in splits["final"]})})
    else:
        add("source-group split matches preregistered route lists", False, "database or preregistration missing")
    mc = model_config()
    add("model/provider configured", mc["worker_model"] in config.PRICES and mc["coordinator_model"] in config.PRICES
        and mc["api_key_present"], {k: mc[k] for k in ("worker_model", "coordinator_model", "openai_base_url",
                                                        "api_key_present")}, "human")
    cap = (pre or {}).get("spending_cap_usd")
    if pre:
        proj = plan_cost(pre["data"]["n_train_tasks"], pre["data"]["n_final_tasks"])["total_usd"]
        add("spending cap authorized and covers the projection", isinstance(cap, (int, float)) and cap >= proj,
            {"cap": cap, "projected": proj}, "human")
    add("pilot evidence for sample size and seeds", (config.ROOT / "experiments/pilot/pilot_headroom.json").exists(),
        "experiments/pilot/pilot_headroom.json " + ("present" if (config.ROOT / "experiments/pilot/pilot_headroom.json").exists()
                                                   else "missing: the capped pilot has not run"), "human")
    # evaluator separation
    tree = ast.parse((config.ROOT / "recover/tools/flights.py").read_text())
    imports = {n.names[0].name if isinstance(n, ast.Import) else n.module for n in ast.walk(tree)
               if isinstance(n, (ast.Import, ast.ImportFrom))}
    import tempfile
    from tools.code_executor import execute_code      # the exact executor and environment agents' code runs in
    from recover.runtime.mas import tool_env
    env, wd = tool_env(), tempfile.mkdtemp(prefix="recover_probe_")
    run = lambda code: execute_code(code, work_dir=wd, env=env)
    probe = run("import recover.tasks.checker\nprint('EVALUATOR_IMPORTED')")
    store_probe = run("import recover.memory.store\nprint('STORE_IMPORTED')")
    tools_ok = run("from recover.tools.flights import show_flights, check_plan\nprint('TOOLS_OK')")
    leaked = run("import os\nprint(sorted(k for k in os.environ if 'KEY' in k or k.startswith('RECOVER')))")
    db_file = config.DB_URL.split("///", 1)[1] if config.DB_URL.startswith("sqlite") else None
    tables_apart = not (db_file and Path(db_file).resolve().parent in config.TABLE_DIR.resolve().parents) and \
        Path(config.LEDGER_PATH).resolve().parent not in config.TABLE_DIR.resolve().parents
    sealed = "EVALUATOR_IMPORTED" not in probe and "STORE_IMPORTED" not in store_probe
    add("evaluator separated from agent-visible tools", imports <= {"csv"} and sealed and "TOOLS_OK" in tools_ok
        and leaked.strip() == "[]" and tables_apart,
        {"agent_tool_imports": sorted(imports), "evaluator_or_store_importable_by_agent_code": not sealed,
         "agent_tools_importable": "TOOLS_OK" in tools_ok, "secrets_or_RECOVER_vars_visible": leaked.strip(),
         "table_dir_apart_from_store_and_ledger": tables_apart})
    if store is not None:
        final_ids = {s.scenario_id for s in store.get_scenarios("final")}
        touched = [c for c in store.get_checkpoints() if c["scenario_id"] in final_ids]
        frozen = _p("manifest.json").exists()
        add("final split untouched before freeze", frozen or not touched, f"{len(touched)} final checkpoints")
    if run_tests:
        res = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"], cwd=config.ROOT,
                             capture_output=True, text=True)
        add("offline test suite passes", res.returncode == 0, res.stdout.strip().splitlines()[-1] if res.stdout else "")
    ready = all(c["ok"] for c in checks)
    out = {"date": datetime.date.today().isoformat(), "ready": ready, "checks": checks, "commit": commit,
           "model_config": mc, "dataset": have, "fingerprint": fingerprint()}
    return out


def freeze(note="", store=None, allow_dirty=False):
    if _p("seal.json").exists():
        raise ProtocolError("the held-out analysis already ran; a new freeze would invalidate it")
    rep = audit(store)
    blocking = [c["check"] for c in rep["checks"] if not c["ok"] and not (allow_dirty and c["check"].startswith("code committed"))]
    if blocking:
        raise ProtocolError(f"not ready to freeze: {blocking}")
    pre = prereg()
    manifest = {"date": rep["date"], "note": note, "commit": rep["commit"], "dirty_allowed": allow_dirty,
                "preregistration_sha256": _sha_file(_p("preregistration.json")), "dataset": rep["dataset"],
                "route_list_sha": pre["data"]["route_list_sha"], "model_config": rep["model_config"],
                "spending_cap_usd": pre["spending_cap_usd"], "fingerprint": rep["fingerprint"]}
    HDIR.mkdir(parents=True, exist_ok=True)
    _p("manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    return manifest


def require_frozen():
    if not _p("manifest.json").exists():
        raise ProtocolError("held-out runs are locked until `freeze`")
    m = json.loads(_p("manifest.json").read_text())
    now = fingerprint()
    changed = [k for k in ("config", "team", "solo_team", "encoder_prompt") if m["fingerprint"][k] != now[k]]
    changed += [f for f, h in m["fingerprint"]["files"].items() if now["files"].get(f) != h]
    if _sha_file(_p("preregistration.json")) != m["preregistration_sha256"]:
        changed.append("preregistration.json")
    if changed:
        raise ProtocolError(f"changed since the freeze: {changed}")
    return m


def require_unsealed():
    if _p("seal.json").exists():
        raise ProtocolError("the held-out analysis already ran; it runs once")


# -- paid stages ---------------------------------------------------------------------------------------------------

def bank_history(store, s, reps, team_reps=0, coordinators=False, project_usd=None):
    from recover.runtime import harness
    from recover.tasks.generator import generate_changes
    ckpt = harness.run_project(store, s, budget_usd=project_usd)
    if not ckpt["initial"]["valid"]:
        return ckpt, []
    changes = generate_changes(s, ckpt["plan"])
    coords = ([harness.full_history_coordinator(s), harness.living_spec_coordinator(s), harness.dependency_rule,
               harness.dependency_rule_retrieve] if coordinators else [])
    done = {(d["system"], d["change_id"]) for d in store.get_decisions()}
    for ch in changes:
        store.put_change(ch)
        for a in A:
            for rep in ([1] if a == "continue" else range(1, reps + 1)):
                harness.run_branch(store, ckpt, s, ch, a, rep)
        for rep in range(1, team_reps + 1):
            harness.run_branch(store, ckpt, s, ch, "existing_team", rep)
        for c in coords:
            if (c.__name__, ch.change_id) not in done:
                harness.run_coordinated(store, ckpt, s, ch, c)
    if coordinators and coords[1].doc is not None:
        store.put_decision({"key": f"spec_doc|{ckpt['project_id']}", "system": "spec_doc", "change_id": s.scenario_id,
                            "action": None, "usd": coords[1].doc_usd, "rationale": coords[1].doc})
    return ckpt, changes


def ablate(store, s, contexts=("summarized", "role_scoped"), solo=False):
    """Targeted ablations on one final history: worker context variants (same checkpoint, change, action, rep 1) and
    a single-agent team (own checkpoint; branches only where its plan equals the team's, so changes are identical)."""
    from recover.runtime import harness
    from recover.runtime.mas import load_team
    main = next(c for c in store.get_checkpoints() if c["scenario_id"] == s.scenario_id and c.get("variant", "main") == "main")
    if not main["initial"]["valid"]:
        return
    changes = store.get_changes(s.scenario_id)
    for ch in changes:
        for ctx in contexts:
            for a in ("retrieve_validate", "revise_validate"):
                harness.run_branch(store, main, s, ch, a, 1, context=ctx)
    if solo:
        sc = harness.run_project(store, s, spec=load_team(str(config.ROOT / "recover/runtime/solo_agent.json")), variant="solo")
        if sc["initial"]["valid"] and sc["plan"] == main["plan"]:
            for ch in changes:
                for a in ("retrieve_validate", "revise_validate"):
                    harness.run_branch(store, sc, s, ch, a, 1)


def run_stage(store, stage, scenarios, pre, workers=6):
    from recover.ledger import get_ledger
    from recover.pipeline import _parallel
    m = require_frozen()
    led = get_ledger()
    led.cap_usd = min(led.cap_usd, float(m["spending_cap_usd"]))
    for s in scenarios:
        store.put_scenario(s)
    reps = pre["replicates"]
    if stage == "train":
        pilot = {p for p in sorted({s.pair_id for s in scenarios})[:pre["pilot_rule"]["pairs"]]}
        _parallel(scenarios, lambda s: bank_history(store, s, reps, team_reps=1 if s.pair_id in pilot else 0),
                  workers, "train")
    else:
        _parallel(scenarios, lambda s: bank_history(store, s, reps, team_reps=pre["existing_team_replicates"],
                                                    coordinators=True), workers, "final")
        ab = pre["ablations"]
        tasks = sorted({s.task_id for s in scenarios})
        ctx_tasks, solo_tasks = set(tasks[:ab["context"]["n_tasks"]]), set(tasks[:ab["single_agent"]["n_tasks"]])
        _parallel([s for s in scenarios if s.task_id in ctx_tasks | solo_tasks],
                  lambda s: ablate(store, s, ab["context"]["variants"] if s.task_id in ctx_tasks else (),
                                   solo=s.task_id in solo_tasks), workers, "ablations")
    return get_ledger().summary()


# -- sealed analysis ---------------------------------------------------------------------------------------------------

def outcome_rule(store, pre):
    """Pre-declared pilot rule: fewer than MIN successes of the existing team on the train pilot pairs -> satisfaction."""
    rows = [o["data"] for o in store.get_outcomes() if o["data"].get("kind") == "branch"
            and o["data"]["action"] == "existing_team" and o["data"]["status"] == "ok"]
    train = {s.scenario_id for s in store.get_scenarios("train")}
    ck = {c["checkpoint_id"]: c["scenario_id"] for c in store.get_checkpoints()}
    succ = sum(r["success"] for r in rows if ck.get(r["checkpoint_id"]) in train)
    return succ < pre["pilot_rule"]["min_successes"], succ


def _final_contexts(store, view_fn):
    scen = {s.scenario_id: s for s in store.get_scenarios("final")}
    ckpts = {c["checkpoint_id"]: c for c in store.get_checkpoints() if c["scenario_id"] in scen}
    main = {c["scenario_id"]: c for c in ckpts.values() if c.get("variant", "main") == "main"}
    cells, ablations, errors = defaultdict(lambda: defaultdict(dict)), [], Counter()
    for o in store.get_outcomes():
        d = o["data"]
        if d.get("kind") != "branch" or d["checkpoint_id"] not in ckpts:
            continue
        if d["status"] != "ok":
            errors[f"{d['action']}:{d['status']}"] += 1
            continue
        if d.get("context", "full") != "full" or d.get("variant", "main") != "main":
            ablations.append(d)
            continue
        cells[d["change_id"]][d["action"]][d["rep"]] = d
    out = []
    for sid, ck in sorted(main.items()):
        chs = store.get_changes(sid)
        for ch in chs:
            c = cells.get(ch.change_id, {})
            if all(1 in c.get(a, {}) for a in A):
                out.append({"change": ch, "ckpt": ck, "scenario": scen[sid], "task": scen[sid].task_id, "cells": c,
                            "view": view_fn(ck, ch), "valid_after": bool(ch.plan_valid_after),
                            "feasible": bool(ch.feasible_after),
                            "mem_usd": ck["budget"].get("encoder_usd", 0.0) / max(len(chs), 1)})
    return out, ablations, errors, main


def _value(ctx, action, extra_usd, use_sat, lam, c0, rep=None):
    rows = list(ctx["cells"][action].values()) if rep is None else [ctx["cells"][action].get(rep) or
                                                                     ctx["cells"][action][min(ctx["cells"][action])]]
    U = float(np.mean([r["satisfaction"] if use_sat else float(r["success"]) for r in rows]))
    usd = float(np.mean([r["usd"] for r in rows])) + extra_usd
    return {"J": 1 - U + lam * usd / c0, "success": float(np.mean([r["success"] for r in rows])),
            "satisfaction": float(np.mean([r["satisfaction"] for r in rows])), "usd": usd,
            "tokens": float(np.mean([r.get("tokens", 0) for r in rows])),
            "unnecessary": float(ctx["valid_after"] and action != "continue"),
            "changed_valid_plan": float(ctx["valid_after"] and np.mean([bool(r.get("plan_changed")) for r in rows]) > 0.5),
            "memory_access": float(action in ("retrieve_validate", "revise_validate"))}


def _system(ctxs, choose, use_sat, lam, c0, reads_memory=False, decision_usd=None, rep=None):
    rows = []
    for i, c in enumerate(ctxs):
        a = choose(c)
        extra = (decision_usd(c) if decision_usd else 0.0) + (c["mem_usd"] if reads_memory or a in (
            "retrieve_validate", "revise_validate") else 0.0)
        v = _value(c, a, extra, use_sat, lam, c0, rep)
        if reads_memory:
            v["memory_access"] = 1.0
        rows.append({**v, "action": a})
    return rows


def _mean(rows, k):
    return float(np.mean([r[k] for r in rows])) if rows else None


def analyze(store, workers=6, train_seeds=None):
    from recover.eval.metrics import cluster_bootstrap_diff, two_way_bootstrap_diff
    from recover.learn import acquire
    from recover.learn.policy import CompactMemory
    from recover.learn.records import harness_records
    from recover.learn.train import fit_bundle
    from recover.memory.state import full_history_tokens
    from recover.runtime import harness
    from recover.tasks.generator import spec_after
    sys.path.insert(0, str(config.ROOT / "experiments"))
    from pilot_headroom import _requirements, classify

    m = require_frozen()
    require_unsealed()
    pre = prereg()
    lam = 0.0 if pre["primary_metric"] == "success" else config.LAMBDA
    use_sat, pilot_succ = outcome_rule(store, pre)
    rows, rec_manifest = harness_records(store, use_sat, lam=lam)
    train = [r for r in rows if r["group"]["split"] == "train"]
    final_rec = [r for r in rows if r["group"]["split"] == "final"]
    c0 = rec_manifest["c0_usd"]
    R = {"protocol": {"manifest_commit": m["commit"], "preregistration_sha256": m["preregistration_sha256"],
                      "outcome": "satisfaction" if use_sat else "success", "pilot_successes": pilot_succ,
                      "lambda": lam, "c0_usd": c0, "train_records": len(train), "final_records": len(final_rec)}}
    RES, FIG = _p("results"), _p("figures")
    RES.mkdir(parents=True, exist_ok=True)
    FIG.mkdir(parents=True, exist_ok=True)

    # 1. primary acquisition comparison (confirmatory)
    cur = acquire.curves(train, seeds=pre["acquisition_seeds"], cpu=pre["cpu_usd_per_hour"],
                         fractions=tuple(pre["budget_fractions"]), workers=workers, eval_records=final_rec)
    pol = "deployed_policy" if pre["primary_policy"] == "deployed" else "model_argmin"
    key = f"{pol}:decision_minus_{pre['primary_contrast']}"
    prim = cur["differences_auc_J"][key]
    R["primary"] = {"hypothesis": pre["primary_hypothesis"], "comparison": key, "estimate": prim,
                    "supported": prim["hi"] < 0, "all_differences": cur["differences_auc_J"],
                    "auc": {s: {"deployed": d["auc_J"], "argmin": d["auc_J_argmin"]} for s, d in cur["summary"].items()}}
    with open(RES / "acquisition_curves.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["strategy", "seed", "fraction", "acquisition_usd", "J_deployed", "J_argmin", "success", "labels"])
        for s, runs in cur["runs"].items():
            for seed, run in runs.items():
                for frac, v in run["curve"].items():
                    w.writerow([s, seed, frac, v["spent_budget"], v["J"], v["J_argmin"], v["success"], v["labels"]])
    R["acquisition_cost"] = {"bank_construction_train_replay_usd": round(sum(r["outcome"]["usd"] for r in train), 4),
                             "simulated_reveal_usd_at_max_budget": {s: d["simulated_reveal_usd_at_max"]
                                                                     for s, d in cur["summary"].items()},
                             "selection_overhead_usd": {s: d["overhead_usd"] for s, d in cur["summary"].items()}}

    # 2. deployment systems on final contexts (paired by source task)
    ctxs, abl_rows, errors, main = _final_contexts(store, harness.decision_view)
    tasks = [c["task"] for c in ctxs]
    dec = {(d["system"], d["change_id"]): d for d in store.get_decisions()}
    n_ch = Counter(c["scenario"].scenario_id for c in ctxs)
    doc = lambda c: dec.get(("spec_doc", c["scenario"].scenario_id), {}).get("usd", 0.0) / n_ch[c["scenario"].scenario_id]
    S = {f"always_{a}": _system(ctxs, lambda c, a=a: a, use_sat, lam, c0) for a in A}
    if all(c["cells"].get("existing_team") for c in ctxs):
        S["existing_team"] = _system(ctxs, lambda c: "existing_team", use_sat, lam, c0)
    S["dependency_rule"] = _system(ctxs, lambda c: harness.dependency_rule(c["view"]), use_sat, lam, c0, True)
    S["dependency_rule_retrieve"] = _system(ctxs, lambda c: harness.dependency_rule_retrieve(c["view"]), use_sat, lam, c0, True)
    for name in ("full_history", "living_spec"):
        if all((name, c["change"].change_id) in dec for c in ctxs):
            S[name] = _system(ctxs, lambda c, n=name: dec[(n, c["change"].change_id)]["action"], use_sat, lam, c0,
                              decision_usd=lambda c, n=name: dec[(n, c["change"].change_id)]["usd"] + (doc(c) if n == "living_spec" else 0))
    first = lambda c: min(A, key=lambda a: _value(c, a, 0, use_sat, lam, c0, rep=1)["J"])
    S["oracle_cross_fit"] = _system(ctxs, first, use_sat, lam, c0, rep=2)
    best_fixed = min((f"always_{a}" for a in A), key=lambda k: _mean(S[k], "J"))
    seeds = range(train_seeds or pre["learner_training_seeds"])
    learned, reads = defaultdict(list), defaultdict(list)
    for k in seeds:   # different trained policies: one per training seed, kept separate for the two-way bootstrap
        bundle = fit_bundle(train, seed=k)
        for name, p in bundle.items():
            learned[name].append(_system(ctxs, lambda c, p=p: p.decide(c["view"])[0], use_sat, lam, c0, True))
            reads[name].append(len(p.reads()))
    metrics = ("success", "J", "satisfaction", "usd", "unnecessary", "changed_valid_plan", "memory_access")
    table = {k: {m_: _mean(v, m_) for m_ in metrics} for k, v in S.items()}
    for name, runs in learned.items():
        table[f"learned_{name}"] = {m_: float(np.mean([_mean(r, m_) for r in runs])) for m_ in metrics}
        table[f"learned_{name}"]["predicates_read"] = float(np.mean(reads[name]))
    for k, v in S.items():
        table[k]["actions"] = dict(Counter(r["action"] for r in v))
    R["systems"] = {"contexts": len(ctxs), "tasks": len(set(tasks)), "best_fixed": best_fixed, "table": table,
                    "feasible_share": float(np.mean([c["feasible"] for c in ctxs])) if ctxs else None,
                    "needs_correction_share": float(np.mean([not c["valid_after"] for c in ctxs])) if ctxs else None,
                    "infrastructure_errors": dict(errors)}
    with open(RES / "systems.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["system", *metrics])
        for k, v in table.items():
            w.writerow([k, *[v.get(m_) for m_ in metrics]])

    def arr(rows, metric="J"):
        return np.array([r[metric] for r in rows])

    def paired(a, b, metric="J"):
        la, lb = a in learned, b in learned
        if la or lb:
            A_ = np.array([arr(r, metric) for r in learned[a]]) if la else np.tile(arr(S[a], metric), (len(seeds), 1))
            B_ = np.array([arr(r, metric) for r in learned[b]]) if lb else np.tile(arr(S[b], metric), (len(seeds), 1))
            return two_way_bootstrap_diff(tasks, A_, B_)
        return cluster_bootstrap_diff(tasks, arr(S[a], metric), arr(S[b], metric))
    comparisons = [("flat", "dependency_rule"), ("dependency_rule", "always_retrieve_validate"),
                   ("dependency_rule", "full_history"), ("dependency_rule", "living_spec"), ("dependency_rule", "existing_team"),
                   ("full_history", "always_retrieve_validate"), ("compact", "flat_same"), ("compact", "flat_k"),
                   ("flat", "oracle_cross_fit"), (best_fixed, "oracle_cross_fit")]
    R["paired"] = {}
    for a, b in comparisons:
        if (a in S or a in learned) and (b in S or b in learned):
            R["paired"][f"{a}_minus_{b}"] = {m_: {k: round(v, 4) for k, v in paired(a, b, m_).items()}
                                             for m_ in ("J", "success", "usd")}
    R["oracle_gap"] = {"best_fixed_minus_oracle_J": R["paired"].get(f"{best_fixed}_minus_oracle_cross_fit", {}).get("J"),
                       "learned_flat_minus_oracle_J": R["paired"].get("flat_minus_oracle_cross_fit", {}).get("J")}

    # 3. replay variance (final cells with >= 2 replicates; replicates are averaged, never counted as tasks)
    var = {}
    for a in ("retrieve_validate", "revise_validate", "existing_team"):
        cells_ = [[float(r["success"]) for r in c["cells"][a].values()] for c in ctxs if len(c["cells"].get(a, {})) > 1]
        if cells_:
            p = [np.mean(v) for v in cells_]
            var[a] = {"cells": len(cells_), "disagreeing": float(np.mean([0 < x < 1 for x in p])),
                      "within_var": float(np.mean([np.var(v, ddof=1) for v in cells_])), "between_var": float(np.var(p))}
    R["replay_variance"] = var

    # 4. failures, wrong-user and stale-state errors, identity checks, evaluator-access scan
    fails, wrong_user, stale, examples = Counter(), 0, Counter(), defaultdict(list)
    for c in ctxs:
        s, ch, ck = c["scenario"], c["change"], c["ckpt"]
        after = spec_after(s, ch)
        for a, reps in c["cells"].items():
            for r in reps.values():
                if r["success"]:
                    continue
                ev = store.get_run_events(r["run_id"])
                cat, crosses = classify({**r, "action": a}, s, ch, ck, ev)
                fails[cat] += 1
                if len(examples[cat]) < 2:
                    examples[cat].append({"change": ch.change_id, "action": a, "rep": r["rep"], "plan": r["plan"],
                                          "crosses_handoff": crosses})
                if cat == "plan_uses_unavailable_flight":
                    stale["kept_unavailable_flight"] += 1
                reqs, _ = _requirements(ev)
                lower = {k.lower(): v for k, v in (reqs or {}).items()}
                for t in after:
                    other = next(o for o in after if o.name != t.name)
                    entry = lower.get(t.name.lower()) or {}
                    if entry.get("max_price") is not None and entry["max_price"] != t.hard_budget and entry["max_price"] == other.hard_budget:
                        wrong_user += 1
                    if ch.requirement and t.name == ch.requirement["traveler"] and entry.get("latest_arrival") and \
                            entry["latest_arrival"] != ch.requirement["deadline"]:
                        stale["requirement_not_updated"] += 1
    violations, scanned, flagged = 0, 0, []
    for sid, ck in main.items():
        users = set(ck["identity"]["users"].values())
        for e in store.get_run_events(project_id=ck["project_id"]):
            if e["user_id"] and e["user_id"] not in users:
                violations += 1
    for e in store.get_run_events():
        if e["kind"] == "tool_call":
            scanned += 1
            if EVALUATOR_ACCESS.search(e["data"]["text"]):
                flagged.append(e["data"]["text"][:200])
    R["errors"] = {"failure_categories": dict(fails), "examples": examples, "wrong_user_requirement": wrong_user,
                   "stale_state": dict(stale), "identity_violations": violations,
                   "evaluator_access": {"tool_calls_scanned": scanned, "flagged": len(flagged), "examples": flagged[:5]}}

    # 5. memory and context usage
    tok = {a: _mean([{"t": r.get("tokens", 0)} for c in ctxs for r in c["cells"][a].values()], "t") for a in A}
    compact = fit_bundle(train, seed=0)["compact"]
    slots = []
    for c in ctxs:
        mem = CompactMemory(compact.used)
        for r in sorted(c["ckpt"]["memory"]["records"], key=lambda r: r["session"]):
            mem.observe(r)
        slots.append(mem.size())
    R["memory"] = {"encoder_records_per_history": float(np.mean([len(ck["memory"]["records"]) for ck in main.values()])),
                   "compact_predicates": compact.used, "compact_memory_slots_mean": float(np.mean(slots)) if slots else None,
                   "full_history_tokens_mean": float(np.mean([full_history_tokens(c["scenario"]) for c in ctxs])) if ctxs else None,
                   "living_spec_doc_chars_mean": float(np.mean([len(d["rationale"] or "") for k, d in dec.items() if k[0] == "spec_doc"] or [0])),
                   "tokens_per_branch_by_action": tok}

    # 6. targeted ablations (paired with the main team's rep-1 branch on the same change and action)
    by_change = {c["change"].change_id: c for c in ctxs}
    abl = defaultdict(lambda: {"main": [], "variant": [], "tasks": [], "tokens": []})
    for d in abl_rows:
        c = by_change.get(d["change_id"])
        if c is None or 1 not in c["cells"].get(d["action"], {}):
            continue
        name = d["context"] if d.get("context", "full") != "full" else d.get("variant")
        base = c["cells"][d["action"]][1]
        g = abl[f"{name}|{d['action']}"]
        g["main"].append(float(base["success"])), g["variant"].append(float(d["success"])), g["tasks"].append(c["task"])
        g["tokens"].append((d.get("tokens", 0), base.get("tokens", 0)))
    R["ablations"] = {k: {"n": len(g["main"]), "success_main": float(np.mean(g["main"])),
                          "success_variant": float(np.mean(g["variant"])),
                          "variant_minus_main": {kk: round(vv, 4) for kk, vv in
                                                 cluster_bootstrap_diff(g["tasks"], g["variant"], g["main"]).items()},
                          "tokens_variant_vs_main": [float(np.mean([t[0] for t in g["tokens"]])),
                                                     float(np.mean([t[1] for t in g["tokens"]]))]}
                      for k, g in abl.items() if g["main"]}
    solo = [c for c in store.get_checkpoints() if c.get("variant") == "solo"]
    R["ablations"]["single_agent_initial_valid"] = {"solo": float(np.mean([c["initial"]["valid"] for c in solo])) if solo else None,
                                                    "team_same_histories": float(np.mean([main[c["scenario_id"]]["initial"]["valid"]
                                                                                          for c in solo if c["scenario_id"] in main])) if solo else None,
                                                    "n": len(solo)}
    R["not_supported"] = {"persistent_recurrence_after_recovery": "each checkpoint receives one change; no follow-up "
                          "event tests whether a recovered failure recurs (sequential changes were cut in the spec)"}

    # 7. figures
    _figures(cur, table, FIG, pol)

    # 8. claims
    claims = _claims(R, pre, key)
    with open(RES / "claims.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["claim", "type", "evidence", "estimate", "ci95", "verdict", "limitation"])
        w.writeheader()
        w.writerows(claims)
    R["claims"] = claims
    report = RES / "report.json"
    report.write_text(json.dumps(R, indent=1, default=str))
    _p("seal.json").write_text(json.dumps({"date": datetime.date.today().isoformat(), "report_sha256": _sha_file(report),
                                           "fingerprint": fingerprint()}, indent=1))
    return R


def _figures(cur, table, fig_dir, pol):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(1, 2, figsize=(11, 4), sharey=True)
    for ax, metric, title in ((axes[0], "J", "deployed policy (with fallbacks)"), (axes[1], "J_argmin", "model argmin")):
        for s, runs in cur["runs"].items():
            fr = sorted(next(iter(runs.values()))["curve"], key=float)
            x = [next(iter(runs.values()))["curve"][f]["spent_budget"] for f in fr]
            ys = np.array([[run["curve"][f][metric] for f in fr] for run in runs.values()])
            ax.plot(x, ys.mean(axis=0), marker="o", label=s)
            ax.fill_between(x, ys.min(axis=0), ys.max(axis=0), alpha=0.12)
        ax.set_xlabel("cumulative acquisition cost (USD, seed data + overhead included)")
        ax.set_title(title + (" [primary]" if (metric == "J") == (pol == "deployed_policy") else ""))
    axes[0].set_ylabel("held-out loss J (lower is better)")
    fig.suptitle("lines: mean over acquisition seeds; bands: min-max across seeds (not a confidence interval)", fontsize=9)
    axes[1].legend(fontsize=8)
    fig.tight_layout()
    fig.savefig(fig_dir / "outcome_vs_acquisition_cost.png", dpi=150)
    fig2, ax = plt.subplots(figsize=(6, 4))
    for k, v in table.items():
        ax.scatter(v["usd"], v["J"])
        ax.annotate(k, (v["usd"], v["J"]), fontsize=7)
    ax.set_xlabel("deployment cost per decision (USD)")
    ax.set_ylabel("held-out loss J")
    fig2.tight_layout()
    fig2.savefig(fig_dir / "deployment_cost_vs_loss.png", dpi=150)
    plt.close("all")


def _claims(R, pre, key):
    def row(claim, kind, evidence, est, limitation, supported=None):
        ci = f"[{est['lo']:.4f}, {est['hi']:.4f}]" if est else ""
        verdict = ("supported" if supported else "not supported") if supported is not None else (
            "inconclusive (CI spans 0)" if not est or est["lo"] <= 0 <= est["hi"] else
            "first has lower loss" if est["hi"] < 0 else "second has lower loss")
        return {"claim": claim, "type": kind, "evidence": evidence, "estimate": round(est["mean"], 4) if est else "",
                "ci95": ci, "verdict": verdict, "limitation": limitation}
    P = R["paired"]
    out = [row(f"Decision-aware acquisition reaches lower held-out loss than {pre['primary_contrast']} at equal "
               "acquisition cost", "confirmatory (primary)", f"AUC difference {key}, two-way bootstrap over final tasks "
               "and acquisition seeds", R["primary"]["estimate"], "pool-based simulation over one paid replay bank; "
               "single model family; train/final routes share cities", R["primary"]["supported"])]
    LEARNED = ("flat_", "compact_")
    spec = [("Learned flat controller vs pre-declared dependency rule (J)", "flat_minus_dependency_rule"),
            ("Dependency rule vs always retrieve-and-validate (J)", "dependency_rule_minus_always_retrieve_validate"),
            ("Memory-grounded rule vs full-history LLM coordinator (J)", "dependency_rule_minus_full_history"),
            ("Memory-grounded rule vs living specification (J)", "dependency_rule_minus_living_spec"),
            ("Memory-grounded rule vs existing workflow (J)", "dependency_rule_minus_existing_team"),
            ("Compact controller (FSM = feature selection + tree) vs flat on the same predicates (J)", "compact_minus_flat_same"),
            ("Compact controller vs flat top-k with the same budget (J)", "compact_minus_flat_k"),
            ("Action-selection headroom: best fixed action vs cross-fit oracle (J)", None)]
    for claim, k in spec:
        est = R["oracle_gap"]["best_fixed_minus_oracle_J"] if k is None else P.get(k, {}).get("J")
        if est:
            how = ("two-way bootstrap over final source tasks x learner training seeds" if k and k.startswith(LEARNED)
                   else "task-cluster bootstrap over final source tasks (replicates averaged within a context)")
            out.append(row(claim, "secondary (exploratory)", how, est, "one LLM replay bank; no multiplicity correction"))
    for k, v in R["ablations"].items():
        if isinstance(v, dict) and "variant_minus_main" in v:
            out.append(row(f"Ablation {k}: success variant - full team/context", "targeted ablation (exploratory)",
                           f"n={v['n']} paired branches", v["variant_minus_main"], "subset of final tasks, one replicate"))
    out.append({"claim": "Harness isolation: no wrong-user records, no evaluator access by agents", "type": "integrity",
                "evidence": "event-log identity check; tool-call scan; offline tests", "estimate":
                f"{R['errors']['identity_violations']} identity violations, {R['errors']['evaluator_access']['flagged']} "
                f"flagged tool calls", "ci95": "", "verdict": "holds" if not R["errors"]["identity_violations"]
                and not R["errors"]["evaluator_access"]["flagged"] else "violated", "limitation":
                "pattern scan, not a sandbox proof; agents run on the same machine"})
    out.append({"claim": "Persistent recurrence after recovery", "type": "not supported", "evidence": "-",
                "estimate": "", "ci95": "", "verdict": "not tested", "limitation": R["not_supported"]["persistent_recurrence_after_recovery"]})
    return out


# -- CLI ------------------------------------------------------------------------------------------------------------

def _scenarios(store, pre):
    from recover.tasks.generator import generate_scenarios
    if not store.get_scenarios("train"):
        splits = database_splits(pre["data"]["n_train_tasks"], pre["data"]["n_final_tasks"])
        if route_hashes(splits) != pre["data"]["route_list_sha"]:
            raise ProtocolError("route lists differ from the preregistration")
        for scens in generate_scenarios(splits).values():
            for s in scens:
                store.put_scenario(s)
    return store.get_scenarios("train"), store.get_scenarios("final")


def main(argv=None):
    from recover.memory.store import Store
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("audit", "plan", "freeze", "train", "final", "analyze", "status"))
    ap.add_argument("--note", default="")
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--run-tests", action="store_true")
    args = ap.parse_args(argv)
    store = Store()
    if args.cmd == "audit":
        rep = audit(store, args.run_tests)
        HDIR.mkdir(parents=True, exist_ok=True)
        _p("audit.json").write_text(json.dumps(rep, indent=1, default=str))
        for c in rep["checks"]:
            print(f"[{'PASS' if c['ok'] else 'FAIL'}] ({c['owner']}) {c['check']}: {c['detail']}")
        print("READY" if rep["ready"] else "NOT READY")
        raise SystemExit(0 if rep["ready"] else 1)
    pre = prereg()
    if args.cmd == "plan":
        print(json.dumps(plan_cost(pre["data"]["n_train_tasks"], pre["data"]["n_final_tasks"]), indent=1))
    elif args.cmd == "freeze":
        print(json.dumps(freeze(args.note, store), indent=1, default=str))
    elif args.cmd in ("train", "final"):
        train, final = _scenarios(store, pre)
        print(json.dumps(run_stage(store, args.cmd, train if args.cmd == "train" else final, pre, args.workers), indent=1))
    elif args.cmd == "analyze":
        R = analyze(store, args.workers)
        print(json.dumps({"primary": R["primary"], "claims": R["claims"]}, indent=1, default=str))
    else:
        print(json.dumps({"frozen": _p("manifest.json").exists(), "sealed": _p("seal.json").exists(),
                          "checkpoints": len(store.get_checkpoints()), "outcomes": len(store.get_outcomes())}, indent=1))


if __name__ == "__main__":
    main()
