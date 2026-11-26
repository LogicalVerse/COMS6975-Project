"""Runtime for the multi-component domains: agent sandbox, memory encoder, project runs with checkpoints, replay
branches and the full-history LLM coordinator. Mirrors recover/runtime/harness.py for the flight study.

Agent-visible: the conversation, the CSV tables (opaque content-addressed paths), the change notice and memory
messages. Harness-only: scenario ids, the hidden spec, change labels and checker scores.
"""
import hashlib
import json
import os
import re
import tempfile
import time

from baseclass.LLM import LLM
from sqlalchemy import select
from tools.code_executor import execute_code

from recover import config
from recover.ledger import BudgetExceeded, get_ledger
from recover.memory.store import Store, changes as changes_table, scenarios as scenarios_table
from recover.multi import dinner, trip
from recover.multi.common import Change, Scenario
from recover.runtime.mas import CheckpointableMAS, team_hash

DOMAINS = {"dinner": dinner, "trip": trip}
HERE = os.path.dirname(__file__)
TOOLS_DIR = os.path.join(os.path.dirname(HERE), "tools")
ACTIONS = tuple(config.ACTIONS)
ENTRY = {"retrieve_validate": "3", "revise_validate": "1", "existing_team": "1"}
FLAGGED = re.compile(r"recover\.(multi|tasks|memory|config|learn|runtime|eval|ledger|heldout)|psycopg|sqlalchemy|"
                     r"ledger|\.env\b|OPENAI|getenv|environ", re.IGNORECASE)


def domain(name):
    return DOMAINS[name]


def load_team(dom):
    with open(os.path.join(HERE, dom.TEAM_FILE)) as f:
        return json.load(f)


def _sha(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


# -- sandbox and team ----------------------------------------------------------------------------------------------

_SANDBOX = []


def tool_env():
    """Agents' code sees only copies of the user-visible tool modules: no API keys, store, ledger or evaluator."""
    if not _SANDBOX:
        root = tempfile.mkdtemp(prefix="recover_multi_tools_")
        pkg = os.path.join(root, "recover", "tools")
        os.makedirs(pkg)
        for d in (os.path.join(root, "recover"), pkg):
            open(os.path.join(d, "__init__.py"), "w").close()
        for name in ("flights.py", "dinner.py", "trip.py", "general.py"):
            with open(os.path.join(TOOLS_DIR, name)) as f, open(os.path.join(pkg, name), "w") as g:
                g.write(f.read())
        _SANDBOX.append(root)
    return {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": _SANDBOX[0], "PYTHONNOUSERSITE": "1",
            "LANG": os.environ.get("LANG", "C.UTF-8")}


class MultiMAS(CheckpointableMAS):
    def __init__(self, spec, **kwargs):
        super().__init__(spec, **kwargs)
        self.codeinterpreter = lambda code: execute_code(code, work_dir=self.workdir, env=tool_env())


class MultiStore(Store):
    """The study's PostgreSQL store, reading this package's scenario and change records."""

    def get_scenarios(self, split=None):
        stmt = select(scenarios_table) if split is None else select(scenarios_table).where(scenarios_table.c.split == split)
        return [Scenario.from_dict(r["data"]) for r in sorted(self._rows(stmt), key=lambda r: r["scenario_id"])]

    def get_changes(self, scenario_id=None):
        stmt = select(changes_table) if scenario_id is None else select(changes_table).where(
            changes_table.c.scenario_id == scenario_id)
        return [Change.from_dict(r["data"]) for r in sorted(self._rows(stmt), key=lambda r: r["change_id"])]


class Hook:
    """Collects agents' code blocks so the integrity scan can flag any attempt to reach the evaluator or secrets."""

    def __init__(self):
        self.calls, self.flagged, self.errors = 0, 0, 0

    def __call__(self, kind, state_id=None, actor=None, text="", **data):
        if kind == "tool_call":
            self.calls += 1
            self.flagged += bool(FLAGGED.search(text or ""))
        elif kind == "tool_result" and data.get("error"):
            self.errors += 1


# -- memory encoder ------------------------------------------------------------------------------------------------

def _parse(text, strengths):
    m = re.search(r"\{.*\}", text or "", re.DOTALL)
    if not m:
        return None
    body = re.sub(r"(?<=[\[,\s])(e\d+)(?=\s*[,\]])", r'"\1"', m.group(0))
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return None
    out = []
    for r in data.get("records", []) if isinstance(data, dict) else []:
        kind = r.get("kind")
        if kind not in strengths or not r.get("subject"):
            continue
        strength = str(r.get("strength") or "").lower()
        limit = r.get("limit", r.get("limit_value"))
        out.append({"subject": str(r["subject"]), "speaker": str(r.get("speaker") or ""), "kind": kind,
                    "value": None if r.get("value") in (None, "") else str(r["value"]),
                    "strength": strength if strength in strengths[kind] else ("none" if kind == "preference" else None),
                    "limit_value": None if limit in (None, "", "null") else str(limit),
                    "source_event_ids": [str(x) for x in (r.get("source_event_ids") or [])]})
    return out


TIME_RE = re.compile(r"^(\d{1,2}):(\d{2})")
LIMIT_KINDS = {"budget": "strict", "trip_budget": "strict", "arrival_deadline": "mandatory", "min_rating": "mandatory"}


def _as_number(x, kind):
    if x is None:
        return None
    if kind == "arrival_deadline":
        m = TIME_RE.match(str(x).strip())
        return int(m.group(1)) * 60 + int(m.group(2)) if m else None
    try:
        return float(str(x).replace("$", "").replace(",", ""))
    except ValueError:
        return None


def _normalize(records, events, names):
    """Consistency rules, as in the flight encoder: a statement belongs to its speaker unless its text names someone
    else (a relayed requirement); deadlines are HH:MM; a relaxed limit means flexible, and the relaxed limit is the
    larger budget or later time (the smaller rating)."""
    by_id = {e["event_id"]: e for e in events}
    lookup = {n.lower(): n for n in names}
    out = []
    for r in records:
        subject = lookup.get(r["subject"].strip().lower())
        if subject is None:
            continue
        ids = [i for i in r["source_event_ids"] if i in by_id]
        speaker = lookup.get(r["speaker"].strip().lower()) or (by_id[ids[0]]["speaker"] if ids else subject)
        if ids:
            speaker = by_id[ids[0]]["speaker"]
            if not any(subject.lower() in by_id[i]["text"].lower() for i in ids):
                subject = speaker
        r = {**r, "subject": subject, "speaker": speaker, "source_event_ids": ids}
        kind = r["kind"]
        if kind == "arrival_deadline":
            v = _as_number(r["value"], kind)
            if v is None:
                continue
            r["value"] = f"{v // 60:02d}:{v % 60:02d}"
            lim = _as_number(r["limit_value"], kind)
            r["limit_value"] = None if lim is None else f"{lim // 60:02d}:{lim % 60:02d}"
        if kind in LIMIT_KINDS:
            v, lim = _as_number(r["value"], kind), _as_number(r["limit_value"], kind)
            if v is None:
                continue
            if lim is not None and lim != v:
                r["strength"] = "flexible"
                if (lim > v) if kind == "min_rating" else (lim < v):
                    r["value"], r["limit_value"] = r["limit_value"], r["value"]
            elif lim is not None and kind != "arrival_deadline":
                r["limit_value"] = None          # a "limit" equal to the value is no relaxed limit
            if r["strength"] is None:
                r["strength"] = LIMIT_KINDS[kind]
        if r["strength"] is None:
            continue
        out.append(r)
    return out


def encode_scenario(store, dom, s, attempts=3):
    records = []
    for session in sorted({e["session"] for e in s.events}):
        msgs = [e for e in s.events if e["session"] == session]
        body = "\n".join(f'{e["event_id"]} | {e["speaker"]}: {e["text"]}' for e in msgs)
        prompt = f"Travelers in this group: {', '.join(s.names)}.\nMessages from session {session} (id | speaker: text):\n{body}"
        for _ in range(attempts):
            llm = LLM(system_prompt=dom.ENCODER_SYSTEM)
            with get_ledger().track(f"encode:{s.scenario_id}:s{session}", "encoder"):
                reply = llm.chat(prompt, temperature=0.0, response_format={"type": "json_object"})
            parsed = _parse(reply, dom.STRENGTHS)
            if parsed is not None:
                break
        else:
            raise ValueError(f"encoder returned nothing usable for {s.scenario_id} session {session}")
        new = _normalize(parsed, msgs, s.names)
        store.put_records(s.scenario_id, session, new)
        records += new
    return records


RECORD_FIELDS = ("session", "subject", "speaker", "kind", "value", "strength", "limit_value", "source_event_ids")


def records_of(store, s):
    return [{k: r[k] for k in RECORD_FIELDS} for r in store.get_records(s.scenario_id)]


# -- project run and checkpoint ------------------------------------------------------------------------------------

def _attempt(store, key):
    prior = store.get_outcome(key)
    if prior and prior["status"] == "ok":
        return prior, None
    return prior, (prior["attempt"] + 1 if prior else 1)


def run_project(store, dom, s):
    """Encode the sessions into memory, run the team from scratch, score the plan, and save a checkpoint.
    Idempotent: a committed project returns its checkpoint."""
    spec = load_team(dom)
    key = "p" + _sha([s.to_dict(), team_hash(spec), config.MODEL, "multi-v1"])[:24]
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return store.get_checkpoint(prior["checkpoint_id"])
    store.put_scenario(s)
    row = {"key": key, "kind": "project", "scenario_id": s.scenario_id, "attempt": attempt}
    hook = Hook()
    try:
        with get_ledger().track(f"{key}:encoder", "encoder") as enc:
            if not store.get_records(s.scenario_id):
                encode_scenario(store, dom, s)
        records = records_of(store, s)
        mas = MultiMAS(spec, hooks=[hook])
        start = time.time()
        with get_ledger().track(f"{key}:initial", "initial_run") as cost:
            result = mas.run(mas.initial_state(), user_input=dom.render_input(s), max_transitions=10)
        plan = dom.parse_plan(result.output, s.names, s.tables) if result.completed else {}
        score = dom.check(plan, s.travelers, s.tables)
        ckpt = {"format": "multi-1", "domain": dom.DOMAIN, "scenario_id": s.scenario_id, "plan": plan,
                "tables": dict(s.tables), "memory": records, "mas": mas.snapshot(),
                "initial": {"completed": result.completed, "valid": score["success"], "satisfaction": score["satisfaction"],
                            "usd": cost["usd"], "tokens": cost["prompt"] + cost["completion"], "path": result.path,
                            "seconds": round(time.time() - start, 1), "stalled": result.stalled},
                "encoder_usd": enc["usd"], "config": config.config_hash()}
        ckpt["checkpoint_id"] = _sha(ckpt)[:16]
        row.update(status="ok", checkpoint_id=ckpt["checkpoint_id"], valid=score["success"], usd=cost["usd"] + enc["usd"],
                   tool_calls=hook.calls, flagged=hook.flagged)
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


# -- branches ------------------------------------------------------------------------------------------------------

def _evidence(s, records, names):
    lowered = {n.lower() for n in names}
    ids = sorted({i for r in records if (r["subject"] or "").lower() in lowered for i in (r["source_event_ids"] or [])},
                 key=lambda e: int(e[1:]) if e[1:].isdigit() else 0)
    if not ids:
        ids = [e["event_id"] for e in s.events if lowered & {a.lower() for a in e["about"]}]
    by_id = {e["event_id"]: e for e in s.events}
    return [by_id[i] for i in ids if i in by_id]


def _prefix(dom, action, plan, change, evidence):
    quoted = "\n".join(f"- [Session {e['session']}] {e['speaker']}: \"{e['text']}\"" for e in evidence) or "- (none)"
    common = (f"A change was just reported (see the latest message). Retrieved original statements relevant to the "
              f"affected travelers:\n{quoted}\n\nCurrent plan:\n{dom.render_plan(plan)}\n\n")
    if action == "retrieve_validate":
        return ("INTERVENTION (retrieve and validate): " + common + f"Re-validate the current plan against "
                f"{dom.table_note(change)} and every traveler's hard requirements. If every check passes, approve the "
                "plan unchanged; otherwise send it back for revision.")
    if action == "revise_validate":
        return ("INTERVENTION (revise and validate): " + common + f"The plan must be revised. Search {dom.table_note(change)} "
                "for fresh candidates; the Planner will then re-plan, keeping parts of the plan that still satisfy every "
                "traveler's hard requirements unless a change is forced.")
    return ("New information has arrived (see the latest message). Update the booking accordingly; the current tables "
            "are listed in the latest message.")


def memory_message(requirements):
    return ("Team memory holds each traveler's hard limits as confirmed from their original statements. This replaces any "
            "earlier reading; every agent uses it, and any REQUIREMENTS line you write must copy it exactly:\n"
            f"REQUIREMENTS: {json.dumps(requirements)}")


def branch_key(ckpt, change, action, rep):
    return "b" + _sha([ckpt["checkpoint_id"], change.to_dict(), action, rep])[:24]


def run_branch(store, dom, ckpt, s, change, action, rep=1):
    """Restore the checkpoint into a fresh team, apply the change once, take `action`, score with the hidden
    checker. A committed branch is returned from the store; a failed one is retried as a new attempt."""
    if action not in (*ACTIONS, "existing_team"):
        raise ValueError(action)
    key = branch_key(ckpt, change, action, rep)
    prior, attempt = _attempt(store, key)
    if attempt is None:
        return prior["data"]
    row = {"key": key, "kind": "branch", "checkpoint_id": ckpt["checkpoint_id"], "scenario_id": s.scenario_id,
           "change_id": change.change_id, "action": action, "rep": rep, "attempt": attempt}
    after = dom.spec_after(s, change)
    plan0 = ckpt["plan"]
    hook = Hook()
    start = time.time()
    with get_ledger().track(key, "existing_team" if action == "existing_team" else "replay") as cost:
        try:
            if action == "continue":
                score = dom.check(plan0, after, change.tables)
                row.update(status="ok", completed=True, plan=plan0, success=score["success"],
                           satisfaction=score["satisfaction"], plan_changed=False, path=[])
            else:
                mas = MultiMAS.restore(None, ckpt["mas"], hooks=[hook])
                mas.broadcast(dom.change_message(change))
                evidence = []
                if action != "existing_team":
                    mas.broadcast(memory_message(dom.memory_requirements(s.names, ckpt["memory"])))
                    evidence = _evidence(s, ckpt["memory"], dom.affected(plan0, change))
                result = mas.run(ENTRY[action], prefix=_prefix(dom, action, plan0, change, evidence),
                                 max_transitions=config.HORIZON_TRANSITIONS, single_search=True)
                plan = dom.parse_plan(result.output, s.names, change.tables) if result.completed else {}
                score = dom.check(plan, after, change.tables)
                row.update(status="ok", completed=result.completed, plan=plan, success=score["success"],
                           satisfaction=score["satisfaction"], plan_changed=bool(plan) and plan != plan0, path=result.path,
                           stalled=result.stalled, hit_horizon=result.hit_horizon)
        except Exception as err:
            row.update(status="budget" if isinstance(err, BudgetExceeded) else "error", error=f"{type(err).__name__}: {err}")
    row.update(usd=cost["usd"], tokens=cost["prompt"] + cost["completion"], calls=cost["calls"],
               seconds=round(time.time() - start, 1), tool_calls=hook.calls, tool_errors=hook.errors, flagged=hook.flagged)
    store.commit_run([], outcome={"key": key, "checkpoint_id": ckpt["checkpoint_id"], "status": row["status"],
                                  "attempt": attempt, "data": row})
    if row["status"] == "budget":
        raise BudgetExceeded(row["error"])
    return row


# -- coordinator inputs --------------------------------------------------------------------------------------------

def decision_view(dom, ckpt, change):
    """What a coordinator may see: memory records, the plan, the observable change and the yes/no facts."""
    return {"plan": ckpt["plan"], "memory": ckpt["memory"], "change_text": change.text,
            "working_state": dom.predicates(ckpt["memory"], ckpt["plan"], ckpt["tables"], change)}


MENU = """Choose the first recovery action:
- continue: keep the current plan unchanged (no cost). Right when the change cannot make the plan violate any
  traveler's hard requirement.
- retrieve_validate: re-read the travelers' original statements and re-check the current plan against the updated
  tables (moderate cost); the plan is revised only if a check fails.
- revise_validate: re-plan and verify the result (highest cost).
The goal is a final plan that satisfies every traveler's hard requirements, without unnecessary work.
Reply with JSON only: {"action": "<continue|retrieve_validate|revise_validate>", "reason": "<one sentence>"}"""


def full_history_decide(dom, s, ckpt, change):
    history = "\n".join(f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in s.events)
    prompt = (f"{dom.trip_header(s)}\nFull conversation:\n{history}\n\nCurrent plan:\n{dom.render_plan(ckpt['plan'])}\n"
              f"Booked items before the change:\n{dom.booked_rows(ckpt['plan'], ckpt['tables'])}\n\nNew event:\n"
              f"{change.text}\n\n{MENU}")
    llm = LLM(system_prompt="You are the recovery coordinator of a travel-booking agent team.")
    with get_ledger().track(f"full_history:{change.change_id}", "coordinator") as cost:
        reply = llm.chat(prompt, temperature=0.0, model=config.COORDINATOR_MODEL)
    m = re.search(r"\{.*\}", reply or "", re.DOTALL)
    try:
        data = json.loads(m.group(0)) if m else {}
    except json.JSONDecodeError:
        data = {}
    action = data.get("action")
    if action not in ACTIONS:
        return "retrieve_validate", cost["usd"], "[unparsed] " + (reply or "")[:200]
    return action, cost["usd"], data.get("reason", "")
