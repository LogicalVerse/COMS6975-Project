"""Thin experiment harness around the MetaAgent FSM team: identity, evidence log, checkpoints, isolated branches.

One project (a trip) has two users, each with their own session, and a third session that carries the change. The
harness logs every input and agent/tool event under explicit project/user/session/run ids, encodes sessions into
provenance-linked memory records, runs the team, and saves a checkpoint. Branches restore that checkpoint, apply
one change, take one first action (`runtime/actions.py`, unchanged), and are scored by the hidden checker.

Agent-visible: the conversation, flight tables (opaque content-addressed paths), the change notice, memory messages.
Harness-only: scenario ids, the hidden spec, change labels and checker scores. Ids are hashes, so they leak nothing.
"""
import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from types import SimpleNamespace

from recover import config
from recover.ledger import BudgetExceeded, get_ledger
from recover.memory.encoder import encode_scenario
from recover.memory.state import compute_predicates, observe_change
from recover.runtime import actions
from recover.runtime.mas import team_hash
from recover.tasks import checker

RECORD_FIELDS = ("session", "subject", "speaker", "kind", "value", "strength", "limit_value", "source_event_ids")
CONTINUATION_FILES = ("runtime/mas.py", "runtime/actions.py", "tools/flights.py")   # what a branch executes
CSV_RE = re.compile(r"(/[^\s'\"]+?\.csv)")


class CheckpointError(RuntimeError):
    pass


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


def identity(scenario):
    """Opaque project/user/session ids. The scenario id names the hidden variant, so it never leaves the harness."""
    pid = "p" + _sha(scenario.scenario_id)[:10]
    users = {t.name: f"{pid}.u{i + 1}" for i, t in enumerate(scenario.travelers)}
    owners = {}
    for e in scenario.events:
        if e["speaker"] not in users:
            raise ValueError(f"event {e['event_id']} speaker {e['speaker']!r} is not a user of this project")
        owners.setdefault(e["session"], users[e["speaker"]])   # a session belongs to the user who opened it
    return {"project_id": pid, "users": users, "sessions": {f"{pid}.s{n}": u for n, u in sorted(owners.items())}}


class EventLog:
    """MAS hook + harness logger. Buffers events with identity; the harness commits them once, with the result."""

    def __init__(self, run_id, ident, session_id=None):
        self.run_id, self.ident, self.session_id, self.rows = run_id, ident, session_id, []

    def __call__(self, kind, state_id=None, actor=None, text="", user_id=None, session_id=None, **data):
        if kind == "tool_call":   # which artifact versions the call reads (paths are content addresses)
            data["inputs"] = {p: checker.sha_file(p) for p in CSV_RE.findall(text) if os.path.exists(p)}
        self.rows.append({"run_id": self.run_id, "seq": len(self.rows), "project_id": self.ident["project_id"],
                          "session_id": session_id or self.session_id, "user_id": user_id, "kind": kind,
                          "data": {"state": state_id, "actor": actor, "text": text, "t": time.time(), **data}})


def continuation():
    """Version of what a branch runs after restore. A checkpoint only resumes under the same continuation."""
    root = Path(__file__).resolve().parent.parent
    return {"H": config.HORIZON_TRANSITIONS, "max_turns_per_state": config.MAX_TURNS_PER_STATE,
            "actions": list(config.ACTIONS), "entry": dict(actions.ENTRY_STATE), "single_search": True,
            "code": {f: checker.sha_file(root / f)[:12] for f in CONTINUATION_FILES}}


def _records(store, scenario):
    return [{k: r[k] for k in RECORD_FIELDS} for r in store.get_records(scenario.scenario_id)]


def _orphans(records, events):
    """Records whose evidence pointers do not resolve to this project's events, or name a different speaker."""
    by_id = {e["event_id"]: e for e in events}
    return [r for r in records if not r["source_event_ids"]
            or any(i not in by_id or by_id[i]["speaker"] != r["speaker"] for i in r["source_event_ids"])]


def _attempt(store, key):
    prior = store.get_outcome(key)
    if prior and prior["status"] == "ok":
        return prior, None
    return prior, (prior["attempt"] + 1 if prior else 1)


def _fail(log, row, err):
    log("error", None, "harness", f"{type(err).__name__}: {err}")
    row.update(status="budget" if isinstance(err, BudgetExceeded) else "error", error=f"{type(err).__name__}: {err}")


# -- project run: sessions -> memory -> plan -> checkpoint --------------------------------------------------------

VARIANT_ENTRY = {"main": None, "solo": {"retrieve_validate": "1", "revise_validate": "1", "existing_team": "1"}}


def run_project(store, scenario, budget_usd=None, spec=None, variant="main"):
    """Run a project up to its post-plan checkpoint. Idempotent: a committed run returns its checkpoint unchanged.
    `budget_usd` caps the project's spend; whatever is left is the budget each branch resumes with. `variant` marks
    ablation teams (e.g. "solo", with its own spec); their checkpoints never enter training records."""
    spec = spec or actions.load_team()
    ident = identity(scenario)
    key = f"{ident['project_id']}.r0.{_sha([scenario.to_dict(), team_hash(spec), continuation(), config.MODEL, variant])[:10]}"
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return store.get_checkpoint(prior["checkpoint_id"])
    run_id = f"{key}.a{attempt}"
    log = EventLog(run_id, ident)
    row = {"key": key, "kind": "project", "project_id": ident["project_id"], "attempt": attempt, "run_id": run_id}
    ckpt = None
    store.put_scenario(scenario)
    for e in scenario.events:   # evidence: every user message, under its user and session
        log("message", None, e["speaker"], e["text"], user_id=ident["users"][e["speaker"]],
            session_id=f"{ident['project_id']}.s{e['session']}", event_id=e["event_id"])
    log.session_id = f"{ident['project_id']}.s{max(e['session'] for e in scenario.events)}"   # planning follows it
    try:
        with get_ledger().track(run_id, "project", cap_usd=budget_usd) as cost:
            with get_ledger().track(f"{run_id}:encoder", "encoder") as enc:   # memory is charged to its users
                if not store.get_records(scenario.scenario_id):
                    encode_scenario(store, scenario)
            records = _records(store, scenario)
            log("memory_write", None, "encoder", f"{len(records)} records", version=_sha(records),
                orphans=_orphans(records, scenario.events))
            init = actions.run_initial(scenario, spec=spec, run_prefix=run_id, hooks=[log])
        ckpt = {
            "format": 1, "project_id": ident["project_id"], "run_id": run_id, "identity": ident, "variant": variant,
            "scenario_id": scenario.scenario_id,          # harness-only: lets the hidden checker find the spec
            "mas": init["snapshot"],                      # agent contexts, FSM position, prompts, model, tool workdir
            "plan": init["plan"], "table": scenario.table_path,
            "initial": {k: init[k] for k in ("completed", "valid", "satisfaction", "usd", "tokens", "path")},
            "memory": {"records": records, "version": _sha(records)},
            "artifacts": {scenario.table_path: checker.sha_file(scenario.table_path)},
            "continuation": continuation(),
            "budget": {"project_usd": budget_usd, "spent_usd": cost["usd"], "encoder_usd": enc["usd"],
                       "remaining_usd": None if budget_usd is None else budget_usd - cost["usd"]},
            "config": config.config_hash(),
        }
        ckpt["checkpoint_id"] = _sha(ckpt)[:16]
        log("checkpoint", None, "harness", ckpt["checkpoint_id"])
        row.update(status="ok", checkpoint_id=ckpt["checkpoint_id"], usd=cost["usd"], valid=init["valid"])
    except Exception as err:   # recorded, never discarded; the caller sees the status
        _fail(log, row, err)
    store.commit_run(log.rows, checkpoint=ckpt and {"checkpoint_id": ckpt["checkpoint_id"], "project_id":
                                                    ckpt["project_id"], "run_id": run_id, "data": ckpt},
                     outcome={"key": key, "checkpoint_id": row.get("checkpoint_id"), "status": row["status"],
                              "attempt": attempt, "data": row})
    if ckpt is None:
        raise RuntimeError(f"project run {run_id} failed: {row['error']}")
    return ckpt


def verify_checkpoint(ckpt):
    """Refuse to resume from a checkpoint whose content, artifacts or continuation no longer match."""
    if _sha({k: v for k, v in ckpt.items() if k != "checkpoint_id"})[:16] != ckpt["checkpoint_id"]:
        raise CheckpointError("checkpoint content does not match its id")
    for path, sha in ckpt["artifacts"].items():
        if not os.path.exists(path) or checker.sha_file(path) != sha:
            raise CheckpointError(f"artifact changed since the checkpoint: {path}")
    if ckpt["continuation"] != continuation():
        raise CheckpointError("continuation (code, H, entry states) differs from the checkpoint; re-run the project")


# -- branches ------------------------------------------------------------------------------------------------------

def branch_key(ckpt, change, action, rep=1, context="full"):
    """Cache key. The checkpoint id already covers agent contexts, prompts, model, memory version, artifact
    versions, continuation and config; the change is keyed by its content and its table's content; a worker-context
    ablation ("summarized", "role_scoped") is part of the key."""
    extra = [] if context == "full" else [context]
    return "b" + _sha([ckpt["checkpoint_id"], change.to_dict(), checker.sha_file(change.table_path), action, rep,
                       *extra])[:24]


def run_branch(store, ckpt, scenario, change, action, rep=1, context="full"):
    """Restore the checkpoint into a fresh team, apply `change` once, take `action`, score with the hidden checker.
    A committed branch is returned from the store without re-running or re-logging; a failed one is retried as a
    new attempt whose events are kept apart from the failed attempt's."""
    if action not in (*config.ACTIONS, "existing_team"):
        raise ValueError(f"unknown action {action!r}")
    if scenario.scenario_id != ckpt["scenario_id"] or change.scenario_id != ckpt["scenario_id"]:
        raise CheckpointError("scenario/change do not belong to this checkpoint's project")   # before any cache hit
    key = branch_key(ckpt, change, action, rep, context)
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return prior["data"]
    ident = ckpt["identity"]
    run_id = f"{key}.a{attempt}"
    log = EventLog(run_id, ident, session_id=f"{ident['project_id']}.s3")
    row = {"key": key, "kind": "branch", "checkpoint_id": ckpt["checkpoint_id"], "project_id": ident["project_id"],
           "change_id": change.change_id, "action": action, "rep": rep, "attempt": attempt, "run_id": run_id,
           "context": context, "variant": ckpt.get("variant", "main")}
    budget = ckpt["budget"]["remaining_usd"]
    start = time.time()
    with get_ledger().track(run_id, "branch", cap_usd=budget) as cost:
        try:
            verify_checkpoint(ckpt)
            if budget is not None and budget <= 0:
                raise BudgetExceeded(f"no budget left at the checkpoint ({budget:.4f})")
            table_sha = checker.sha_file(change.table_path)
            actor = change.requirement["traveler"] if change.requirement else "airline"
            log("change", None, actor, change.text, user_id=ident["users"].get(actor), table=change.table_path,
                table_sha=table_sha)
            res = actions.run_action(store, scenario, {"plan": ckpt["plan"], "snapshot": ckpt["mas"]}, change,
                                     action, rep, spec=ckpt["mas"]["spec"], records=ckpt["memory"]["records"],
                                     hooks=[log], context=context, entry=VARIANT_ENTRY[ckpt.get("variant", "main")])
            for path, sha in {**ckpt["artifacts"], change.table_path: table_sha}.items():
                if checker.sha_file(path) != sha:
                    raise CheckpointError(f"branch modified a shared artifact: {path}")
            row.update(status="ok", **{k: res[k] for k in ("completed", "plan", "success", "satisfaction",
                                                           "plan_changed", "path", "versions", "output")})
        except Exception as err:
            _fail(log, row, err)
    row.update(usd=cost["usd"], tokens=cost["prompt"] + cost["completion"], calls=cost["calls"],
               seconds=round(time.time() - start, 3), tool_calls=sum(e["kind"] == "tool_call" for e in log.rows),
               tool_errors=sum(e["kind"] == "tool_result" and e["data"]["error"] for e in log.rows))
    log("end", None, "harness", row["status"], usd=row["usd"])
    store.commit_run(log.rows, outcome={"key": key, "checkpoint_id": ckpt["checkpoint_id"], "status": row["status"],
                                        "attempt": attempt, "data": row})
    return row


# -- coordinator interface -----------------------------------------------------------------------------------------

def decision_view(ckpt, change):
    """All a coordinator may see: memory records with provenance, the current plan, the observable change and the
    bounded working state (22 predicates). No hidden spec, labels, scores or scenario ids."""
    records = ckpt["memory"]["records"]
    obs = observe_change(change)
    working = compute_predicates(records, ckpt["plan"], checker.load_table(ckpt["table"]), obs)
    return {"project_id": ckpt["project_id"], "plan": ckpt["plan"], "memory": records, "change": obs,
            "change_text": change.text, "working_state": working}


def dependency_rule(view):
    """Pre-declared rule baseline: revise when the change hits the plan and is a cancellation, an observable limit
    violation, or memory is incomplete; otherwise keep the plan."""
    w = view["working_state"]
    hit = w["hits_plan"] and (w["chg_cancel"] or w["delay_after_limit"] or w["fee_over_limit"]
                              or w["req_violates_plan"] or w["memory_gap"])
    return "revise_validate" if hit else "continue"


def dependency_rule_retrieve(view):
    """The same pre-declared trigger, but the cheaper retrieve-and-revalidate action when it fires."""
    return "retrieve_validate" if dependency_rule(view) != "continue" else "continue"


def full_history_coordinator(scenario):
    """LLM coordinator that reads the raw conversation (not memory). Method difference: more context, no encoder."""
    from recover.eval.coordinators import full_history_decide

    def full_history(view):
        return full_history_decide(scenario, view["plan"], SimpleNamespace(text=view["change_text"],
                                                                          change_id=view["project_id"]))
    return full_history


def living_spec_coordinator(scenario):
    """LLM coordinator over a requirements document it rewrote after each session. The document is built once per
    project; its cost is exposed as `.doc_usd` so callers can charge it across the project's decisions."""
    from recover.eval.coordinators import build_living_spec, living_spec_decide

    def living_spec(view):
        if living_spec.doc is None:
            living_spec.doc, living_spec.doc_usd = build_living_spec(scenario)
        return living_spec_decide(living_spec.doc, view["plan"], SimpleNamespace(
            text=view["change_text"], change_id=view["project_id"]), scenario.table_path)
    living_spec.doc, living_spec.doc_usd = None, 0.0
    return living_spec


def run_coordinated(store, ckpt, scenario, change, coordinator, rep=1):
    """coordinator(view) -> action, or (action, usd, reason). The decision is stored, then its branch runs."""
    out = coordinator(decision_view(ckpt, change))
    action, usd, reason = out if isinstance(out, tuple) else (out, 0.0, "")
    if action not in config.ACTIONS:
        raise ValueError(f"coordinator returned {action!r}")
    name = getattr(coordinator, "__name__", "coordinator")
    store.put_decision({"key": f"{name}|{branch_key(ckpt, change, action, rep)}", "system": name,
                        "change_id": change.change_id, "action": action, "usd": usd, "rationale": reason})
    return action, run_branch(store, ckpt, scenario, change, action, rep)


# -- milestone run ---------------------------------------------------------------------------------------------------

def main(argv=None):
    from recover.memory.store import Store
    from recover.tasks.generator import generate_changes

    ap = argparse.ArgumentParser(description="One project: checkpoint, then every first action as an isolated branch.")
    ap.add_argument("--scenario", help="scenario id (default: first train scenario in the store)")
    ap.add_argument("--budget", type=float, required=True, help="project USD cap; branches resume with what is left")
    ap.add_argument("--changes", type=int, default=1)
    args = ap.parse_args(argv)
    store = Store()
    scenarios = store.get_scenarios("train")
    scenario = next(s for s in scenarios if s.scenario_id == args.scenario) if args.scenario else scenarios[0]
    ckpt = run_project(store, scenario, budget_usd=args.budget)
    print(json.dumps({"project": ckpt["project_id"], "checkpoint": ckpt["checkpoint_id"], **ckpt["initial"],
                      "budget": ckpt["budget"]}))
    if not ckpt["initial"]["valid"]:
        print("initial plan invalid: no changes generated")
        return
    for change in generate_changes(scenario, ckpt["plan"])[:args.changes]:
        store.put_change(change)
        for action in config.ACTIONS:
            out = run_branch(store, ckpt, scenario, change, action)
            print(json.dumps({k: out.get(k) for k in ("change_id", "action", "status", "completed", "success",
                                                      "satisfaction", "usd", "calls", "path", "error")}))
        action, out = run_coordinated(store, ckpt, scenario, change, dependency_rule)
        print(json.dumps({"coordinator": "dependency_rule", "action": action, "success": out.get("success")}))
    print(json.dumps(get_ledger().summary()))


if __name__ == "__main__":
    main()
