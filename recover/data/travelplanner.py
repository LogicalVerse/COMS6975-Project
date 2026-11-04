"""TravelPlanner (Xie et al., ICML 2024) -> per-task outbound flight tables.

We use only the public queries' reference information (the flight options shipped with each task), never the
official annotated plans or test scoring. Splits are our own, grouped by route, so no route appears in both.
"""
import ast
import csv
import hashlib
import random
import re

import requests
from dataclasses import dataclass, field

from recover import config

HF_BASE = "https://huggingface.co/datasets/osunlp/TravelPlanner/resolve/main"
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


def is_dev(route):
    """Train routes reserved for hyperparameter selection."""
    return int(hashlib.sha256(f"dev:{route}".encode()).hexdigest(), 16) % 100 < config.DEV_FRACTION * 100
