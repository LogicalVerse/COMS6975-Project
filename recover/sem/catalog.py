"""Public tool catalog and per-route tables for the open-requirement travel domain.

The catalog is what a program generator may read: table names, columns, types and short descriptions. It never
contains the hidden spec. One attribute (hotel rating) is withheld from the train-side catalog and appears only in the
final-side catalog, to test requirements over catalog attributes the generator never saw.

Tables come from the TravelPlanner sandbox database (download with travelplanner.download_database()). A task is a
flight route on one day plus hotels and restaurants in the destination city, normalized to:
  flights      {id, price, dep, arr}                     times in minutes after midnight
  hotels       {id, name, price, room_type, rules, min_nights, max_occ, rating}   rules = forbidden activities
  restaurants  {id, name, cuisines, cost, rating}
"""
import json
import re

from recover import config
from recover.data import travelplanner as tp
from recover.multi.common import rng_for
from recover.tasks.spec import to_min

DB = config.TP_DB_DIR / "raw" / "database"
CACHE = config.DATA_DIR / "sem"
HOTELS, RESTAURANTS = 10, 12
NIGHTS = (1, 2, 3)
RULE_WORDS = ("pets", "smoking", "parties", "children", "visitors")      # "No children under 10" -> "children"
ROOM_TYPES = ("Entire home/apt", "Private room", "Shared room")
NEW_ATTRIBUTES = {("hotels", "rating")}                                  # final-side catalog only

CATALOG = {
    "flights": {"price": ("num", "ticket price in USD for one traveler"),
                "dep": ("time", "departure time"),
                "arr": ("time", "arrival time")},
    "hotels": {"price": ("num", "price per night in USD for the whole listing (split equally between travelers)"),
               "room_type": ("str", "one of: " + ", ".join(ROOM_TYPES)),
               "rules": ("list", "activities the listing forbids: subset of " + ", ".join(RULE_WORDS)),
               "min_nights": ("num", "minimum number of nights"),
               "max_occ": ("num", "maximum number of guests"),
               "rating": ("num", "guest review score, 1 to 5")},
    "restaurants": {"cuisines": ("list", "cuisines served"),
                    "cost": ("num", "average cost per person in USD"),
                    "rating": ("num", "aggregate rating, 0 to 5")},
}
PART_TABLE = {"flight": "flights", "hotel": "hotels", "dinner": "restaurants", "meeting": "meetings"}
CALENDAR_CATALOG = {   # second domain (recover/sem/calendar.py); kept apart so travel prompts are unchanged
    "meetings": {"day": ("str", "weekday of the meeting slot"), "start": ("time", "slot start"),
                 "end": ("time", "slot end")},
    "busy": {"person": ("str", "participant"), "day": ("str", "weekday"), "start": ("time", "block start"),
             "end": ("time", "block end")},
}


def catalog(side):
    """Public catalog for 'train' or 'final' (the final side adds NEW_ATTRIBUTES)."""
    out = {}
    for table, cols in CATALOG.items():
        out[table] = {c: {"type": t, "description": d} for c, (t, d) in cols.items()
                      if side == "final" or (table, c) not in NEW_ATTRIBUTES}
    return out


def _rules(text):
    text = text if isinstance(text, str) else ""
    return sorted(w for w in RULE_WORDS if re.search(rf"\bno {w}", text, re.IGNORECASE))


def _clean(name, limit=38):
    return re.sub(r"[^A-Za-z0-9 &'\-.]", "", str(name)).strip()[:limit] or "Unnamed"


def _city_tables():
    import pandas as pd
    h = pd.read_csv(DB / "accommodations" / "clean_accommodations_2022.csv")
    h = h[(h["minimum nights"] <= 3) & (h["maximum occupancy"] >= 2) & (h["price"] <= 1000)]
    hotels = {}
    for city, g in h.groupby("city"):
        hotels[city] = [{"name": _clean(r["NAME"]), "price": int(r["price"]), "room_type": r["room type"],
                         "rules": _rules(r["house_rules"]), "min_nights": int(r["minimum nights"]),
                         "max_occ": int(r["maximum occupancy"]), "rating": float(r["review rate number"])}
                        for r in g.to_dict("records")]
    r = pd.read_csv(DB / "restaurants" / "clean_restaurant_2022.csv")
    r = r[(r["Aggregate Rating"] > 0) & r["Cuisines"].notna()]
    rest = {}
    for city, g in r.groupby("City"):
        rest[city] = [{"name": _clean(x["Name"]), "cuisines": sorted({c.strip() for c in x["Cuisines"].split(",")}),
                       "cost": int(x["Average Cost"]), "rating": round(float(x["Aggregate Rating"]), 1)}
                      for x in g.to_dict("records")]
    return hotels, rest


def _sample(rows, k, *seed):
    rows = sorted(rows, key=lambda x: json.dumps(x, sort_keys=True))
    rng_for(*seed).shuffle(rows)
    return rows[:k]


def build_tasks():
    """One task per database route whose destination has enough hotels and restaurants. Deterministic."""
    hotels, rest = _city_tables()
    out = []
    for t in tp.load_database_tasks():
        hs, rs = hotels.get(t.dest, []), rest.get(t.dest, [])
        if len(hs) < 6 or len(rs) < 12:
            continue
        hs = _sample(hs, HOTELS, "sem-h", t.route)
        rs = _sample(rs, RESTAURANTS, "sem-r", t.route)
        out.append({"task_id": "sem-" + t.task_id[3:], "route": t.route, "origin": t.origin, "dest": t.dest,
                    "date": t.date, "side": "final" if tp.split_of(t.route) == "heldout" else "train",
                    "flights": [{"id": f["FlightNumber"], "price": f["Price"], "dep": to_min(f["DepTime"]),
                                 "arr": to_min(f["ArrTime"])} for f in t.flights],
                    "hotels": [{"id": f"H{i + 1:02d}", **h} for i, h in enumerate(hs)],
                    "restaurants": [{"id": f"R{i + 1:02d}", **r} for i, r in enumerate(rs)]})
    return out


def load_tasks():
    """All tasks, cached under data/sem/ (deterministic; safe to delete)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / "tasks.json"
    if not path.exists():
        path.write_text(json.dumps({"tasks": build_tasks(), "manifest": tp.dataset_manifest()}))
    return json.loads(path.read_text())["tasks"]


def tables_of(task):
    """Mutable copy of a task's tables keyed by row id."""
    return {name: {row["id"]: dict(row, rules=list(row.get("rules", [])), cuisines=list(row.get("cuisines", [])))
                   if name != "flights" else dict(row) for row in task[name]}
            for name in ("flights", "hotels", "restaurants")}
