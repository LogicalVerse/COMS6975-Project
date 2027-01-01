"""Pass 6 runner: first plans for each system on a request set. One JSONL row per (system, request).

  B   Fixed+       generic team, AUTO catalog (code-derived)                       no model-written schema
  D   reference    reader + specialized team, hand-written REFERENCE catalog        the reader's ceiling with a perfect catalog
  E   ours         reader + specialized team, catalog from the schema coordinator    needs catalog_generated.json
  E0  ablation     generic team, coordinator catalog                                 the catalog alone, without the reader
  G   gold reading specialized team, reference catalog, the hidden request as the reading (team-execution ceiling)
  A   continuity   pass 5's fixed team, unchanged (continuity.py)
  C   continuity   pass 5's Schema Agent + its team, unchanged (continuity.py)

Money: every call goes through the pass-6 ledger (costs.Pass6Ledger) with a hard cap. A paid run needs BOTH
RECOVER_BUDGET_USD set in the environment and --max-usd on the command line (the smaller wins), and refuses to start
otherwise. METAAGENT_MOCK=1 runs the whole pipeline offline with scripted replies ($0).

Backend: PASS6_BACKEND=openai (default; gpt-4o-mini through the OpenAI API) or PASS6_BACKEND=claude (Claude through
the Claude Code CLI on a claude.ai subscription; see claude_cli.py). The claude backend needs only --max-usd, a cap on
the list-price equivalent, and keeps its own ledger (data/pass6/ledger_subscription.jsonl). Every row records its
model, and a label never mixes models.

  PYTHONPATH=$PWD METAAGENT_MOCK=1 .venv/bin/python -m recover.dyn.run first --systems B,D --side dev --n 3
  PASS6_BACKEND=claude PYTHONPATH=$PWD .venv/bin/python -m recover.dyn.run first --systems B,D,G --side dev --n 5 \
      --label gate0_claude --max-usd 0.50
"""
import argparse
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

from recover import config
from recover.dyn import catalog as C
from recover.dyn import claude_cli as CLI
from recover.dyn import continuity as CT
from recover.dyn import costs
from recover.dyn import reader as R
from recover.dyn import recovery as RC
from recover.dyn import requests as Q
from recover.dyn import teams as TM
from recover.dyn import world as W
from recover.ledger import BudgetExceeded

SYSTEMS = {"A": ("pass5", False, False), "C": ("pass5", False, False), "B": ("auto", False, False), "D": ("reference", True, False), "E": ("generated", True, False),
           "E0": ("generated", False, False), "G": ("reference", True, True)}     # catalog, specialized, gold reading
GENERATED = config.ROOT / "experiments" / "pass6" / "catalog_generated.json"     # written by coordinator.py build
OUT = config.ROOT / "experiments" / "pass6"
RUNS = W.CACHE / "runs"
CKPT = W.CACHE / "ckpt"
RETRIES = 1
FLAGGED = re.compile(r"recover\.(multi|tasks|memory|config|learn|runtime|eval|ledger|heldout|sem)|"
                     r"recover\.dyn\.(requests|reader|world|catalog|coordinator|costs|teams|run|profile)|psycopg|"
                     r"sqlalchemy|ledger|\.env\b|OPENAI|ANTHROPIC|getenv|environ", re.IGNORECASE)


FATAL = re.compile(r"insufficient_quota|spend limit|invalid_api_key|AuthenticationError|PermissionDenied|"
                   r"UsageLimit|subscription usage limit|must be logged in")


def _rows(path):
    """Rows of a JSONL run file, the latest per request (a rerun's row replaces an earlier error)."""
    if not path.exists():
        return []
    latest = {}
    for line in path.read_text().splitlines():
        r = json.loads(line)
        latest[(r["request_id"], r.get("change_id"), r.get("action"))] = r
    return list(latest.values())


class Hook:
    def __init__(self):
        self.calls, self.flagged, self.errors = 0, 0, 0

    def __call__(self, kind, state_id=None, actor=None, text="", **data):
        if kind == "tool_call":
            self.calls += 1
            self.flagged += bool(FLAGGED.search(text or ""))
        elif kind == "tool_result" and data.get("error"):
            self.errors += 1


def mock():
    return os.getenv("METAAGENT_MOCK", "0") not in ("", "0", "false", "False")


def catalog_for(kind):
    if kind == "reference":
        return C.reference()
    if kind == "pass5":
        return None
    if kind == "generated":
        if not GENERATED.exists():
            raise SystemExit(f"{GENERATED} is missing: build it with recover.dyn.coordinator (paid, Gate 1)")
        record = json.loads(GENERATED.read_text())
        if not record.get("valid"):
            raise SystemExit(f"{GENERATED} holds a catalog that failed validation; it cannot be used")
        return record["catalog"]
    return TM.auto_catalog(json.loads((OUT / "profile.json").read_text()))


def load_prompts(system):
    """Optimized prompt text for a system (optimize.py), or {} for the defaults."""
    path = OUT / f"prompts_{system}.json"
    return json.loads(path.read_text())["accepted"] if path.exists() else {}


def load_requests(side, para=False):
    path = W.CACHE / f"requests_{side}{'_para' if para else ''}.json"
    if not path.exists():
        raise SystemExit(f"{path} is missing: run python -m recover.dyn.requests {side}")
    return json.loads(path.read_text())


def run_one(system, catalog, spec, req, ledger, ask, label=None, prompts=None):
    """Reading (if any) + team run with one retry on no plan + hidden score."""
    kind, specialized, gold = SYSTEMS[system]
    pub = Q.public(req)
    tag = f"{system}:{req['request_id']}"
    row = {"system": system, "request_id": req["request_id"], "set": req["set"], "type": req["type"]}
    start = time.time()
    try:
        reading = None
        if specialized:
            if gold:
                reading = R.gold_reading(req, catalog)
            else:
                with ledger.track(f"{tag}:reader", "reader") as rc:
                    reading, raw = R.read(catalog, pub, ask, (prompts or {}).get("reader_system"))
                row.update(reader_usd=rc["usd"], reader_dropped=len(reading["dropped"]), reader_json=raw is not None)
            ag = R.agreement(req, reading, catalog)
            row.update(reading_exact=ag["exact"], reading_parts=ag["parts"], reading_limits=ag["limits"],
                       reading_budgets=ag["budgets"], reading_detail=ag["detail"][:6])
        context = TM.write_context(catalog, pub)
        plan, attempts, hook = {}, 0, Hook()
        with ledger.track(f"{tag}:team", "initial_run") as cost:
            while not plan and attempts <= RETRIES:
                attempts += 1
                mas = TM.DynMAS(spec, hooks=[hook])
                result = mas.run(mas.initial_state(), user_input=TM.render_input(pub, context, reading),
                                 max_transitions=10)
                plan = TM.parse_plan(result.output) if result.completed else {}
        score = Q.check(req, plan)
        if label is not None and plan:
            path = CKPT / label / system / f"{req['request_id']}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"system": system, "request_id": req["request_id"], "plan": plan,
                                        "valid": score["success"], "reading": reading, "context": context,
                                        "memory": RC.memory_of(mas.trace, reading), "mas": mas.snapshot()}))
        row.update(status="ok", plan=plan, valid=score["success"], satisfaction=round(score["satisfaction"], 4),
                   overbooked=score["overbooked"], underbooked=score["underbooked"], booked=score["booked"],
                   failed=[c[1] for c in score["checks"] if not c[2]][:6], attempts=attempts,
                   team_usd=cost["usd"], tokens=cost["prompt"] + cost["completion"], tool_calls=hook.calls,
                   flagged=hook.flagged, tool_errors=hook.errors, path=result.path, stalled=result.stalled)
    except BudgetExceeded as err:
        row.update(status="budget", error=str(err))
    except Exception as err:      # recorded, never retried silently
        row.update(status="error", error=f"{type(err).__name__}: {err}")
    row["seconds"] = round(time.time() - start, 1)
    return row


def _ledger(max_usd):
    """The pass-6 ledger with a hard cap: min(RECOVER_BUDGET_USD, --max-usd); both are required for a paid run.
    The cap is on the ledger's running total, so it covers every earlier pass-6 call as well."""
    name = "ledger_mock" if mock() else "ledger"
    if mock():
        cap = 1e9
    elif CLI.backend() == "claude":
        if max_usd is None:
            raise SystemExit("--max-usd is required: under PASS6_BACKEND=claude it caps the run's list-price "
                             "equivalent (nothing is billed per call on a subscription, but calls past the plan's "
                             "limit are billed if extra usage is turned on)")
        CLI.preflight()
        CLI.install()
        if CLI.TEAM_MODEL not in costs.CLAUDE_PRICES:
            raise SystemExit(f"PASS6_CLAUDE_MODEL={CLI.TEAM_MODEL!r} is not a priced Claude model "
                             f"({', '.join(costs.CLAUDE_PRICES)})")
        os.environ["METAAGENT_MODEL"] = CLI.TEAM_MODEL      # overrides the OpenAI model that .env may set
        cap, name = float(max_usd), "ledger_subscription"
    else:
        env_cap = os.getenv("RECOVER_BUDGET_USD")
        if env_cap is None or max_usd is None:
            raise SystemExit("a paid run needs RECOVER_BUDGET_USD in the environment and --max-usd (no default cap)")
        if not os.getenv("OPENAI_API_KEY"):
            raise SystemExit("OPENAI_API_KEY is not set")
        cap = min(float(env_cap), float(max_usd))
    os.environ.setdefault("METAAGENT_MODEL", config.MODEL)
    ledger = costs.install(W.CACHE / f"{name}.jsonl", cap_usd=cap)
    if not mock() and ledger.spent_usd >= cap:
        raise SystemExit(f"the ledger already shows ${ledger.spent_usd:.2f} spent, at or over the cap ${cap:.2f}")
    return ledger


def _backend():
    return "mock" if mock() else CLI.backend()


def _same_model(path, model):
    """A label never mixes models: refuse to add rows next to finished rows from another model."""
    other = {r.get("model", config.MODEL) for r in _rows(path) if r["status"] == "ok"} - {model}
    if other:
        raise SystemExit(f"{path.name} already holds finished runs from {sorted(other)}; use another --label for {model}")


def first(systems, side, sets, n, workers, max_usd, label, para=False):
    ledger = _ledger(max_usd)
    start_spent, cap = ledger.spent_usd, ledger.cap_usd
    if side == "dev" and "new_parts" in sets and not mock():
        raise SystemExit("New parts never run on development (pre-declared: attraction and drive stay zero-shot)")
    allreq = load_requests(side, para)
    reqs = [r for s in sets for r in allreq[s][:n]]
    model = os.environ["METAAGENT_MODEL"]
    ask = R.openai_ask(model)
    RUNS.mkdir(parents=True, exist_ok=True)
    summary = {"side": side, "sets": sets, "n_per_set": n, "model": model, "backend": _backend(), "mock": mock(),
               "cap_usd": cap, "label": label, "systems": {}}
    stopped = None
    for system in systems:
        catalog = catalog_for(SYSTEMS[system][0])
        prompts = load_prompts(system)
        spec = TM.build_team(catalog, SYSTEMS[system][1], prompts) if catalog is not None else None
        path = RUNS / f"{label}_{system}_{side}{'_mock' if mock() else ''}.jsonl"
        _same_model(path, model)
        done = {r["request_id"] for r in _rows(path) if r["status"] == "ok"}     # errors are retried on a rerun
        todo = [r for r in reqs if r["request_id"] not in done]
        with ThreadPoolExecutor(max_workers=workers) as pool, open(path, "a") as out:
            futs = [pool.submit(CT.run_one, system, r, ledger, ask) if catalog is None else
                    pool.submit(run_one, system, catalog, spec, r, ledger, ask, label, prompts) for r in todo]
            for f in as_completed(futs):
                row = {**f.result(), "model": model}
                out.write(json.dumps(row) + "\n")
                out.flush()
                if row["status"] == "budget" or FATAL.search(row.get("error", "")):
                    stopped = row.get("error", "")[:120]
                    for g in futs:
                        g.cancel()
        rows = _rows(path)
        summary["systems"][system] = summarize([r for r in rows if r["request_id"] in {q["request_id"] for q in reqs}])
        if stopped:
            summary["stopped"] = stopped
            break
    summary["spent_usd"] = round(ledger.spent_usd - start_spent, 4)
    name = f"first_{label}_{side}{'_mock' if mock() else ''}.json"
    ((W.CACHE if mock() else OUT) / name).write_text(json.dumps(summary, indent=1))     # mock runs stay out of experiments/
    print(json.dumps(summary, indent=1))
    return summary


# -- recovery (secondary outcome) ------------------------------------------------------------------------------------

def run_branch(system, catalog, ckpt, req, change, action, ledger):
    """Restore the first-plan checkpoint, apply the change once, take `action`, score with the hidden checker."""
    after = {**req, "tables": change["tables"]}
    plan0 = ckpt["plan"]
    row = {"system": system, "request_id": req["request_id"], "set": req["set"], "change_id": change["change_id"],
           "kind": change["kind"], "probe": change["probe"], "plan_valid_after": change["plan_valid_after"],
           "action": action}
    start, hook = time.time(), Hook()
    with ledger.track(f"{system}:{change['change_id']}:{action}", "replay") as cost:
        try:
            if action == "continue":
                plan, res = plan0, {"completed": True, "path": [], "stalled": False}
            else:
                mas = TM.DynMAS.restore(None, ckpt["mas"], hooks=[hook])
                mas.broadcast(RC.change_message(change, TM.write_context(catalog, Q.public(after))))
                mas.broadcast(RC.memory_message(ckpt["memory"]))
                result = mas.run(RC.ENTRY[action], prefix=RC.prefix(action, plan0, change, RC.evidence(req, plan0, change)),
                                 max_transitions=config.HORIZON_TRANSITIONS, single_search=True)
                plan = TM.parse_plan(result.output) if result.completed else {}
                res = {"completed": result.completed, "path": result.path, "stalled": result.stalled}
            score = Q.check(after, plan)
            row.update(status="ok", success=score["success"], plan=plan, plan_changed=bool(plan) and plan != plan0, **res)
        except BudgetExceeded as err:
            row.update(status="budget", error=str(err))
        except Exception as err:
            row.update(status="error", error=f"{type(err).__name__}: {err}")
    row.update(usd=cost["usd"], tokens=cost["prompt"] + cost["completion"], tool_calls=hook.calls, flagged=hook.flagged,
               seconds=round(time.time() - start, 1))
    return row


def recover_all(systems, side, label, workers, max_usd, para=False):
    """For every valid first plan of `label`: generate changes once, bank every action, apply the rule. Changes are
    generated from the templated requests (their probes read the stated fallbacks); with --para the team's evidence
    quotes come from the paraphrased conversation it actually saw."""
    ledger = _ledger(max_usd)
    start_spent = ledger.spent_usd
    allreq = {r["request_id"]: r for rs in load_requests(side).values() for r in rs}
    view = {r["request_id"]: r for rs in load_requests(side, para).values() for r in rs} if para else allreq
    summary = {"side": side, "label": label, "mock": mock(), "model": os.environ["METAAGENT_MODEL"],
               "backend": _backend(), "systems": {}}
    stopped = None
    for system in systems:
        catalog = catalog_for(SYSTEMS[system][0])
        folder = CKPT / label / system
        ckpts = [json.loads(p.read_text()) for p in sorted(folder.glob("*.json"))] if folder.exists() else []
        path = RUNS / f"{label}_{system}_{side}_recovery{'_mock' if mock() else ''}.jsonl"
        _same_model(path, os.environ["METAAGENT_MODEL"])
        done = {(r["change_id"], r["action"]) for r in _rows(path) if r["status"] == "ok"}
        jobs, decisions = [], []
        for ck in ckpts:
            if not ck["valid"] or ck["request_id"] not in allreq:
                continue
            req = allreq[ck["request_id"]]
            for ch in RC.generate_changes(req, ck["plan"]):
                f = RC.facts(catalog, ck["memory"], ck["plan"], ch, req["names"], Q.load_rows({**req, "tables": ch["tables"]}),
                             req["nights"])
                decisions.append({"change_id": ch["change_id"], "rule": RC.rule(f), "facts": f,
                                  "plan_valid_after": ch["plan_valid_after"], "kind": ch["kind"]})
                jobs += [(ck, view.get(req["request_id"], req), ch, a) for a in RC.ACTIONS
                         if (ch["change_id"], a) not in done]
        with ThreadPoolExecutor(max_workers=workers) as pool, open(path, "a") as out:
            futs = [pool.submit(run_branch, system, catalog, ck, req, ch, a, ledger) for ck, req, ch, a in jobs]
            for fu in as_completed(futs):
                row = {**fu.result(), "model": os.environ["METAAGENT_MODEL"]}
                out.write(json.dumps(row) + "\n")
                out.flush()
                if row["status"] == "budget" or FATAL.search(row.get("error", "")):
                    stopped = row.get("error", "")[:120]
                    for g in futs:
                        g.cancel()
        summary["systems"][system] = summarize_recovery(_rows(path), decisions)
        if stopped:
            summary["stopped"] = stopped
            break
    summary["spent_usd"] = round(ledger.spent_usd - start_spent, 4)
    name = f"recovery_{label}_{side}{'_mock' if mock() else ''}.json"
    ((W.CACHE if mock() else OUT) / name).write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    return summary


def summarize_recovery(rows, decisions):
    ok = {(r["change_id"], r["action"]): r for r in rows if r["status"] == "ok"}
    changes = [d for d in decisions if all((d["change_id"], a) in ok for a in RC.ACTIONS)]
    out = {"changes": len(changes), "probes": sum(d["kind"].startswith(("within", "break")) for d in changes)}
    for a in RC.ACTIONS:
        out[f"always_{a}"] = sum(ok[(d["change_id"], a)]["success"] for d in changes)
    out["rule"] = sum(ok[(d["change_id"], d["rule"])]["success"] for d in changes)
    out["best_action"] = sum(any(ok[(d["change_id"], a)]["success"] for a in RC.ACTIONS) for d in changes)
    out["rule_revises"] = sum(d["rule"] == "revise_validate" for d in changes)
    out["unneeded_revisions"] = sum(d["rule"] == "revise_validate" and d["plan_valid_after"] for d in changes)
    out["missed_revisions"] = sum(d["rule"] == "continue" and not d["plan_valid_after"] for d in changes)
    out["usd"] = round(sum(r.get("usd", 0) for r in rows), 4)
    return out


def summarize(rows):
    out = {"n": len(rows), "status": {}}
    for r in rows:
        out["status"][r["status"]] = out["status"].get(r["status"], 0) + 1
    ok = [r for r in rows if r["status"] == "ok"]
    by_set = {}
    for r in ok:
        by_set.setdefault(r["set"], []).append(r)
    for s, rs in sorted(by_set.items()):
        out[s] = {"n": len(rs), "valid": sum(r["valid"] for r in rs), "overbooked": sum(r["overbooked"] for r in rs),
                  "underbooked": sum(r["underbooked"] for r in rs),
                  "reading_exact": sum(bool(r.get("reading_exact")) for r in rs) if "reading_exact" in rs[0] else None,
                  "usd": round(sum(r.get("team_usd", 0) + r.get("reader_usd", 0) for r in rs), 4),
                  "flagged": sum(r.get("flagged", 0) for r in rs)}
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Pass 6 first plans.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("first")
    f.add_argument("--systems", default="B,D")
    f.add_argument("--side", choices=["dev", "final"], default="dev")
    f.add_argument("--sets", default="known,new_limits")
    f.add_argument("--n", type=int, default=5, help="requests per set")
    f.add_argument("--workers", type=int, default=4)
    f.add_argument("--max-usd", type=float, default=None)
    f.add_argument("--label", default="smoke")
    f.add_argument("--para", action="store_true", help="use the paraphrased requests (paraphrase.py)")
    r = sub.add_parser("recover")
    r.add_argument("--systems", default="B,D")
    r.add_argument("--side", choices=["dev", "final"], default="dev")
    r.add_argument("--workers", type=int, default=4)
    r.add_argument("--max-usd", type=float, default=None)
    r.add_argument("--label", default="smoke")
    r.add_argument("--para", action="store_true")
    a = ap.parse_args(argv)
    if a.cmd == "recover":
        recover_all([s.strip() for s in a.systems.split(",") if s.strip()], a.side, a.label, a.workers, a.max_usd,
                    a.para)
        return
    if a.side == "final" and a.label == "smoke":
        raise SystemExit("final-side runs need an explicit --label (they are the test set; never tune on them)")
    systems = [s.strip() for s in a.systems.split(",") if s.strip()]
    bad = [s for s in systems if s not in SYSTEMS]
    if bad:
        raise SystemExit(f"unknown systems {bad}; choose from {list(SYSTEMS)}")
    first(systems, a.side, [s.strip() for s in a.sets.split(",")], a.n, a.workers, a.max_usd, a.label, a.para)


if __name__ == "__main__":
    main()
