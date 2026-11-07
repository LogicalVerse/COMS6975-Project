"""TravelPlanner (Xie et al., ICML 2024) -> per-task outbound flight tables.

We use only the public queries' reference information (the flight options shipped with each task), never the
official annotated plans or test scoring. Splits are our own, grouped by route, so no route appears in both.
"""
import ast
import csv
import hashlib
import random
import re
import zipfile
from dataclasses import dataclass, field

import requests

from recover import config

HF_REVISION = "8736504ecfc31b7f8b7e40122873c337e83fff7c"   # pinned dataset commit (last modified 2024-07-14)
HF_BASE = f"https://huggingface.co/datasets/osunlp/TravelPlanner/resolve/{HF_REVISION}"
SPLITS = ("train", "validation", "test")
LEG_RE = re.compile(r"Flight from (.+?) to (.+?) on (\d{4}-\d{2}-\d{2})")
ROW_RE = re.compile(r"^\s*(F\d+)\s+(\d+)\s+(\d{2}:\d{2})\s+(\d{2}:\d{2})\s+.*?(\d{4}-\d{2}-\d{2})")
MIN_OPTIONS = 4


@dataclass
class Task:
    task_id: str
    origin: str
    dest: str
    date: str
    flights: list = field(default_factory=list)   # dicts: FlightNumber, Price, DepTime, ArrTime

    @property
    def route(self):
        return f"{self.origin}->{self.dest}"


def download(splits=SPLITS):
    config.TP_DIR.mkdir(parents=True, exist_ok=True)
    for split in splits:
        path = config.TP_DIR / f"{split}.csv"
        if not path.exists():
            resp = requests.get(f"{HF_BASE}/{split}.csv", timeout=300)
            resp.raise_for_status()
            path.write_bytes(resp.content)
    return config.TP_DIR


def parse_leg(content):
    rows = []
    for line in content.strip().splitlines()[1:]:
        m = ROW_RE.match(line)
        if not m:
            continue
        number, price, dep, arr, _ = m.groups()
        if arr <= dep:   # overnight arrival: the clock time alone cannot be compared with a same-day deadline
            continue
        rows.append({"FlightNumber": number, "Price": int(price), "DepTime": dep, "ArrTime": arr})
    return rows


def load_tasks(splits=SPLITS):
    """All tasks whose first outbound leg has at least MIN_OPTIONS same-day flights."""
    csv.field_size_limit(10 ** 9)
    tasks = []
    for split in splits:
        with open(config.TP_DIR / f"{split}.csv") as f:
            for idx, row in enumerate(csv.DictReader(f)):
                for item in ast.literal_eval(row["reference_information"]):
                    m = LEG_RE.match(item["Description"])
                    if not m or m.group(1) != row["org"]:
                        continue
                    flights = parse_leg(item["Content"])
                    if len(flights) >= MIN_OPTIONS:
                        tasks.append(Task(f"{split}-{idx}", m.group(1), m.group(2), m.group(3), flights))
                    break
    return tasks


def split_of(route):
    # Deterministic route-grouped assignment: half of routes train, half held-out.
    return "train" if int(hashlib.sha256(route.encode()).hexdigest(), 16) % 2 == 0 else "heldout"


def make_splits(tasks, n_per_split=config.N_TASKS_PER_SPLIT, seed=config.SEED, n_final=0):
    """At most one task per route per split, so tasks within a split are not paraphrases of each other.

    The route order does not depend on the requested sizes, so the first n_per_split held-out tasks are the
    (burned) first-pass held-out set, and `final` holds the n_final held-out routes after them."""
    rng = random.Random(seed)
    by_split = {"train": {}, "heldout": {}}
    shuffled = tasks[:]
    rng.shuffle(shuffled)
    for task in shuffled:
        by_split[split_of(task.route)].setdefault(task.route, task)
    out = {}
    for split, routes in by_split.items():
        chosen = list(routes.values())
        rng.shuffle(chosen)
        out[split] = chosen[:n_per_split]
        if split == "heldout" and n_final:
            out["final"] = chosen[n_per_split:n_per_split + n_final]
    return out


DB_FID = "1pF1Sw6pBmq2sFkJvm-LzJOqrmfWoQgxE"     # the authors' full sandbox database (README, step 2)
DB_FLIGHTS = config.TP_DB_DIR / "raw" / "database" / "flights" / "clean_Flights_2022.csv"
MAX_DB_OPTIONS = 40    # keeps agent prompts a similar size to the query-based tasks


def download_database():
    """Fetch and unpack the sandbox database (59 MB zip, 3.8M flight rows). Skipped if already present."""
    if DB_FLIGHTS.exists():
        return DB_FLIGHTS
    root = DB_FLIGHTS.parents[3]
    root.mkdir(parents=True, exist_ok=True)
    resp = requests.get(f"https://drive.usercontent.google.com/download?id={DB_FID}&export=download&confirm=t", timeout=600)
    resp.raise_for_status()
    archive = root / "database.zip"
    archive.write_bytes(resp.content)
    with zipfile.ZipFile(archive) as z:
        z.extractall(root / "raw", [n for n in z.namelist() if n.endswith(".csv") and "__MACOSX" not in n])
    return DB_FLIGHTS


def load_database_tasks(path=DB_FLIGHTS, exclude_routes=()):
    """One task per route from the sandbox database: routes not in `exclude_routes`, on one deterministically chosen day
    with MIN_OPTIONS to MAX_DB_OPTIONS same-day flights. A row is not a training example; tasks are."""
    import pandas as pd
    df = pd.read_csv(path, usecols=["Flight Number", "Price", "DepTime", "ArrTime", "FlightDate", "OriginCityName", "DestCityName"])
    df = df[df["ArrTime"] > df["DepTime"]]     # same rule as parse_leg: overnight clock times cannot be compared
    tasks = []
    excluded = set(exclude_routes)
    for (origin, dest), group in df.groupby(["OriginCityName", "DestCityName"]):
        route = f"{origin}->{dest}"
        if route in excluded:
            continue
        counts = group["FlightDate"].value_counts()
        days = sorted(counts[(counts >= MIN_OPTIONS) & (counts <= MAX_DB_OPTIONS)].index)
        if not days:
            continue
        digest = hashlib.sha256(route.encode()).hexdigest()
        day = days[int(digest, 16) % len(days)]
        rows = group[group["FlightDate"] == day]
        flights = [{"FlightNumber": r["Flight Number"], "Price": int(r["Price"]), "DepTime": r["DepTime"], "ArrTime": r["ArrTime"]}
                   for r in rows.to_dict("records")]
        tasks.append(Task(f"db-{digest[:10]}", origin, dest, day, flights))
    return tasks


def make_database_splits(tasks, n_train, n_final, seed=config.SEED):
    """Route-grouped train and final splits from database tasks (each task is already a distinct route)."""
    rng = random.Random(seed + 3)
    shuffled = sorted(tasks, key=lambda t: t.task_id)
    rng.shuffle(shuffled)
    train = [t for t in shuffled if split_of(t.route) == "train"]
    final = [t for t in shuffled if split_of(t.route) == "heldout"]
    return {"train": train[:n_train], "final": final[:n_final]}


def dataset_manifest():
    """SHA-256 of every data file the study reads, so a frozen protocol can prove which version it used."""
    def sha(path):
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        return h.hexdigest()
    out = {"hf_dataset": "osunlp/TravelPlanner", "hf_revision": HF_REVISION, "database_drive_id": DB_FID,
           "queries": {s: sha(config.TP_DIR / f"{s}.csv") for s in SPLITS if (config.TP_DIR / f"{s}.csv").exists()}}
    if DB_FLIGHTS.exists():
        out["database_flights_csv"] = sha(DB_FLIGHTS)
    zip_path = DB_FLIGHTS.parents[3] / "database.zip"
    if zip_path.exists():
        out["database_zip"] = sha(zip_path)
    return out


def is_dev(route):
    """Train routes reserved for hyperparameter selection."""
    return int(hashlib.sha256(f"dev:{route}".encode()).hexdigest(), 16) % 100 < config.DEV_FRACTION * 100
