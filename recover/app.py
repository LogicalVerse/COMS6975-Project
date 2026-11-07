"""Live front end: type a trip in plain English, get a booked plan; type a change, the trained coordinator responds.

    python -m recover.app routes [--match Denver]        # routes with real flight tables
    python -m recover.app new "<trip prompt>"            # analyse, store in PostgreSQL, plan with the team
    python -m recover.app update <project> "<change>"    # analyse, choose a recovery action, execute it
    python -m recover.app show <project>                 # what PostgreSQL holds for a project
    python -m recover.app flights <project>              # the project's flights, with who is booked
    python -m recover.app chat                           # the same, interactively

Live projects use the `recover_live` database, so they never mix with the study's data.
"""
import argparse
import json
import pickle
import sys
import uuid

from baseclass.LLM import LLM

from recover import config
from recover.data import travelplanner as tp
from recover.ledger import get_ledger
from recover.memory.encoder import encode_scenario
from recover.memory.state import compute_predicates, observe_change
from recover.memory.store import Store
from recover.runtime.actions import memory_requirements, render_plan, run_action, run_initial
from recover.tasks import checker
from recover.tasks.spec import Change, Scenario, Traveler

CONTROLLER_PATH = config.ROOT / "experiments" / "controller.pkl"   # committed, so a fresh clone can run the app
LIVE_DB = "postgresql+psycopg://recover:recover@localhost:5433/recover_live"

INTAKE = """You read a travel request and return JSON only:
{"origin": city, "dest": city, "messages": [{"speaker": traveler name, "text": what that traveler said}]}
Split the request into one message per traveler, keeping their wording exactly, including words like "must", "ideally"
and any fallback. If one person speaks for another, the speaker stays the person writing."""

CHANGE = """You read an update to a booked trip and return JSON only:
{"kind": "cancel" | "delay" | "fee" | "requirement" | "other", "flight_number": the flight affected or null,
 "new_arrival": new arrival as HH:MM or null, "new_price": total new price per passenger as an integer or null,
 "traveler": whose requirement changed or null, "deadline": their new latest arrival as HH:MM or null}
Use 24-hour times. If a fee is given without a total, leave new_price null and put the fee in "fee".
If the update names a traveler rather than a flight, use that traveler's flight from the current plan."""


class UserError(Exception):
    """A problem with the request that the person can fix."""


def ask_json(system, prompt, tag, purpose):
    llm = LLM(system_prompt=system)
    with get_ledger().track(tag, purpose):
        reply = llm.chat(prompt, temperature=0.0, response_format={"type": "json_object"})
    return json.loads(reply)


def find_route(origin, dest, tasks=None):
    tasks = tasks or tp.load_tasks()
    match = [t for t in tasks if t.origin.lower() == (origin or "").lower() and t.dest.lower() == (dest or "").lower()]
    if not match:
        raise UserError(f"No flight table for {origin} -> {dest}. Run `routes` to see the available routes.")
    return max(match, key=lambda t: len(t.flights))


def travelers_from_memory(records, speakers):
    """The team's understanding of each traveler, built from memory records (live projects have no hidden spec)."""
    names = list(dict.fromkeys(list(speakers) + [r["subject"] for r in records if r["kind"] in ("budget", "arrival_deadline")]))
    req = memory_requirements(names, records, Change("", "", "", False))
    out = []
    for name in names:
        limit = req[name]
        hard_price = limit["max_price"] if limit["max_price"] is not None else 10 ** 6
        hard_time = limit["latest_arrival"] or "23:59"
        out.append(Traveler(name, hard_price, True, hard_price, hard_time, True, hard_time,
                            companion=limit["same_flight_as"], companion_must=bool(limit["same_flight_as"])))
    return out


def repair_records(records):
    """A budget's limit must be money. If the encoder put a time there ("any time that day is fine"), losing it would
    silently remove the budget, so the time moves to that traveler's arrival record. Live app only: the sealed study's
    encoder is unchanged."""
    out = []
    for r in records:
        if r["kind"] == "budget" and ":" in str(r["limit_value"] or ""):
            time_limit = r["limit_value"]
            r = {**r, "limit_value": None, "strength": "strict"}
            if not any(x["kind"] == "arrival_deadline" and x["subject"] == r["subject"] for x in records):
                out.append({**r, "kind": "arrival_deadline", "value": time_limit, "strength": "flexible", "limit_value": time_limit})
        out.append(r)
    # An arrival limit of 00:00 can never be met by a same-day flight. The encoder writes it for "timing doesn't
    # matter" (about 1 in 30 live trips), which made good plans look invalid; "by midnight" also means no limit.
    return [r for r in out if not (r["kind"] == "arrival_deadline" and (r["limit_value"] or r["value"]) == "00:00")]


def new_trip(store, prompt, tasks=None, run=True):
    sid = f"live-{uuid.uuid4().hex[:8]}"
    get_ledger()
    parsed = ask_json(INTAKE, prompt, f"intake:{sid}", "live")
    task = find_route(parsed.get("origin"), parsed.get("dest"), tasks)
    messages = parsed.get("messages") or []
    if not messages:
        raise UserError("I could not find any traveler requirements in that message.")
    events = [{"event_id": f"e{i + 1}", "session": 1, "speaker": m["speaker"], "text": m["text"], "about": [m["speaker"]], "facts": []}
              for i, m in enumerate(messages)]
    table = config.TABLE_DIR / sid / "v0.csv"
    table.parent.mkdir(parents=True, exist_ok=True)
    checker.write_table(table, task.flights)
    scenario = Scenario(sid, task.task_id, "live", task.route, task.origin, task.dest, task.date, sid, "live", "live", [], events, str(table))
    records = repair_records(encode_scenario(store, scenario))
    store.put_records(sid, 1, records)
    scenario.travelers = travelers_from_memory(records, [m["speaker"] for m in messages])
    store.put_scenario(scenario)
    result = {"project": sid, "route": task.route, "date": task.date, "options": len(task.flights),
              "requirements": memory_requirements([t.name for t in scenario.travelers], records, Change("", "", "", False))}
    if run:
        row = run_initial(scenario)
        store.put_run(row)
        result.update(plan=row["plan"], valid=row["valid"], usd=row["usd"])
    return result


def parse_change(sid, prompt, plan, table):
    data = ask_json(CHANGE, f"Current plan:\n{render_plan(plan)}\n\nUpdate: {prompt}", f"change:{sid}", "live")
    kind = data.get("kind")
    if kind not in ("cancel", "delay", "fee", "requirement"):
        raise UserError("I can handle a cancellation, a delay, a fee or price change, or a new deadline.")
    fn = data.get("flight_number")
    if kind != "requirement" and fn not in table:
        raise UserError(f"Flight {fn} is not in this trip's flight table.")
    if kind == "fee" and data.get("new_price") is None and data.get("fee") is not None:
        data["new_price"] = table[fn]["Price"] + int(data["fee"])
    return data, kind, fn


def apply_change(data, kind, fn, sid, prompt, table_path, scenario_id=None, seq=1):
    """Write the new flight-table version and return the Change."""
    table = checker.load_table(table_path)
    change = Change(f"{sid}-u{seq}-{kind}", scenario_id or sid, kind, False, text=prompt)
    if kind == "cancel":
        change.flight_number = fn
        table.pop(fn)
    elif kind == "delay":
        change.flight_number, change.new_arrival = fn, data["new_arrival"]
        table[fn]["ArrTime"] = data["new_arrival"]
    elif kind == "fee":
        change.flight_number, change.new_price = fn, int(data["new_price"])
        table[fn]["Price"] = int(data["new_price"])
    else:
        change.requirement = {"traveler": data["traveler"], "deadline": data["deadline"]}
    path = config.TABLE_DIR / sid / f"{change.change_id}.csv"
    path.parent.mkdir(parents=True, exist_ok=True)
    checker.write_table(path, table.values())
    change.table_path = str(path)
    return change


def load_controller():
    if not CONTROLLER_PATH.exists():
        raise UserError("No trained controller yet: run `python -m recover.app export` first.")
    with open(CONTROLLER_PATH, "rb") as f:
        return pickle.load(f)


def choose_action(controller, predicates):
    import numpy as np
    from recover.memory.state import PREDICATES
    return controller.act(np.array([[float(predicates[p]) for p in PREDICATES]]))[0]


def update_trip(store, sid, prompt):
    scenario = next((s for s in store.get_scenarios("live") if s.scenario_id == sid), None)
    run = store.get_run(f"initial:{sid}")
    if not scenario or not run:
        raise UserError(f"Unknown project {sid}.")
    table0 = checker.load_table(scenario.table_path)
    data, kind, fn = parse_change(sid, prompt, run["plan"], table0)
    seq = len(store.get_changes(sid)) + 1
    change = apply_change(data, kind, fn, sid, prompt, scenario.table_path, seq=seq)
    records = store.get_records(sid)
    predicates = compute_predicates(records, run["plan"], table0, observe_change(change))
    action = choose_action(load_controller(), predicates)
    store.put_change(change)
    store.put_working_state(change.change_id, sid, predicates, config.config_hash())
    row = run_action(store, scenario, run, change, action, 1, records=records)
    store.put_replay(row)
    store.put_decision({"key": f"live|{change.change_id}", "system": "learned_flat", "change_id": change.change_id,
                        "action": action, "usd": row["usd"], "rationale": prompt})
    new_plan = row["plan"] if row["completed"] else run["plan"]
    # The new table and any new requirement become the project's current state.
    scenario.events.append({"event_id": f"e{len(scenario.events) + 1}", "session": 3, "speaker": "update", "text": prompt, "about": [], "facts": []})
    scenario.table_path = change.table_path
    if change.requirement:
        store.put_records(sid, 3, [{"subject": change.requirement["traveler"], "speaker": "update", "kind": "arrival_deadline",
                                    "value": change.requirement["deadline"], "strength": "mandatory", "limit_value": None,
                                    "source_event_ids": [scenario.events[-1]["event_id"]], "version": 2, "status": "confirmed"}])
        scenario.travelers = travelers_from_memory(store.get_records(sid), [t.name for t in scenario.travelers])
    store.put_scenario(scenario)
    updated = dict(run, plan=new_plan)
    store.put_run(updated)
    result = {"action": action, "plan": new_plan, "plan_valid_against_memory": bool(row["success"]), "finished": bool(row["completed"]),
              "usd": row["usd"], "retained": {k: v for k, v in predicates.items() if v}}
    if not row["success"]:
        result["warning"] = ("The team could not confirm a plan that meets every requirement. The plan shown may no longer "
                             "be valid; a traveler may need to relax a limit.")
    return result


def show(store, sid):
    run = store.get_run(f"initial:{sid}")
    return {"project": sid, "events": [{k: e[k] for k in ("event_id", "session", "speaker", "text")} for e in store.get_events(sid)],
            "memory": [{k: r[k] for k in ("subject", "kind", "value", "strength", "limit_value", "source_event_ids")} for r in store.get_records(sid)],
            "plan": run and run["plan"], "changes": [c.text for c in store.get_changes(sid)],
            "decisions": [{k: d[k] for k in ("action", "usd")} for d in store.get_decisions("learned_flat") if (d["change_id"] or "").startswith(sid)]}


def flights(store, sid):
    """Current flight table of a project, cheapest first, marking who is booked on each flight."""
    scenario = next((s for s in store.get_scenarios("live") if s.scenario_id == sid), None)
    run = store.get_run(f"initial:{sid}")
    if not scenario or not run:
        raise UserError(f"Unknown project {sid}.")
    booked = {}
    for name, fn in run["plan"].items():
        booked.setdefault(fn, []).append(name)
    rows = sorted(checker.load_table(scenario.table_path).values(), key=lambda r: r["Price"])
    return "\n".join(f"{r['FlightNumber']}  ${r['Price']}  dep {r['DepTime']}  arr {r['ArrTime']}"
                     + (f"  <- {', '.join(booked[r['FlightNumber']])}" if r["FlightNumber"] in booked else "") for r in rows)


def export_controller():
    """Fit the flat controller on the full training bank with the frozen settings. Reads pass-2 train data only."""
    from recover.learn.bank import build_bank
    from recover.learn.models import fit_controllers
    from recover.analysis import _outcome_rule
    url = LIVE_DB.replace("recover_live", "recover2")
    store = Store(url)
    runs = {r["scenario_id"]: r for r in store.get_runs("initial")}
    train = build_bank(store, "train", runs, _outcome_rule(store)[0])
    controllers = fit_controllers(train, train.nodes(), seed=0)
    with open(CONTROLLER_PATH, "wb") as f:
        pickle.dump(controllers["flat"], f)
    return f"controller trained on {len(train.change_ids)} change points -> {CONTROLLER_PATH}"


def _print(result):
    print(json.dumps(result, indent=2, default=str))


def chat(store):
    print('Describe a trip, for example: "Maya and Leo fly from Las Vegas to Denver. ..." Type quit to leave.')
    sid = None
    while True:
        try:
            line = input("update> " if sid else "trip> ").strip()
        except EOFError:
            return
        if line.lower() in ("quit", "exit"):
            return
        if not line:
            continue
        try:
            result = update_trip(store, sid, line) if sid else new_trip(store, line)
            sid = sid or result["project"]
            _print(result)
        except UserError as e:
            print(f"Sorry: {e}")


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="command", required=True)
    r = sub.add_parser("routes")
    r.add_argument("--match", default="")
    n = sub.add_parser("new")
    n.add_argument("prompt")
    u = sub.add_parser("update")
    u.add_argument("project")
    u.add_argument("prompt")
    s = sub.add_parser("show")
    s.add_argument("project")
    f = sub.add_parser("flights")
    f.add_argument("project")
    sub.add_parser("chat")
    sub.add_parser("export")
    args = p.parse_args(argv)
    tp.download()   # no-op once the TravelPlanner files are present
    if args.command == "export":
        print(export_controller())
        return
    if args.command == "routes":
        for route in sorted({t.route for t in tp.load_tasks() if args.match.lower() in t.route.lower()}):
            print(route)
        return
    store = Store(config.DB_URL if "recover_live" in config.DB_URL else LIVE_DB)
    try:
        if args.command == "new":
            _print(new_trip(store, args.prompt))
        elif args.command == "update":
            _print(update_trip(store, args.project, args.prompt))
        elif args.command == "show":
            _print(show(store, args.project))
        elif args.command == "flights":
            print(flights(store, args.project))
        else:
            chat(store)
    except UserError as e:
        print(f"Sorry: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
