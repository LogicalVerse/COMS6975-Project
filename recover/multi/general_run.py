"""Pass 5 driver: fixed-schema team (coordinator only) vs Schema Agent + coordinator, on 7 request types.

  python -m recover.multi.general_run build   --per-type 30          # free: the same requests for both systems
  python -m recover.multi.general_run bank    --arm fixed  --workers 8
  python -m recover.multi.general_run bank    --arm schema --workers 8
  python -m recover.multi.general_run analyze                         # free: every metric, per request type

Each arm has its own database (recover_general_fixed / recover_general_schema) and ledger
(data/pass5/ledger_<arm>.jsonl, hard cap RECOVER_BUDGET_USD). Set PYTHONPATH=$PWD and RECOVER_TABLE_DIR as in pass 4.
"""
import argparse
import json
import os
import re
import statistics
import threading
import time
import traceback
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from types import SimpleNamespace

import numpy as np
from baseclass.LLM import LLM

from recover import config
from recover.ledger import BudgetExceeded, get_ledger
from recover.multi import data, general, runtime
from recover.multi.runtime import ACTIONS, ENTRY, Hook, MultiMAS, MultiStore, _attempt, _evidence, _prefix, _sha, memory_message
from recover.runtime.mas import team_hash

OUT = config.ROOT / "experiments" / "pass5"
ARMS = ("fixed", "schema")
REPS = 2
PER_TYPE = 30
LAM = config.LAMBDA


DB_NAME = {"fixed": os.getenv("RECOVER_GENERAL_FIXED_DB", "recover_general_fixed"),
           "schema": os.getenv("RECOVER_GENERAL_SCHEMA_DB", "recover_general_schema")}
LEDGER_NAME = {"fixed": os.getenv("RECOVER_GENERAL_FIXED_LEDGER", "ledger_fixed.jsonl"),
               "schema": os.getenv("RECOVER_GENERAL_SCHEMA_LEDGER", "ledger_schema.jsonl")}


def db_url(arm):
    return f"postgresql+psycopg://recover:recover@localhost:5433/{DB_NAME[arm]}"


# -- scenarios: identical requests for both arms ----------------------------------------------------------------------

def tasks_for_pass5():
    """Final-side database routes not used by pass 4 (which used the first 100 of the same shuffled list)."""
    pool = data.splits("trip", 0, 400)["final"]
    return pool[100:]


def build(per_type):
    scen = general.build_scenarios(tasks_for_pass5(), per_type)
    OUT.mkdir(parents=True, exist_ok=True)
    for arm in ARMS:
        store = MultiStore(db_url(arm))
        for s in scen:
            store.put_scenario(s)
    counts = Counter(s.info["type"] for s in scen)
    (OUT / "build.json").write_text(json.dumps({"per_type": per_type, "requests": len(scen), "by_type": counts}, indent=1))
    return {"requests": len(scen), "by_type": dict(counts)}


# -- the Schema Agent -------------------------------------------------------------------------------------------------

def run_schema_agent(s):
    convo = "\n".join(f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in s.events)
    for _ in range(3):
        llm = LLM(system_prompt=general.SCHEMA_SYSTEM)
        with get_ledger().track(f"schema:{s.scenario_id}", "schema_agent") as cost:
            reply = llm.chat(f"Travelers: {', '.join(s.names)}.\nConversation:\n{convo}", temperature=0.0,
                             response_format={"type": "json_object"})
        m = re.search(r"\{.*\}", reply or "", re.DOTALL)
        try:
            raw = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            raw = None
        if raw is not None:
            return general.normalize_schema(raw, s.names), cost["usd"]
    return general.normalize_schema({}, s.names), cost["usd"]


# -- project run and branches (mirrors runtime.run_project / run_branch, schema-aware) ---------------------------------

def run_project(store, arm, s):
    key = "p" + _sha([s.to_dict(), arm, config.MODEL, "general-v1"])[:24]
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return store.get_checkpoint(prior["checkpoint_id"])
    row = {"key": key, "kind": "project", "scenario_id": s.scenario_id, "attempt": attempt, "arm": arm}
    hook = Hook()
    try:
        start = time.time()
        schema, schema_usd = (run_schema_agent(s) if arm == "schema" else (None, 0.0))
        with get_ledger().track(f"{key}:encoder", "encoder") as enc:
            if not store.get_records(s.scenario_id):
                runtime.encode_scenario(store, SimpleNamespace(ENCODER_SYSTEM=general.encoder_system(schema),
                                                               STRENGTHS=general.STRENGTHS), s)
        records = runtime.records_of(store, s)
        spec = general.build_team(schema)
        mas = MultiMAS(spec, hooks=[hook])
        with get_ledger().track(f"{key}:initial", "initial_run") as cost:
            result = mas.run(mas.initial_state(), user_input=general.render_input(s), max_transitions=10)
        plan = general.parse_plan(result.output, s.names) if result.completed else {}
        score = general.check(plan, s.travelers, s.tables, general.comps_of(s))
        ckpt = {"format": "general-1", "arm": arm, "scenario_id": s.scenario_id, "plan": plan, "tables": dict(s.tables),
                "memory": records, "mas": mas.snapshot(), "schema": schema, "comps": schema["components"] if schema else None,
                "initial": {"completed": result.completed, "valid": score["success"], "satisfaction": score["satisfaction"],
                            "overbooked": score["overbooked"], "underbooked": score["underbooked"], "booked": score["booked"],
                            "usd": cost["usd"], "tokens": cost["prompt"] + cost["completion"], "path": result.path,
                            "seconds": round(time.time() - start, 1), "stalled": result.stalled},
                "schema_usd": schema_usd, "encoder_usd": enc["usd"], "team_hash": team_hash(spec), "config": config.config_hash()}
        ckpt["checkpoint_id"] = _sha(ckpt)[:16]
        row.update(status="ok", checkpoint_id=ckpt["checkpoint_id"], valid=score["success"], tool_calls=hook.calls,
                   flagged=hook.flagged)
    except Exception as err:
        ckpt = None
        row.update(status="budget" if isinstance(err, BudgetExceeded) else "error", error=f"{type(err).__name__}: {err}")
    store.commit_run([], checkpoint=ckpt and {"checkpoint_id": ckpt["checkpoint_id"], "project_id": s.scenario_id,
                                              "run_id": key, "data": ckpt},
                     outcome={"key": key, "checkpoint_id": row.get("checkpoint_id"), "status": row["status"],
                              "attempt": attempt, "data": row})
    if ckpt is None:
        raise BudgetExceeded(row["error"]) if row["status"] == "budget" else RuntimeError(row["error"])
    return ckpt


def run_branch(store, arm, ckpt, s, change, action, rep=1):
    key = runtime.branch_key(ckpt, change, action, rep)
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return prior["data"]
    comps = general.comps_of(s)
    row = {"key": key, "kind": "branch", "checkpoint_id": ckpt["checkpoint_id"], "scenario_id": s.scenario_id,
           "change_id": change.change_id, "action": action, "rep": rep, "attempt": attempt, "arm": arm}
    after = general.spec_after(s, change)
    plan0 = ckpt["plan"]
    hook = Hook()
    start = time.time()
    with get_ledger().track(key, "replay") as cost:
        try:
            if action == "continue":
                sc = general.check(plan0, after, change.tables, comps)
                row.update(status="ok", completed=True, plan=plan0, success=sc["success"], satisfaction=sc["satisfaction"],
                           overbooked=sc["overbooked"], plan_changed=False, path=[])
            else:
                mas = MultiMAS.restore(None, ckpt["mas"], hooks=[hook])
                mas.broadcast(general.change_message(change))
                mas.broadcast(memory_message(general.memory_requirements(s.names, ckpt["memory"], ckpt["comps"])))
                evidence = _evidence(s, ckpt["memory"], general.affected(plan0, change, s.names))
                result = mas.run(ENTRY[action], prefix=_prefix(general, action, plan0, change, evidence),
                                 max_transitions=config.HORIZON_TRANSITIONS, single_search=True)
                plan = general.parse_plan(result.output, s.names) if result.completed else {}
                sc = general.check(plan, after, change.tables, comps)
                row.update(status="ok", completed=result.completed, plan=plan, success=sc["success"],
                           satisfaction=sc["satisfaction"], overbooked=sc["overbooked"], plan_changed=bool(plan) and plan != plan0,
                           path=result.path, stalled=result.stalled, hit_horizon=result.hit_horizon)
        except Exception as err:
            row.update(status="budget" if isinstance(err, BudgetExceeded) else "error", error=f"{type(err).__name__}: {err}")
    row.update(usd=cost["usd"], tokens=cost["prompt"] + cost["completion"], calls=cost["calls"],
               seconds=round(time.time() - start, 1), tool_calls=hook.calls, flagged=hook.flagged)
    store.commit_run([], outcome={"key": key, "checkpoint_id": ckpt["checkpoint_id"], "status": row["status"],
                                  "attempt": attempt, "data": row})
    if row["status"] == "budget":
        raise BudgetExceeded(row["error"])
    return row


def bank_one(store, arm, s):
    ckpt = run_project(store, arm, s)
    if not ckpt["initial"]["valid"]:
        return {"scenario": s.scenario_id, "valid": False}
    chs = store.get_changes(s.scenario_id)
    if not chs:
        chs = general.generate_changes(s, ckpt["plan"])
        for ch in chs:
            store.put_change(ch)
    for ch in chs:
        for a in ACTIONS:
            for rep in ([1] if a == "continue" else range(1, REPS + 1)):
                run_branch(store, arm, ckpt, s, ch, a, rep)
    return {"scenario": s.scenario_id, "valid": True, "changes": len(chs)}


def bank(arm, workers=8, limit=None):
    get_ledger()                      # before any thread: get_ledger() is lazy and not thread-safe
    store = MultiStore(db_url(arm))
    scen = store.get_scenarios("final")
    if limit:
        scen = scen[:limit]
    stop, lock, done = threading.Event(), threading.Lock(), []
    OUT.mkdir(parents=True, exist_ok=True)
    start = time.time()

    def one(s):
        if stop.is_set():
            return {"scenario": s.scenario_id, "skipped": True}
        try:
            return bank_one(store, arm, s)
        except BudgetExceeded as err:
            stop.set()
            return {"scenario": s.scenario_id, "budget": str(err)}
        except Exception as err:
            return {"scenario": s.scenario_id, "error": f"{type(err).__name__}: {err}", "trace": traceback.format_exc()[-600:]}
    with ThreadPoolExecutor(workers) as pool, open(OUT / f"bank_{arm}.log", "a") as log:
        for f in as_completed([pool.submit(one, s) for s in scen]):
            res = f.result()
            with lock:
                done.append(res)
                line = {"t": round(time.time() - start), "done": len(done), "of": len(scen),
                        "spent": round(get_ledger().summary()["spent_usd"], 4), **{k: v for k, v in res.items() if k != "trace"}}
                log.write(json.dumps(line) + "\n")
                log.flush()
                print(json.dumps(line), flush=True)
    return {"arm": arm, "requests": len(scen), "valid": sum(r.get("valid", False) for r in done),
            "errors": sum("error" in r for r in done), "budget_stop": stop.is_set(),
            "minutes": round((time.time() - start) / 60, 1), "ledger": get_ledger().summary()}


# -- analysis ---------------------------------------------------------------------------------------------------------

def _load(arm):
    store = MultiStore(db_url(arm))
    scen = {s.scenario_id: s for s in store.get_scenarios("final")}
    ckpts = {c["scenario_id"]: c for c in store.get_checkpoints() if c["scenario_id"] in scen}
    cells, errors = defaultdict(lambda: defaultdict(dict)), Counter()
    for o in store.get_outcomes():
        d = o["data"]
        if d.get("kind") != "branch":
            if o["status"] != "ok":
                errors[f"project:{o['status']}"] += 1
            continue
        if o["status"] != "ok":
            errors[f"{d['action']}:{o['status']}"] += 1
            continue
        cells[d["change_id"]][d["action"]][d["rep"]] = d
    changes = {sid: store.get_changes(sid) for sid in ckpts}
    tool_calls = sum((o["data"].get("tool_calls") or 0) for o in store.get_outcomes())
    flagged = sum((o["data"].get("flagged") or 0) for o in store.get_outcomes())
    return store, scen, ckpts, cells, changes, errors, tool_calls, flagged


def _ci(vals_by_task, seed=0):
    tasks = sorted(vals_by_task)
    v = np.array([np.mean(vals_by_task[t]) for t in tasks])
    if not len(v):
        return None
    rng = np.random.RandomState(seed)
    boots = [v[rng.randint(0, len(v), len(v))].mean() for _ in range(2000)]
    return {"mean": round(float(v.mean()), 4), "lo": round(float(np.percentile(boots, 2.5)), 4),
            "hi": round(float(np.percentile(boots, 97.5)), 4), "n": len(v)}


def schema_accuracy(scen, ckpts):
    rows = []
    for sid, ck in ckpts.items():
        sc = ck.get("schema")
        if not sc:
            continue
        want = set(general.comps_of(scen[sid]))
        rows.append({"type": scen[sid].info["type"], "components_exact": set(sc["components"]) == want,
                     "parsed": sc.get("parsed", True)})
    return rows


def memory_accuracy(scen, ckpts):
    stats = Counter()
    for sid, ck in ckpts.items():
        mem = {((r["subject"] or "").lower(), r["kind"]): r for r in ck["memory"]}
        for g in general.gold_records(scen[sid]):
            r = mem.get((g["subject"].lower(), g["kind"]))
            stats["n"] += 1
            stats["present"] += r is not None
            stats["strength"] += bool(r and r["strength"] == g["strength"])
    return {"records": stats["n"], "present": round(stats["present"] / max(stats["n"], 1), 3),
            "strength": round(stats["strength"] / max(stats["n"], 1), 3)}


def analyze():
    loaded = {arm: _load(arm) for arm in ARMS}
    usd0 = [ck["initial"]["usd"] for arm in ARMS for ck in loaded[arm][2].values() if ck["initial"]["usd"]]
    c0 = statistics.median(usd0) if usd0 else 1.0
    J = lambda cell: 1.0 - float(cell["success"]) + LAM * cell["usd"] / c0
    res = {"c0_usd": round(c0, 6), "lambda": LAM, "arms": {}, "by_type": defaultdict(dict), "paired": {}}
    per_request = {arm: {} for arm in ARMS}
    for arm in ARMS:
        store, scen, ckpts, cells, changes, errors, tool_calls, flagged = loaded[arm]
        rows = []
        for sid, s in sorted(scen.items()):
            ck = ckpts.get(sid)
            if ck is None:
                continue
            ini = ck["initial"]
            rec = {"sid": sid, "type": s.info["type"], "valid": float(ini["valid"]), "satisfaction": ini["satisfaction"],
                   "overbooked": float(ini["overbooked"]), "underbooked": float(ini["underbooked"]),
                   "scope_exact": float(sorted(ini["booked"]) == sorted(general.comps_of(s))),
                   "setup_usd": ini["usd"] + ck["encoder_usd"] + ck["schema_usd"], "initial_usd": ini["usd"],
                   "schema_usd": ck["schema_usd"], "seconds": ini["seconds"], "tokens": ini["tokens"], "changes": []}
            for ch in changes.get(sid, []):
                c = cells.get(ch.change_id, {})
                if not all(1 in c.get(a, {}) for a in ACTIONS):
                    continue
                mean = {a: {"J": np.mean([J(x) for x in c[a].values()]), "success": np.mean([x["success"] for x in c[a].values()]),
                            "usd": np.mean([x["usd"] for x in c[a].values()])} for a in ACTIONS}
                ws = general.predicates(ck["memory"], ck["plan"], ck["tables"], ch, s.names)
                rule = general.dependency_rule(ws)
                best = min(mean[a]["J"] for a in ACTIONS)
                oracle = min(ACTIONS, key=lambda a: J(c[a][1]))
                orc = c[oracle].get(2, c[oracle][1])
                broken = not ch.plan_valid_after
                rec["changes"].append({
                    "kind": ch.kind, "broken": broken,
                    "rule": {**mean[rule], "action": rule, "decision_correct": float(mean[rule]["J"] <= best + 1e-9),
                             "intervention_correct": float((rule != "continue") == broken)},
                    "always_retrieve": mean["retrieve_validate"], "always_revise": mean["revise_validate"],
                    "always_continue": mean["continue"], "oracle": {"J": J(orc), "success": float(orc["success"]), "usd": orc["usd"]}})
            ch_ok = [x["rule"]["success"] for x in rec["changes"]]
            rec["end_to_end"] = rec["valid"] * (float(np.mean(ch_ok)) if ch_ok else 1.0)
            rows.append(rec)
            per_request[arm][sid] = rec
        sch = schema_accuracy(scen, ckpts)
        res["arms"][arm] = {"requests": len(rows), "summary": _summarize(rows), "memory_accuracy": memory_accuracy(scen, ckpts),
                            "schema_accuracy": ({"components_exact": round(float(np.mean([r["components_exact"] for r in sch])), 4),
                                                 "parsed": round(float(np.mean([r["parsed"] for r in sch])), 4)} if sch else None),
                            "errors": dict(errors), "agent_tool_calls": tool_calls, "flagged": flagged,
                            "ledger_usd": round(sum(json.loads(l)["usd"] for l in (config.DATA_DIR / "pass5" / LEDGER_NAME[arm]).read_text().splitlines()), 4)
                            if (config.DATA_DIR / "pass5" / LEDGER_NAME[arm]).exists() else None, "database": DB_NAME[arm]}
        for t in general.TYPES:
            sub = [r for r in rows if r["type"] == t]
            res["by_type"][t][arm] = _summarize(sub)
            if sch:
                res["by_type"][t][arm]["schema_components_exact"] = round(float(np.mean([r["components_exact"] for r in sch if r["type"] == t] or [float("nan")])), 4)
    for metric in ("valid", "overbooked", "underbooked", "scope_exact", "end_to_end", "setup_usd", "seconds"):
        d = {sid: [per_request["schema"][sid][metric] - per_request["fixed"][sid][metric]]
             for sid in per_request["fixed"] if sid in per_request["schema"]}
        res["paired"][f"schema - fixed: {metric}"] = _ci(d)
    for metric in ("J", "success", "usd", "decision_correct", "intervention_correct"):
        d = defaultdict(list)
        for arm, sign in (("schema", 1), ("fixed", -1)):
            for sid, rec in per_request[arm].items():
                if rec["changes"]:
                    d[sid].append(sign * float(np.mean([c["rule"][metric] for c in rec["changes"]])))
        d = {k: [sum(v)] for k, v in d.items() if len(v) == 2}
        res["paired"][f"schema - fixed: recovery {metric} (rule coordinator)"] = _ci(d)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=str))
    return res


def _summarize(rows):
    if not rows:
        return {}
    chs = [c for r in rows for c in r["changes"]]
    m = lambda xs: round(float(np.mean(xs)), 4) if len(xs) else None
    out = {"requests": len(rows), "initial_valid": m([r["valid"] for r in rows]), "satisfaction": m([r["satisfaction"] for r in rows]),
           "overbooked": m([r["overbooked"] for r in rows]), "underbooked": m([r["underbooked"] for r in rows]),
           "scope_exact": m([r["scope_exact"] for r in rows]), "setup_usd": m([r["setup_usd"] for r in rows]),
           "schema_usd": m([r["schema_usd"] for r in rows]), "seconds": m([r["seconds"] for r in rows]),
           "tokens": m([r["tokens"] for r in rows]), "end_to_end": m([r["end_to_end"] for r in rows]), "changes": len(chs)}
    if chs:
        out["recovery"] = {
            "rule": {k: m([c["rule"][k] for c in chs]) for k in ("J", "success", "usd", "decision_correct", "intervention_correct")},
            "always_retrieve": {k: m([c["always_retrieve"][k] for c in chs]) for k in ("J", "success", "usd")},
            "always_revise": {k: m([c["always_revise"][k] for c in chs]) for k in ("J", "success", "usd")},
            "always_continue": {k: m([c["always_continue"][k] for c in chs]) for k in ("J", "success")},
            "oracle": {k: m([c["oracle"][k] for c in chs]) for k in ("J", "success", "usd")},
            "broken_share": m([c["broken"] for c in chs])}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("build", "bank", "analyze"))
    ap.add_argument("--arm", choices=ARMS)
    ap.add_argument("--per-type", type=int, default=PER_TYPE)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int)
    args = ap.parse_args(argv)
    if args.cmd == "build":
        res = build(args.per_type)
    elif args.cmd == "bank":
        res = bank(args.arm, args.workers, args.limit)
    else:
        res = analyze()
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
