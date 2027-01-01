"""Pass 6 continuity systems: pass 5's two teams, unchanged, on pass-6 requests.

  A  pass 5's fixed generic team (recover/multi/general.py build_team(None))
  C  pass 5's Schema Agent (old 3-part x 4-field menu) + the team built from its schema

Their tools need pass 4's normalized tables, so this module writes them from the same per-request raw rows, keeping
the row ids as the identifiers (FlightNumber = F01, HotelId = H01, RestaurantId = R01). Plans therefore score with the
same hidden checker. Nothing in passes 4-5 is edited; their code is imported as it is.
"""
import json
import re
import time
from types import SimpleNamespace

from recover.dyn import requests as Q
from recover.multi import general, trip
from recover.multi.data import _clean_name
from recover.multi.runtime import Hook, MultiMAS

ATTEMPTS = 3


def pass5_tables(req, rows=None):
    """Pass-4-format CSVs for flights, hotels and restaurants of one request."""
    rows = rows or Q.load_rows(req)
    num = Q._num
    flights = [{"FlightNumber": r["id"], "Price": int(num(r["Price"])), "DepTime": r["DepTime"], "ArrTime": r["ArrTime"]}
               for r in rows["flights"]]
    hotels = [{"HotelId": r["id"], "Name": _clean_name(r["NAME"]), "RoomType": r["room type"],
               "PricePerNight": int(num(r["price"])), "MinNights": int(num(r["minimum nights"])),
               "MaxOccupancy": int(num(r["maximum occupancy"])), "HouseRules": r["house_rules"] or "None"}
              for r in rows["accommodations"]]
    rests = [{"RestaurantId": r["id"], "Name": _clean_name(r["Name"]),
              "Cuisines": ", ".join(c.strip() for c in r["Cuisines"].split(",")), "AvgCost": int(num(r["Average Cost"])),
              "Rating": round(float(num(r["Aggregate Rating"])), 1)} for r in rows["restaurants"]]
    owner = f"pass6-continuity:{req['request_id']}"
    return {"flights": trip.write("flights", flights, owner), "hotels": trip.write("hotels", hotels, owner),
            "restaurants": trip.write("restaurants", rests, owner)}


def schema_agent(req, ask):
    """Pass 5's Schema Agent prompt and normalizer, on this request's conversation."""
    convo = Q.render(req)
    raw = None
    for _ in range(ATTEMPTS):
        reply = ask(general.SCHEMA_SYSTEM, f"Travelers: {', '.join(req['names'])}.\nConversation:\n{convo}")
        m = re.search(r"\{.*\}", reply or "", re.DOTALL)
        try:
            raw = json.loads(m.group(0)) if m else None
        except json.JSONDecodeError:
            raw = None
        if raw is not None:
            break
    return general.normalize_schema(raw or {}, req["names"])


def run_one(system, req, ledger, ask, retries=1):
    """A or C on one request: the same row shape as run.run_one."""
    pub = Q.public(req)
    row = {"system": system, "request_id": req["request_id"], "set": req["set"], "type": req["type"]}
    start, hook = time.time(), Hook()
    try:
        tables = pass5_tables(req)
        schema = None
        if system == "C":
            with ledger.track(f"C:{req['request_id']}:schema", "schema_agent") as sc:
                schema = schema_agent(pub, ask)
            row.update(schema=schema, reader_usd=sc["usd"])
        spec = general.build_team(schema)
        s = SimpleNamespace(tables=tables, events=pub["events"])
        plan, attempts = {}, 0
        with ledger.track(f"{system}:{req['request_id']}:team", "initial_run") as cost:
            while not plan and attempts <= retries:
                attempts += 1
                mas = MultiMAS(spec, hooks=[hook])
                result = mas.run(mas.initial_state(), user_input=general.render_input(s), max_transitions=10)
                plan = general.parse_plan(result.output, req["names"]) if result.completed else {}
                plan = {k: v for k, v in plan.items() if v} if plan else {}
        score = Q.check(req, plan)
        row.update(status="ok", plan=plan, valid=score["success"], satisfaction=round(score["satisfaction"], 4),
                   overbooked=score["overbooked"], underbooked=score["underbooked"], booked=score["booked"],
                   failed=[c[1] for c in score["checks"] if not c[2]][:6], attempts=attempts, team_usd=cost["usd"],
                   tokens=cost["prompt"] + cost["completion"], tool_calls=hook.calls, flagged=hook.flagged,
                   tool_errors=hook.errors, path=result.path, stalled=result.stalled)
    except Exception as err:
        from recover.ledger import BudgetExceeded
        row.update(status="budget" if isinstance(err, BudgetExceeded) else "error", error=f"{type(err).__name__}: {err}")
    row["seconds"] = round(time.time() - start, 1)
    return row
