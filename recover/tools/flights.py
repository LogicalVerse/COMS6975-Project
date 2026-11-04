"""User-visible flight tools that worker agents call from their code blocks.

`check_plan` only checks the requirements the agent passes in; it never sees the hidden scenario spec.
"""
import csv


def _mins(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def load_flights(path):
    with open(path) as f:
        return [{**r, "Price": int(r["Price"])} for r in csv.DictReader(f)]


def show_flights(path, max_price=None, latest_arrival=None):
    """Print flights sorted by price, optionally filtered by a price cap and a latest arrival time (HH:MM)."""
    rows = [r for r in load_flights(path)
            if (max_price is None or r["Price"] <= max_price)
            and (latest_arrival is None or _mins(r["ArrTime"]) <= _mins(latest_arrival))]
    rows.sort(key=lambda r: (r["Price"], r["ArrTime"]))
    print(f"{len(rows)} flight(s) (sorted by price):")
    for r in rows:
        print(f"  {r['FlightNumber']}  ${r['Price']}  dep {r['DepTime']}  arr {r['ArrTime']}")
    return rows


def check_plan(path, plan, requirements):
    """plan: {traveler: flight_number}; requirements: {traveler: {"max_price": int, "latest_arrival": "HH:MM",
    "same_flight_as": name or None}}. Prints each check and returns True if all pass."""
    flights = {r["FlightNumber"]: r for r in load_flights(path)}
    ok_all = True
    for name, req in requirements.items():
        fn = plan.get(name)
        f = flights.get(fn)
        checks = [("flight exists", f is not None)]
        if f is not None:
            if req.get("max_price") is not None:
                checks.append((f"price ${f['Price']} <= ${req['max_price']}", f["Price"] <= req["max_price"]))
            if req.get("latest_arrival"):
                checks.append((f"arrival {f['ArrTime']} <= {req['latest_arrival']}",
                               _mins(f["ArrTime"]) <= _mins(req["latest_arrival"])))
        if req.get("same_flight_as"):
            checks.append((f"same flight as {req['same_flight_as']}", fn == plan.get(req["same_flight_as"])))
        for label, ok in checks:
            print(f"  {name} ({fn}): {label}: {'PASS' if ok else 'FAIL'}")
            ok_all &= ok
    print("ALL CHECKS PASS" if ok_all else "SOME CHECKS FAIL")
    return ok_all
