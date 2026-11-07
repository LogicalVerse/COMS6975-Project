"""Training records: one row per EXECUTED branch (checkpoint x change x first action x replicate).

Each record holds exactly what the learner may use and what it is scored on, nothing hidden:
  group         source task (statistical cluster), opaque history id, split, dev flag
  checkpoint    id, memory version, team hash, worker model, artifact versions
  branch        branch key, run id, attempt, change-table version
  visible       the 22 predicates of `harness.decision_view` (decision-time state), view hash, predicate-code hash
  action        the first action that was executed
  continuation  fixed MetaAgent FSM: entry state, horizon H, turns per state, single-search rule, code hashes
  rep           replicate number
  outcome       status, completed, success, satisfaction, USD, tokens, calls (measured after the branch ran)
  target        U, normalized cost, J = 1 - U + lambda * USD / c0, and the (context, action) cell's replicate
                count, mean and sd of J (the label's uncertainty)

Not in any record: scenario/change ids (they name the hidden variant), change types, validity labels, the hidden
spec, and anything observed after the decision except the outcome/target. Unexecuted actions produce no record:
they are missing labels, never failures. Branches that failed for infrastructure reasons (status error/budget) are
excluded and counted, because their outcome is not a property of the action. Diagnostic gold-memory checkpoints
are excluded because they are not runtime states.
"""
import hashlib
import json
import statistics
from collections import Counter, defaultdict
from pathlib import Path

from recover import config
from recover.data.travelplanner import is_dev
from recover.memory.state import PREDICATES
from recover.runtime import harness
from recover.runtime.actions import ENTRY_STATE
from recover.tasks import checker

SCHEMA_VERSION = 1
FEATURES = list(PREDICATES)
STATE_CODE = Path(__file__).resolve().parent.parent / "memory" / "state.py"


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def predicate_code_hash():
    """Features are only comparable across records/models computed by the same predicate code."""
    return checker.sha_file(STATE_CODE)[:12]


def train_c0(initial_usd_by_group):
    """Cost normalizer: median valid initial-run USD over train-split, non-dev histories (never final or dev)."""
    usd = [u for (split, dev), us in initial_usd_by_group.items() if split == "train" and not dev for u in us if u]
    return statistics.median(usd) if usd else 1.0


def _finish(rows, use_satisfaction, c0, lam=None):
    lam = config.LAMBDA if lam is None else lam
    cells = defaultdict(list)
    for r in rows:
        U = r["outcome"]["satisfaction"] if use_satisfaction else float(r["outcome"]["success"])
        cost = r["outcome"]["usd"] / c0
        r["target"] = {"metric": "satisfaction" if use_satisfaction else "success", "U": U, "cost_norm": cost,
                       "lambda": lam, "c0_usd": c0, "J": 1.0 - U + lam * cost}
        cells[(r["context"], r["action"])].append(r["target"]["J"])
    for r in rows:
        js = cells[(r["context"], r["action"])]
        r["target"].update(cell_n=len(js), cell_J_mean=statistics.fmean(js),
                           cell_J_sd=statistics.stdev(js) if len(js) > 1 else None)
    return rows


def harness_records(store, use_satisfaction=False, lam=None):
    """Records from the harness tables (checkpoints + outcomes). Returns (records, manifest)."""
    ckpts = {c["checkpoint_id"]: c for c in store.get_checkpoints()}
    scen = {s.scenario_id: s for s in store.get_scenarios()}
    changes = {ch.change_id: ch for ch in store.get_changes()}
    initial = defaultdict(list)
    for c in ckpts.values():
        s = scen[c["scenario_id"]]
        if c["initial"]["valid"] and c.get("variant", "main") == "main":
            initial[(s.split, is_dev(s.route))].append(c["initial"]["usd"])
    c0 = train_c0(initial)
    code, rows, excluded, views = predicate_code_hash(), [], Counter(), {}
    for o in store.get_outcomes():
        d = o["data"]
        if d.get("kind") != "branch":
            continue
        if d["checkpoint_id"] not in ckpts:
            excluded["diagnostic_checkpoint"] += 1
            continue
        if d["status"] != "ok":
            excluded[f"status:{d['status']}"] += 1
            continue
        if d["action"] not in config.ACTIONS:
            excluded[f"not_a_coordinator_action:{d['action']}"] += 1
            continue
        if d.get("context", "full") != "full" or ckpts[d["checkpoint_id"]].get("variant", "main") != "main":
            excluded["ablation"] += 1   # context/team ablations are evaluated separately, never trained on
            continue
        ck, ch = ckpts[d["checkpoint_id"]], changes[d["change_id"]]
        s = scen[ck["scenario_id"]]
        key = (ck["checkpoint_id"], ch.change_id)
        if key not in views:
            views[key] = harness.decision_view(ck, ch)
        view = views[key]
        rows.append({
            "schema": SCHEMA_VERSION, "record_id": d["key"],
            "group": {"task": s.task_id, "history": ck["project_id"], "split": s.split, "dev": is_dev(s.route)},
            "context": _sha(key)[:16],
            "checkpoint": {"id": ck["checkpoint_id"], "memory_version": ck["memory"]["version"][:16],
                           "team_hash": ck["mas"]["team_hash"], "model": (ck["mas"].get("model") or {}).get("name"),
                           "encoder_usd": ck["budget"].get("encoder_usd", 0.0),   # memory cost, shared by its changes
                           "artifacts": {p.rsplit("/", 1)[-1]: h[:16] for p, h in ck["artifacts"].items()}},
            "branch": {"key": d["key"], "run_id": d["run_id"], "attempt": d["attempt"],
                       "change_table": checker.sha_file(ch.table_path)[:16]},
            "visible": {"predicates": {p: bool(view["working_state"][p]) for p in FEATURES},
                        "view_sha": _sha(view)[:16], "predicate_code": code},
            "action": d["action"],
            "continuation": {"policy": "fixed MetaAgent FSM", "entry_state": ENTRY_STATE.get(d["action"]),
                             "H": ck["continuation"]["H"], "max_turns_per_state": ck["continuation"]["max_turns_per_state"],
                             "single_search": ck["continuation"]["single_search"], "code": ck["continuation"]["code"]},
            "rep": d["rep"],
            "outcome": {"status": d["status"], **{k: d.get(k) for k in ("completed", "success", "satisfaction", "usd",
                                                                          "tokens", "calls")}},
        })
    rows = _finish(sorted(rows, key=lambda r: r["record_id"]), use_satisfaction, c0, lam)
    return rows, {"source": "harness", "n": len(rows), "excluded": dict(excluded), "c0_usd": c0,
                  "predicate_code": code, "records_sha": _sha([r["record_id"] for r in rows])[:16]}


def legacy_records(store, use_satisfaction=False):
    """Records from the pass-1/2 pipeline tables (runs, replay_results, working_states), e.g. Arya's database dump.
    The decision-time state is the stored working state (computed from encoder memory before the change)."""
    from recover.memory.state import compute_predicates, observe_change
    runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
    scen = {s.scenario_id: s for s in store.get_scenarios()}
    changes = {ch.change_id: ch for ch in store.get_changes()}
    states = store.get_working_states()
    initial = defaultdict(list)
    for sid, r in runs.items():
        if r["valid"] and sid in scen:
            initial[(scen[sid].split, is_dev(scen[sid].route))].append(r["usd"])
    c0 = train_c0(initial)
    rows, excluded = [], Counter()
    for r in store.get_replays():
        if r["action"] not in config.ACTIONS:   # existing_team and ablation rows ("action@label")
            excluded[f"not_a_coordinator_action:{r['action'].split('@')[0]}"] += 1
            continue
        ch, run = changes.get(r["change_id"]), runs.get(r["scenario_id"])
        if ch is None or run is None or not run["valid"]:
            excluded["no_valid_checkpoint"] += 1
            continue
        s = scen[r["scenario_id"]]
        preds = (states[ch.change_id]["predicates"] if ch.change_id in states else
                 compute_predicates(store.get_records(s.scenario_id), run["plan"], checker.load_table(s.table_path),
                                    observe_change(ch)))
        v = r["versions"] or {}
        rows.append({
            "schema": SCHEMA_VERSION, "record_id": _sha(r["key"])[:24],
            "group": {"task": s.task_id, "history": "h" + _sha(s.scenario_id)[:10], "split": s.split, "dev": is_dev(s.route)},
            "context": _sha([run["run_id"], ch.change_id])[:16],
            "checkpoint": {"id": "legacy:" + _sha(run["snapshot"])[:12], "memory_version": None, "encoder_usd": None,
                           "team_hash": v.get("team"), "model": v.get("model"), "artifacts": None},
            "branch": {"key": _sha(r["key"])[:24], "run_id": None, "attempt": None, "change_table": None},
            "visible": {"predicates": {p: bool(preds[p]) for p in FEATURES}, "view_sha": None,
                        "predicate_code": states.get(ch.change_id, {}).get("version")},
            "action": r["action"],
            "continuation": {"policy": "fixed MetaAgent FSM", "entry_state": ENTRY_STATE.get(r["action"]),
                             "H": v.get("H"), "max_turns_per_state": None, "single_search": True, "code": None},
            "rep": r["rep"],
            "outcome": {"status": "ok", "completed": r["completed"], "success": r["success"],
                        "satisfaction": r["satisfaction"], "usd": r["usd"], "tokens": r["tokens"], "calls": None},
        })
    rows = _finish(sorted(rows, key=lambda r: r["record_id"]), use_satisfaction, c0)
    return rows, {"source": "legacy", "n": len(rows), "excluded": dict(excluded), "c0_usd": c0,
                  "predicate_code": None, "records_sha": _sha([r["record_id"] for r in rows])[:16]}


def save_records(rows, manifest, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    Path(str(path) + ".manifest.json").write_text(json.dumps(manifest, indent=1))


def load_records(path):
    with open(path) as f:
        rows = [json.loads(line) for line in f if line.strip()]
    bad = [r["record_id"] for r in rows if r["schema"] != SCHEMA_VERSION]
    if bad:
        raise ValueError(f"{len(bad)} records have another schema version")
    return rows
