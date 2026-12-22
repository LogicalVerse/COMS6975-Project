"""Per-request tables for pass 6: rows cut from the raw TravelPlanner CSVs, with RAW column names plus an `id` column.

Routes come from the trip-task pool of passes 4-5 (recover.multi.data, "trip"):
  final  the 84 held-out routes that passes 4 and 5 never consumed. Pass 4 used shuffled positions 0-99 and pass 5
         used 100-309 (checked on 2026-12-22 by replaying pass 5's deterministic build: 210 scenarios from the first
         210 candidates). Positions 310-393 are unused.
  dev    train-side routes after pass 4's first 100.
Per route: that day's flights on the route (raw rows, joined by flight number), up to 10 usable listings in the
destination (fit two guests, allow a NIGHTS-night stay, at most $1,000 a night: the same filter as passes 4-5), 12 rated
restaurants, up to 12 attractions, and the origin -> destination row of the distance matrix. Samples are
deterministic per route. The saved DataFrame index column is dropped (it is not data).
"""
import csv
import json

from recover import config
from recover.multi import data
from recover.multi.common import put_csv, rng_for

DB = config.TP_DB_DIR / "raw" / "database"
CACHE = config.DATA_DIR / "pass6"
NIGHTS = 2
HOTELS, RESTAURANTS, ATTRACTIONS = 10, 12, 12
PASS4_FINAL, PASS5_CONSUMED, PASS4_TRAIN = 100, 210, 100
PREFIX = {"flights": "F", "accommodations": "H", "restaurants": "R", "attractions": "A", "googleDistanceMatrix": "D"}
FILES = {"flights": "flights/clean_Flights_2022.csv", "accommodations": "accommodations/clean_accommodations_2022.csv",
         "restaurants": "restaurants/clean_restaurant_2022.csv", "attractions": "attractions/attractions.csv",
         "googleDistanceMatrix": "googleDistanceMatrix/distance.csv"}
_RAW = {}


def routes(side):
    """Trip tasks for pass 6: 'final' (the 84 unused held-out routes) or 'dev' (train side after pass 4's 100)."""
    if side == "final":
        pool = data.splits("trip", 0, 10_000)["final"]
        return pool[PASS4_FINAL + PASS5_CONSUMED:]
    pool = data.splits("trip", 10_000, 0)["train"]
    return pool[PASS4_TRAIN:]


def _read(table):
    with open(DB / FILES[table], newline="") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        for k in [k for k in r if k == "" or k.lower().startswith("unnamed")]:
            del r[k]
    return rows


def _num(x, default=None):
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return default


def raw():
    """Raw rows grouped for lookup (loaded once per process): listings / restaurants / attractions by city, and the
    distance matrix by (origin, destination). Flights are fetched by number (flight_rows), not loaded whole."""
    if not _RAW:
        hotels, rest, attr, dist = {}, {}, {}, {}
        for r in _read("accommodations"):
            if _num(r["minimum nights"], 99) <= NIGHTS and _num(r["maximum occupancy"], 0) >= 2 and \
                    _num(r["price"], 1e9) <= 1000:
                hotels.setdefault(r["city"], []).append(r)
        for r in _read("restaurants"):
            if _num(r["Aggregate Rating"], 0) > 0 and r["Cuisines"].strip():
                rest.setdefault(r["City"], []).append(r)
        for r in _read("attractions"):
            attr.setdefault(r["City"], []).append(r)
        for r in _read("googleDistanceMatrix"):
            dist[(r["origin"], r["destination"])] = r
        _RAW.update(accommodations=hotels, restaurants=rest, attractions=attr, googleDistanceMatrix=dist)
    return _RAW


def flight_rows(numbers):
    """Raw flight rows for these flight numbers, from a cache under data/pass6/ (one pass over the 3.8M-row file)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / "flight_rows.json"
    have = json.loads(path.read_text()) if path.exists() else {}
    need = set(numbers) - set(have)
    if need:
        with open(DB / FILES["flights"], newline="") as f:
            for r in csv.DictReader(f):
                if r["Flight Number"] in need:
                    have[r["Flight Number"]] = r
        path.write_text(json.dumps(have))
    return [have[n] for n in numbers if n in have]


def _sample(rows, k, *seed):
    rows = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    rng_for(*seed).shuffle(rows)
    return rows[:k]


def _with_ids(table, rows, key):
    rows = sorted(rows, key=key)
    return [{"id": f"{PREFIX[table]}{i + 1:02d}", **r} for i, r in enumerate(rows)]


def route_rows(task):
    """{table: rows with ids} for one route (deterministic)."""
    R = raw()
    dest, origin, route = task["dest"], task["origin"], task["route"]
    flights = flight_rows([f["FlightNumber"] for f in task["flights"]])
    out = {"flights": _with_ids("flights", flights, lambda r: (r["DepTime"], r["Flight Number"])),
           "accommodations": _with_ids("accommodations", _sample(R["accommodations"].get(dest, []), HOTELS, "p6-h", route),
                                       lambda r: (_num(r["price"], 0), r["NAME"])),
           "restaurants": _with_ids("restaurants", _sample(R["restaurants"].get(dest, []), RESTAURANTS, "p6-r", route),
                                    lambda r: (_num(r["Average Cost"], 0), r["Name"])),
           "attractions": _with_ids("attractions", _sample(R["attractions"].get(dest, []), ATTRACTIONS, "p6-a", route),
                                    lambda r: r["Name"]),
           "googleDistanceMatrix": _with_ids("googleDistanceMatrix",
                                             [R["googleDistanceMatrix"][(origin, dest)]]
                                             if (origin, dest) in R["googleDistanceMatrix"] else [], lambda r: r["origin"])}
    return out


def write_tables(rows_by_table, owner):
    """Immutable CSVs at opaque content-addressed paths: {table: path}."""
    out = {}
    for table, rows in rows_by_table.items():
        cols = ["id"] + [c for c in (rows[0] if rows else {}) if c != "id"]
        out[table] = put_csv(rows, cols, f"pass6:{owner}:{table}") if rows else None
    return out
