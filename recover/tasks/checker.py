"""Deterministic scoring of a plan against hidden hard constraints, and the oracle solver.

This is the hidden evaluator. Workers get a separate, user-visible validation tool (recover.tools.flights)
that only checks the requirements the workers themselves pass in.
"""
import csv
import hashlib
import io
import os

from recover import config
from recover.tasks.spec import to_min


def load_table(path):
    with open(path) as f:
        return {r["FlightNumber"]: {**r, "Price": int(r["Price"])} for r in csv.DictReader(f)}


def _csv_text(flights):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=["FlightNumber", "Price", "DepTime", "ArrTime"])
    w.writeheader()
    for row in sorted(flights, key=lambda r: r["DepTime"]):
        w.writerow({k: row[k] for k in w.fieldnames})
    return buf.getvalue()


def write_table(path, flights):
    with open(path, "w", newline="") as f:
        f.write(_csv_text(flights))


def put_table(flights, owner):
    """Write an immutable flight table and return its path. The name is a hash of (owner, content): it reveals
    nothing about the scenario or change to the agents who read it, and each version gets its own file."""
    text = _csv_text(flights)
    path = config.TABLE_DIR / f"{hashlib.sha256((owner + chr(10) + text).encode()).hexdigest()[:16]}.csv"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(text, newline="")
        os.chmod(tmp, 0o444)   # read-only: a branch's tool code cannot silently rewrite a shared version
        os.replace(tmp, path)
    return str(path)


def sha_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def valid_for(traveler, flight):
    return flight["Price"] <= traveler.hard_budget and to_min(flight["ArrTime"]) <= to_min(traveler.hard_deadline)


def check_plan(plan, travelers, table):
    """plan: {name: flight_number} or None. Returns success, constraint satisfaction, per-constraint detail.

    Constraints per traveler: assigned an existing flight, budget, deadline, and (if required) same flight as
    their companion. Missing content fails every constraint of that traveler.
    """
    plan = {k.lower(): v for k, v in (plan or {}).items()}
    detail = []
    for t in travelers:
        fn = plan.get(t.name.lower())
        flight = table.get(fn) if fn else None
        detail.append((t.name, "assigned", flight is not None))
        detail.append((t.name, "budget", flight is not None and flight["Price"] <= t.hard_budget))
        detail.append((t.name, "deadline", flight is not None and to_min(flight["ArrTime"]) <= to_min(t.hard_deadline)))
        if t.companion and t.companion_must:
            detail.append((t.name, "same_flight", flight is not None and fn == plan.get(t.companion.lower())))
    satisfied = sum(ok for *_, ok in detail)
    return {"success": satisfied == len(detail), "satisfaction": satisfied / len(detail), "detail": detail}


def oracle_plan(travelers, table):
    """Cheapest valid plan under the stated selection rule, or None if infeasible.

    Rule: A (no companion) takes the cheapest valid flight. B: if B must fly with A, both take the cheapest
    flight valid for both; if B prefers A's flight, B joins it when valid for B, else B's cheapest valid flight.
    """
    a, b = travelers
    flights = sorted(table.values(), key=lambda r: (r["Price"], r["ArrTime"]))
    if b.companion and b.companion_must:
        both = [f for f in flights if valid_for(a, f) and valid_for(b, f)]
        return {a.name: both[0]["FlightNumber"], b.name: both[0]["FlightNumber"]} if both else None
    a_ok = [f for f in flights if valid_for(a, f)]
    b_ok = [f for f in flights if valid_for(b, f)]
    if not a_ok or not b_ok:
        return None
    plan = {a.name: a_ok[0]["FlightNumber"]}
    if b.companion and valid_for(b, a_ok[0]):
        plan[b.name] = a_ok[0]["FlightNumber"]
    else:
        plan[b.name] = b_ok[0]["FlightNumber"]
    return plan
