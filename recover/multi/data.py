"""Tasks for the multi-component domains from the TravelPlanner sandbox database.

dinner  one task per city: up to DINNER_OPTIONS rated restaurants (deterministic sample), split by city hash
trip    one task per flight route that no earlier pass used (TravelPlanner query routes and the pass-3 train/final
        routes are excluded): the route's flights on one day, plus up to HOTEL_OPTIONS usable hotels and
        TRIP_RESTAURANTS rated restaurants in the destination city; split by route hash (as in pass 3)

A task is a source of one firm/flexible history pair; rows are never training examples by themselves.
"""
import json
import re

from recover import config
from recover.data import travelplanner as tp
from recover.multi.common import rng_for, sha_text

DB = config.TP_DB_DIR / "raw" / "database"
CACHE = config.DATA_DIR / "pass4"
NIGHTS = 2
DINNER_OPTIONS = 20
HOTEL_OPTIONS = 10
TRIP_RESTAURANTS = 12
MIN_HOTELS, MIN_RESTAURANTS = 4, 15


def _clean_name(name, limit=38):
    name = re.sub(r"[^A-Za-z0-9 &'\-.]", "", str(name)).strip()
    return (name[:limit].rstrip() or "Unnamed")


def restaurants_by_city():
    import pandas as pd
    df = pd.read_csv(DB / "restaurants" / "clean_restaurant_2022.csv")
    df = df[(df["Aggregate Rating"] > 0) & df["Cuisines"].notna()]
    out = {}
    for city, g in df.groupby("City"):
        out[city] = [{"Name": _clean_name(r["Name"]), "Cuisines": ", ".join(c.strip() for c in r["Cuisines"].split(",")),
                      "AvgCost": int(r["Average Cost"]), "Rating": round(float(r["Aggregate Rating"]), 1)}
                     for r in g.to_dict("records")]
    return out


def hotels_by_city():
    """Usable listings: fit two guests, allow a NIGHTS-night stay, and a nightly price within $1,000."""
    import pandas as pd
    df = pd.read_csv(DB / "accommodations" / "clean_accommodations_2022.csv")
    df = df[(df["minimum nights"] <= NIGHTS) & (df["maximum occupancy"] >= 2) & (df["price"] <= 1000)]
    out = {}
    for city, g in df.groupby("city"):
        out[city] = [{"Name": _clean_name(r["NAME"]), "RoomType": r["room type"], "PricePerNight": int(r["price"]),
                      "MinNights": int(r["minimum nights"]), "MaxOccupancy": int(r["maximum occupancy"]),
                      "HouseRules": (r["house_rules"] if isinstance(r["house_rules"], str) else "None")}
                     for r in g.to_dict("records")]
    return out


def _sample(rows, k, *seed):
    rows = sorted(rows, key=lambda r: json.dumps(r, sort_keys=True))
    rng_for(*seed).shuffle(rows)
    return rows[:k]


def _ids(rows, prefix):
    return [{f"{'Restaurant' if prefix == 'R' else 'Hotel'}Id": f"{prefix}{i + 1:02d}", **r} for i, r in enumerate(rows)]


def dinner_tasks():
    out = []
    for city, rows in sorted(restaurants_by_city().items()):
        if len(rows) < 25:
            continue
        digest = sha_text(f"dinner:{city}")
        rest = sorted(_sample(rows, DINNER_OPTIONS, "dinner", city), key=lambda r: (r["AvgCost"], r["Name"]))
        out.append({"task_id": f"dn-{digest[:10]}", "domain": "dinner", "city": city,
                    "split": tp.split_of(f"dinner:{city}"), "restaurants": _ids(rest, "R")})
    return out


def _used_routes():
    """Routes used by passes 1-3: every TravelPlanner query route, plus the pass-3 database train and final routes."""
    from recover.heldout import database_splits
    routes = {t.route for t in tp.load_tasks()}
    pass3 = database_splits(150, 150)
    return routes | {t.route for split in pass3.values() for t in split}


def trip_tasks():
    rest, hotels = restaurants_by_city(), hotels_by_city()
    used = _used_routes()
    out = []
    for t in tp.load_database_tasks(exclude_routes=used):
        h, r = hotels.get(t.dest, []), rest.get(t.dest, [])
        if len(h) < MIN_HOTELS or len(r) < MIN_RESTAURANTS:
            continue
        hs = sorted(_sample(h, HOTEL_OPTIONS, "trip-h", t.route), key=lambda x: (x["PricePerNight"], x["Name"]))
        rs = sorted(_sample(r, TRIP_RESTAURANTS, "trip-r", t.route), key=lambda x: (x["AvgCost"], x["Name"]))
        out.append({"task_id": "tr-" + t.task_id[3:], "domain": "trip", "route": t.route, "origin": t.origin,
                    "dest": t.dest, "date": t.date, "split": tp.split_of(t.route), "flights": t.flights,
                    "hotels": _ids(hs, "H"), "restaurants": _ids(rs, "R")})
    return out, sorted(used)


def load_tasks(domain):
    """All candidate tasks for a domain, cached under data/pass4/ (deterministic; safe to delete)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / f"{domain}_tasks.json"
    if path.exists():
        return json.loads(path.read_text())
    if domain == "dinner":
        tasks, meta = dinner_tasks(), {}
    else:
        tasks, used = trip_tasks()
        meta = {"excluded_routes": len(used), "excluded_routes_sha": sha_text("\n".join(used))[:16]}
    data = {"domain": domain, "tasks": tasks, **meta, "manifest": tp.dataset_manifest()}
    path.write_text(json.dumps(data))
    return data


def splits(domain, n_train, n_final, seed=config.SEED + 400):
    """Deterministic train/final task lists: each split shuffled with a fixed seed, then truncated."""
    tasks = load_tasks(domain)["tasks"]
    rng = rng_for("splits", domain, seed)
    out = {}
    for split, n in (("train", n_train), ("final", n_final)):
        side = "train" if split == "train" else "heldout"
        pool = sorted((t for t in tasks if t["split"] == side), key=lambda t: t["task_id"])
        rng.shuffle(pool)
        out[split] = pool[:n]
    return out
