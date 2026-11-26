"""User-visible tools for general requests (pass 5): any combination of flight, hotel and dinner.

`components` lists what the travelers asked to book: any of "flight", "hotel", "dinner". A traveler's total is
the sum over the booked parts: their flight + their equal share of the hotel's cost for the stay + the dinner's
average cost per person. `check_booking` only checks the requirements the agent passes in, plus that nothing outside
`components` was booked; it never sees the hidden spec.
"""
from recover.tools.trip import _allows_pets, _cuisines, _mins, load_flights, load_hotels, load_restaurants
from recover.tools.trip import show_flights, show_hotels, show_restaurants  # noqa: F401  (single-table listers)

PARTS = ("flight", "hotel", "dinner")


SYNONYMS = {"flight": ("flight", "fly", "plane", "air"), "hotel": ("hotel", "stay", "accommodation", "lodging", "room", "place"),
            "dinner": ("dinner", "restaurant", "meal", "food")}


def _parts(components):
    """Booked parts from a list of names; common variants ("flights", "hotels", "restaurant") are accepted."""
    comps = [str(c).strip().lower() for c in ([components] if isinstance(components, str) else (components or []))]
    return [p for p in PARTS if any(w in c for c in comps for w in SYNONYMS[p])]


def show_options(components, flights_path, hotels_path, restaurants_path, requirements, nights=2, k=5):
    """Print the k cheapest complete bookings of exactly `components` that satisfy every traveler's requirements:
    {name: {"latest_arrival": "HH:MM" or None, "max_total": int or None, "needs_pet_friendly": bool,
    "avoid": [cuisines]}} (missing keys mean no requirement). Returns the options as dicts."""
    comps = _parts(components)
    names = list(requirements)
    n = max(len(names), 1)
    F = load_flights(flights_path) if "flight" in comps else []
    H = load_hotels(hotels_path) if "hotel" in comps else [None]
    R = load_restaurants(restaurants_path) if "dinner" in comps else [None]
    pets = any((requirements[x] or {}).get("needs_pet_friendly") for x in names)
    avoid = {a.lower() for x in names for a in ((requirements[x] or {}).get("avoid") or [])}
    options = []
    for h in H:
        if h is not None and (h["MaxOccupancy"] < n or h["MinNights"] > nights or (pets and not _allows_pets(h))):
            continue
        share = h["PricePerNight"] * nights / n if h is not None else 0
        for r in R:
            if r is not None and avoid & _cuisines(r):
                continue
            base = share + (r["AvgCost"] if r is not None else 0)
            picks, totals = {}, {}
            for name in names:
                req = requirements[name] or {}
                if "flight" in comps:
                    ok = [f for f in F if (not req.get("latest_arrival") or _mins(f["ArrTime"]) <= _mins(req["latest_arrival"]))
                          and (req.get("max_total") is None or f["Price"] + base <= req["max_total"])]
                    if not ok:
                        break
                    picks[name] = min(ok, key=lambda f: (f["Price"], f["ArrTime"], f["FlightNumber"]))
                    totals[name] = picks[name]["Price"] + base
                else:
                    if req.get("max_total") is not None and base > req["max_total"]:
                        break
                    totals[name] = base
            else:
                options.append({"group_total": sum(totals.values()), "hotel": h, "dinner": r, "flights": picks, "totals": totals})
    options.sort(key=lambda o: (o["group_total"], (o["hotel"] or {}).get("HotelId", ""), (o["dinner"] or {}).get("RestaurantId", "")))
    print(f"Booking {', '.join(comps) or 'nothing'}: {len(options)} valid option(s); the {min(k, len(options))} cheapest:")
    for i, o in enumerate(options[:k], 1):
        parts = []
        if o["hotel"] is not None:
            h = o["hotel"]
            parts.append(f"HOTEL {h['HotelId']} (${h['PricePerNight']}/night, {h['RoomType']}, rules: {h['HouseRules']})")
        if o["dinner"] is not None:
            r = o["dinner"]
            parts.append(f"DINNER {r['RestaurantId']} (${r['AvgCost']}/person, {r['Cuisines']})")
        print(f"Option {i}: " + ("; ".join(parts) or "flights only"))
        for nm in names:
            f = o["flights"].get(nm)
            fl = f"flight {f['FlightNumber']} (${f['Price']}, arr {f['ArrTime']}), " if f else ""
            print(f"    {nm}: {fl}total ${o['totals'][nm]:.0f}")
    return options[:k]


def check_booking(components, flights_path, hotels_path, restaurants_path, plan, requirements, nights=2):
    """plan: {"flights": {name: flight number} or {}, "hotel": hotel id or None, "dinner": restaurant id or None}.
    Checks that every part in `components` is booked and meets the requirements, and that nothing else is booked.
    Prints each check and returns True if all pass."""
    comps = _parts(components)
    plan = plan or {}
    names = list(requirements)
    n = max(len(names), 1)
    # A table that is not needed may be passed as None (e.g. no hotel path for a flight + dinner request).
    F = {f["FlightNumber"]: f for f in load_flights(flights_path)} if flights_path else {}
    H = {h["HotelId"]: h for h in load_hotels(hotels_path)} if hotels_path else {}
    R = {r["RestaurantId"]: r for r in load_restaurants(restaurants_path)} if restaurants_path else {}
    flights = {k: v for k, v in (plan.get("flights") or {}).items() if v}
    h, r = H.get(plan.get("hotel") or ""), R.get(plan.get("dinner") or "")
    checks = []
    if "flight" not in comps:
        checks.append(("scope", "no flights booked (not requested)", not flights))
    if "hotel" not in comps:
        checks.append(("scope", "no hotel booked (not requested)", not plan.get("hotel")))
    if "dinner" not in comps:
        checks.append(("scope", "no dinner booked (not requested)", not plan.get("dinner")))
    if "hotel" in comps:
        checks.append(("hotel", f"hotel {plan.get('hotel')} exists", h is not None))
        if h is not None:
            checks += [("hotel", f"sleeps {h['MaxOccupancy']} >= {n}", h["MaxOccupancy"] >= n),
                       ("hotel", f"minimum stay {h['MinNights']} <= {nights} nights", h["MinNights"] <= nights)]
    if "dinner" in comps:
        checks.append(("dinner", f"restaurant {plan.get('dinner')} exists", r is not None))
    for name in names:
        req = requirements[name] or {}
        f = F.get(flights.get(name, ""))
        if "flight" in comps:
            checks.append((name, f"flight {flights.get(name)} exists", f is not None))
            if f is not None and req.get("latest_arrival"):
                checks.append((name, f"arrival {f['ArrTime']} <= {req['latest_arrival']}",
                               _mins(f["ArrTime"]) <= _mins(req["latest_arrival"])))
        ready = ("flight" not in comps or f is not None) and ("hotel" not in comps or h is not None) \
            and ("dinner" not in comps or r is not None)
        if ready and req.get("max_total") is not None:
            tot = (f["Price"] if "flight" in comps else 0) + (h["PricePerNight"] * nights / n if "hotel" in comps else 0) \
                + (r["AvgCost"] if "dinner" in comps else 0)
            checks.append((name, f"total ${tot:.0f} <= ${req['max_total']}", tot <= req["max_total"]))
        if req.get("needs_pet_friendly") and "hotel" in comps and h is not None:
            checks.append((name, f"hotel allows pets (rules: {h['HouseRules']})", _allows_pets(h)))
        for c in req.get("avoid") or []:
            if "dinner" in comps and r is not None:
                checks.append((name, f"dinner does not serve {c}", c.lower() not in _cuisines(r)))
    ok_all = True
    for who, label, ok in checks:
        print(f"  {who}: {label}: {'PASS' if ok else 'FAIL'}")
        ok_all &= ok
    print("ALL CHECKS PASS" if ok_all else "SOME CHECKS FAIL")
    return ok_all
