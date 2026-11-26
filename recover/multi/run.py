"""Pass 4 driver for the dinner (restaurants only) and trip (flight + hotel + restaurant) domains.

  python -m recover.multi.run build   --domain trip --train 60 --final 60   # free: tasks -> firm/flexible histories
  python -m recover.multi.run bank    --domain trip --split train [--limit 8] # paid: projects, changes, replays
  python -m recover.multi.run freeze  --domain trip                           # free: code + design manifest
  python -m recover.multi.run bank    --domain trip --split final             # paid: + existing team + LLM coordinator
  python -m recover.multi.run analyze --domain trip                           # free: train learner, score final
  python -m recover.multi.run status  --domain trip

Set RECOVER_DB_URL (one database per domain), RECOVER_LEDGER_PATH / RECOVER_BUDGET_USD (hard cap), RECOVER_TABLE_DIR
(outside data/) and PYTHONPATH=$PWD, as in section 13 of GETTING_STARTED.md.
"""
import argparse
import hashlib
import inspect
import json
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path

from recover import config
from recover.ledger import BudgetExceeded, get_ledger
from recover.multi import data, runtime
from recover.multi.common import sha_file

OUT = config.ROOT / "experiments" / "pass4"
REPS = 2                    # replicates per (change, paid action)
TEAM_REPS_FINAL = 1         # existing-team replicates on the final split
FILES = ["recover/multi/common.py", "recover/multi/data.py", "recover/multi/dinner.py", "recover/multi/trip.py",
         "recover/multi/runtime.py", "recover/multi/learn.py", "recover/multi/dinner_team.json",
         "recover/multi/trip_team.json", "recover/tools/dinner.py", "recover/tools/trip.py", "recover/tools/flights.py",
         "recover/runtime/mas.py", "recover/ledger.py", "MetaAgent/baseclass/LLM.py", "MetaAgent/baseclass/MultiAgent.py"]


def out_dir(dom):
    d = OUT / dom.DOMAIN
    d.mkdir(parents=True, exist_ok=True)
    return d


def build(store, dom, n_train, n_final):
    sp = data.splits(dom.DOMAIN, n_train, n_final)
    summary = {}
    for split, tasks in sp.items():
        if store.get_scenarios(split):
            summary[split] = {"scenarios": len(store.get_scenarios(split)), "note": "already built"}
            continue
        scen = dom.build_scenarios(tasks, split)
        for s in scen:
            store.put_scenario(s)
        summary[split] = {"tasks": len(tasks), "scenarios": len(scen), "pairs": len({s.pair_id for s in scen})}
    (out_dir(dom) / "build.json").write_text(json.dumps({"domain": dom.DOMAIN, "n_train": n_train, "n_final": n_final,
                                                         **summary}, indent=1))
    return summary


def bank_history(store, dom, s, reps, team_reps, coordinator):
    ckpt = runtime.run_project(store, dom, s)
    if not ckpt["initial"]["valid"]:
        return {"scenario": s.scenario_id, "valid": False}
    chs = store.get_changes(s.scenario_id)
    if not chs:
        chs = dom.generate_changes(s, ckpt["plan"])
        for ch in chs:
            store.put_change(ch)
    decided = {d["change_id"] for d in store.get_decisions("full_history")} if coordinator else set()
    for ch in chs:
        for a in runtime.ACTIONS:
            for rep in ([1] if a == "continue" else range(1, reps + 1)):
                runtime.run_branch(store, dom, ckpt, s, ch, a, rep)
        for rep in range(1, team_reps + 1):
            runtime.run_branch(store, dom, ckpt, s, ch, "existing_team", rep)
        if coordinator and ch.change_id not in decided:
            action, usd, reason = runtime.full_history_decide(dom, s, ckpt, ch)
            store.put_decision({"key": f"full_history|{ch.change_id}", "system": "full_history", "change_id": ch.change_id,
                                "action": action, "usd": usd, "rationale": reason})
    return {"scenario": s.scenario_id, "valid": True, "changes": len(chs)}


def bank(store, dom, split, limit=None, workers=6):
    # Create the ledger before any worker thread exists: get_ledger() is lazy and not thread-safe, and 8 threads
    # racing on first use installed 8 ledgers that wrote each call 8 times (1 tracked + 7 "untracked" copies).
    get_ledger()
    if split == "final":
        require_frozen(dom)
    scen = store.get_scenarios(split)
    if limit:
        scen = scen[:limit]
    reps, team_reps, coord = (REPS, 0, False) if split == "train" else (REPS, TEAM_REPS_FINAL, True)
    stop, lock, done = threading.Event(), threading.Lock(), []
    log_path = out_dir(dom) / f"bank_{split}.log"
    start = time.time()

    def one(s):
        if stop.is_set():
            return {"scenario": s.scenario_id, "skipped": True}
        try:
            return bank_history(store, dom, s, reps, team_reps, coord)
        except BudgetExceeded as err:
            stop.set()
            return {"scenario": s.scenario_id, "budget": str(err)}
        except Exception as err:
            return {"scenario": s.scenario_id, "error": f"{type(err).__name__}: {err}", "trace": traceback.format_exc()[-800:]}

    with ThreadPoolExecutor(workers) as pool, open(log_path, "a") as log:
        futures = [pool.submit(one, s) for s in scen]
        for f in as_completed(futures):
            res = f.result()
            with lock:
                done.append(res)
                led = get_ledger().summary()
                line = {"t": round(time.time() - start), "done": len(done), "of": len(scen),
                        "spent": round(led["spent_usd"], 4), **{k: v for k, v in res.items() if k != "trace"}}
                log.write(json.dumps(line) + "\n")
                log.flush()
                print(json.dumps(line), flush=True)
    return {"split": split, "histories": len(scen), "valid": sum(r.get("valid", False) for r in done),
            "errors": sum("error" in r for r in done), "budget_stop": stop.is_set(),
            "minutes": round((time.time() - start) / 60, 1), "ledger": get_ledger().summary()}


def manifest(dom):
    from recover.multi import learn
    files = {f: sha_file(config.ROOT / f)[:12] for f in FILES}
    return {"domain": dom.DOMAIN, "files": files, "config": config.config_hash(), "model": config.MODEL,
            "reps": REPS, "team_reps_final": TEAM_REPS_FINAL, "lambda": config.LAMBDA, "learner": learn.LEARNER,
            "dependency_rule": inspect.getsource(dom.dependency_rule), "predicates": dom.PREDICATES}


def freeze(store, dom, note=""):
    path = out_dir(dom) / "manifest.json"
    if path.exists():
        raise SystemExit(f"already frozen: {path}")
    m = {**manifest(dom), "frozen_at": datetime.now(timezone.utc).isoformat(), "note": note,
         "train_histories": len(store.get_scenarios("train")), "final_histories": len(store.get_scenarios("final")),
         "spent_before_final_usd": round(get_ledger().summary()["spent_usd"], 4)}
    m["manifest_sha"] = hashlib.sha256(json.dumps(m, sort_keys=True).encode()).hexdigest()[:16]
    path.write_text(json.dumps(m, indent=1))
    return m


def require_frozen(dom):
    path = out_dir(dom) / "manifest.json"
    if not path.exists():
        raise SystemExit("freeze before banking the final split")
    m = json.loads(path.read_text())
    now = manifest(dom)
    changed = [f for f, h in m["files"].items() if now["files"].get(f) != h]
    if changed or now["dependency_rule"] != m["dependency_rule"] or now["learner"] != m["learner"]:
        raise SystemExit(f"code changed since the freeze: {changed or 'rule/learner'}")
    return m


def status(store, dom):
    from recover.multi import learn
    return learn.pilot_report(store, dom)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("build", "bank", "freeze", "analyze", "status"))
    ap.add_argument("--domain", required=True, choices=sorted(runtime.DOMAINS))
    ap.add_argument("--train", type=int, default=60)
    ap.add_argument("--final", type=int, default=60)
    ap.add_argument("--split", default="train", choices=("train", "final"))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--workers", type=int, default=6)
    ap.add_argument("--note", default="")
    args = ap.parse_args(argv)
    dom = runtime.domain(args.domain)
    store = runtime.MultiStore()
    if args.cmd == "build":
        res = build(store, dom, args.train, args.final)
    elif args.cmd == "bank":
        res = bank(store, dom, args.split, args.limit, args.workers)
    elif args.cmd == "freeze":
        res = freeze(store, dom, args.note)
    elif args.cmd == "analyze":
        from recover.multi import learn
        res = learn.analyze(store, dom, out_dir(dom))
    else:
        res = status(store, dom)
    print(json.dumps(res, indent=1, default=str))


if __name__ == "__main__":
    main()
