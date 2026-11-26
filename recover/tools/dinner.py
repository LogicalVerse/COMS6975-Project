"""User-visible restaurant tools that worker agents call from their code blocks (dinner domain).

`check_dinner` only checks the requirements the agent passes in; it never sees the hidden scenario spec.
"""
import csv


def load_restaurants(path):
    with open(path) as f:
        return [{**r, "AvgCost": int(r["AvgCost"]), "Rating": float(r["Rating"])} for r in csv.DictReader(f)]


def _cuisines(r):
    return {c.strip().lower() for c in r["Cuisines"].split(",") if c.strip()}


def show_restaurants(path, max_cost=None, min_rating=None, avoid=None):
    """Print restaurants sorted by average cost per person, optionally filtered by a cost cap, a minimum rating and
    a list of cuisines to avoid."""
    avoid = {a.lower() for a in (avoid or [])}
    rows = [r for r in load_restaurants(path)
            if (max_cost is None or r["AvgCost"] <= max_cost) and (min_rating is None or r["Rating"] >= min_rating)
            and not (avoid & _cuisines(r))]
    rows.sort(key=lambda r: (r["AvgCost"], -r["Rating"], r["RestaurantId"]))
    print(f"{len(rows)} restaurant(s) (sorted by cost); refer to them by RestaurantId:")
    for r in rows:
        print(f"  {r['RestaurantId']} ({r['Name']})  ${r['AvgCost']}/person  rating {r['Rating']}  {r['Cuisines']}")
    return rows


def resolve(rest, value):
    """A RestaurantId, or a restaurant's exact name (longest name the value starts with) -> RestaurantId."""
    value = str(value or "").strip().strip("*").strip()
    if value.upper() in rest:
        return value.upper()
    hits = sorted((r["Name"] for r in rest.values() if value.lower().startswith(r["Name"].lower())), key=len)
    return next((rid for rid, r in rest.items() if hits and r["Name"] == hits[-1]), None)


def check_dinner(path, plan, requirements):
    """plan: {traveler: restaurant id}; requirements: {traveler: {"max_cost": int or None, "min_rating": number or
    None, "avoid": [cuisines]}}. Prints each check and returns True if all pass."""
    rest = {r["RestaurantId"]: r for r in load_restaurants(path)}
    ok_all = True
    for name, req in requirements.items():
        rid = resolve(rest, plan.get(name))
        if rid and rid != plan.get(name):
            print(f"  (read {plan.get(name)!r} as {rid}; write restaurant ids such as {rid} in the plan)")
        r = rest.get(rid)
        checks = [("restaurant exists", r is not None)]
        if r is not None:
            if req.get("max_cost") is not None:
                checks.append((f"cost ${r['AvgCost']} <= ${req['max_cost']}", r["AvgCost"] <= req["max_cost"]))
            if req.get("min_rating") is not None:
                checks.append((f"rating {r['Rating']} >= {req['min_rating']}", r["Rating"] >= float(req["min_rating"])))
            for c in req.get("avoid") or []:
                checks.append((f"does not serve {c}", c.lower() not in _cuisines(r)))
        for label, ok in checks:
            print(f"  {name} ({rid}): {label}: {'PASS' if ok else 'FAIL'}")
            ok_all &= ok
    print("ALL CHECKS PASS" if ok_all else "SOME CHECKS FAIL")
    return ok_all
