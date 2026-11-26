"""User-visible trip tools (flight + hotel + restaurant) that worker agents call from their code blocks.

Costs: a traveler's total = their flight + their equal share of the hotel's cost for the stay + the dinner's average
cost per person. `check_trip` only checks the requirements the agent passes in; it never sees the hidden spec.
"""
import csv


def _mins(hhmm):
    h, m = str(hhmm).split(":")
    return int(h) * 60 + int(m)


def _read(path):
    with open(path) as f:
        return list(csv.DictReader(f))


def load_flights(path):
    return [{**r, "Price": int(r["Price"])} for r in _read(path)]


def load_hotels(path):
    return [{**r, "PricePerNight": int(r["PricePerNight"]), "MinNights": int(r["MinNights"]),
             "MaxOccupancy": int(r["MaxOccupancy"])} for r in _read(path)]


def load_restaurants(path):
    return [{**r, "AvgCost": int(r["AvgCost"]), "Rating": float(r["Rating"])} for r in _read(path)]


def _allows_pets(h):
    return "no pets" not in (h["HouseRules"] or "").lower()


def _cuisines(r):
    return {c.strip().lower() for c in r["Cuisines"].split(",") if c.strip()}


def show_flights(path, max_price=None, latest_arrival=None):
    rows = [f for f in load_flights(path) if (max_price is None or f["Price"] <= max_price)
            and (not latest_arrival or _mins(f["ArrTime"]) <= _mins(latest_arrival))]
    rows.sort(key=lambda f: (f["Price"], f["ArrTime"]))
    print(f"{len(rows)} flight(s) (sorted by price):")
    for f in rows:
        print(f"  {f['FlightNumber']}  ${f['Price']}  dep {f['DepTime']}  arr {f['ArrTime']}")
    return rows


def show_hotels(path, pets=False, guests=2, nights=2, max_price_per_night=None):
    rows = [h for h in load_hotels(path) if h["MaxOccupancy"] >= guests and h["MinNights"] <= nights
            and (not pets or _allows_pets(h)) and (max_price_per_night is None or h["PricePerNight"] <= max_price_per_night)]
    rows.sort(key=lambda h: (h["PricePerNight"], h["HotelId"]))
    print(f"{len(rows)} hotel(s) (sorted by price per night):")
    for h in rows:
        print(f"  {h['HotelId']}  ${h['PricePerNight']}/night  {h['RoomType']}  sleeps {h['MaxOccupancy']}  "
              f"min {h['MinNights']} nights  rules: {h['HouseRules']}")
    return rows


def show_restaurants(path, avoid=None, max_cost=None):
    avoid = {a.lower() for a in (avoid or [])}
    rows = [r for r in load_restaurants(path) if not (avoid & _cuisines(r)) and (max_cost is None or r["AvgCost"] <= max_cost)]
    rows.sort(key=lambda r: (r["AvgCost"], r["RestaurantId"]))
    print(f"{len(rows)} restaurant(s) (sorted by cost):")
    for r in rows:
        print(f"  {r['RestaurantId']}  ${r['AvgCost']}/person  rating {r['Rating']}  {r['Cuisines']}")
    return rows


def show_trip_options(flights_path, hotels_path, restaurants_path, requirements, nights=2, k=5):
    """Print the k cheapest complete plans (one hotel, one dinner, one flight per traveler) that satisfy every
    traveler's requirements: {name: {"latest_arrival": "HH:MM" or None, "max_total": int or None,
    "needs_pet_friendly": bool, "avoid": [cuisines]}}. Returns the options as dicts."""
    F, H, R = load_flights(flights_path), load_hotels(hotels_path), load_restaurants(restaurants_path)
    names = list(requirements)
    n = max(len(names), 1)
    pets = any(req.get("needs_pet_friendly") for req in requirements.values())
    avoid = {a.lower() for req in requirements.values() for a in (req.get("avoid") or [])}
    options = []
    for h in H:
        if h["MaxOccupancy"] < n or h["MinNights"] > nights or (pets and not _allows_pets(h)):
            continue
        share = h["PricePerNight"] * nights / n
        for r in R:
            if avoid & _cuisines(r):
                continue
            picks = {}
            for name in names:
                req = requirements[name]
                ok = [f for f in F if (not req.get("latest_arrival") or _mins(f["ArrTime"]) <= _mins(req["latest_arrival"]))
                      and (req.get("max_total") is None or f["Price"] + share + r["AvgCost"] <= req["max_total"])]
                if not ok:
                    break
                picks[name] = min(ok, key=lambda f: (f["Price"], f["ArrTime"], f["FlightNumber"]))
            else:
                totals = {nm: picks[nm]["Price"] + share + r["AvgCost"] for nm in names}
                options.append({"group_total": sum(totals.values()), "hotel": h, "dinner": r, "flights": picks,
                                "totals": totals})
    options.sort(key=lambda o: (o["group_total"], o["hotel"]["HotelId"], o["dinner"]["RestaurantId"]))
    print(f"{len(options)} valid option(s); the {min(k, len(options))} cheapest:")
    for i, o in enumerate(options[:k], 1):
        h, r = o["hotel"], o["dinner"]
        print(f"Option {i}: HOTEL {h['HotelId']} (${h['PricePerNight']}/night, {h['RoomType']}, rules: {h['HouseRules']}), "
              f"DINNER {r['RestaurantId']} (${r['AvgCost']}/person, {r['Cuisines']})")
        for nm in names:
            f = o["flights"][nm]
            print(f"    {nm}: flight {f['FlightNumber']} (${f['Price']}, arr {f['ArrTime']}), total ${o['totals'][nm]:.0f}")
        print(f"    group total ${o['group_total']:.0f}")
    return options[:k]


def check_trip(flights_path, hotels_path, restaurants_path, plan, requirements, nights=2):
    """plan: {"flights": {name: flight number}, "hotel": hotel id, "dinner": restaurant id}; requirements as in
    show_trip_options. Prints each check and returns True if all pass."""
    F = {f["FlightNumber"]: f for f in load_flights(flights_path)}
    H = {h["HotelId"]: h for h in load_hotels(hotels_path)}
    R = {r["RestaurantId"]: r for r in load_restaurants(restaurants_path)}
    names = list(requirements)
    n = max(len(names), 1)
    h, r = H.get(plan.get("hotel")), R.get(plan.get("dinner"))
    checks = [("hotel", f"hotel {plan.get('hotel')} exists", h is not None),
              ("dinner", f"restaurant {plan.get('dinner')} exists", r is not None)]
    if h is not None:
        checks += [("hotel", f"sleeps {h['MaxOccupancy']} >= {n}", h["MaxOccupancy"] >= n),
                   ("hotel", f"minimum stay {h['MinNights']} <= {nights} nights", h["MinNights"] <= nights)]
    for name in names:
        req, fn = requirements[name], (plan.get("flights") or {}).get(name)
        f = F.get(fn)
        checks.append((name, f"flight {fn} exists", f is not None))
        if f is not None and req.get("latest_arrival"):
            checks.append((name, f"arrival {f['ArrTime']} <= {req['latest_arrival']}",
                           _mins(f["ArrTime"]) <= _mins(req["latest_arrival"])))
        if f is not None and h is not None and r is not None and req.get("max_total") is not None:
            tot = f["Price"] + h["PricePerNight"] * nights / n + r["AvgCost"]
            checks.append((name, f"total ${tot:.0f} <= ${req['max_total']}", tot <= req["max_total"]))
        if req.get("needs_pet_friendly") and h is not None:
            checks.append((name, f"hotel allows pets (rules: {h['HouseRules']})", _allows_pets(h)))
        for c in req.get("avoid") or []:
            if r is not None:
                checks.append((name, f"dinner does not serve {c}", c.lower() not in _cuisines(r)))
    ok_all = True
    for who, label, ok in checks:
        print(f"  {who}: {label}: {'PASS' if ok else 'FAIL'}")
        ok_all &= ok
    print("ALL CHECKS PASS" if ok_all else "SOME CHECKS FAIL")
    return ok_all
