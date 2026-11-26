"""Shared records and helpers for the multi-component domains (harness-only: never visible to agents)."""
import csv
import hashlib
import io
import os
import random
from dataclasses import asdict, dataclass, field

from recover import config
from recover.tasks.generator import NAMES  # noqa: F401  (re-exported for the domains)
from recover.tasks.spec import to_hhmm, to_min  # noqa: F401

TABLE_ROOT = config.TABLE_DIR / "multi"


@dataclass
class Scenario:
    scenario_id: str
    task_id: str
    split: str
    domain: str
    pair_id: str
    pair_type: str               # which requirement the two variants disagree on
    variant: str                 # "firm" | "flexible"
    travelers: list              # hidden spec: one dict per traveler; travelers[0] is "A"
    events: list                 # event_id, session, speaker, text, about
    tables: dict                 # kind -> agent-visible CSV path (before any change)
    info: dict = field(default_factory=dict)   # route/city/date and pair-level probe parameters (harness-only)

    def traveler(self, name):
        return next(t for t in self.travelers if t["name"].lower() == name.lower())

    @property
    def names(self):
        return [t["name"] for t in self.travelers]

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


@dataclass
class Change:
    change_id: str
    scenario_id: str
    kind: str                    # e.g. flight_delay, hotel_rule, dinner_closed, price, rating
    target: str                  # id of the item the change is about (flight number, H.., R..)
    probe: bool                  # designed to separate the pair's firm and flexible variants
    text: str                    # what the team and the coordinators observe
    tables: dict                 # kind -> CSV path after the change (every kind, changed or not)
    values: dict = field(default_factory=dict)    # observable numbers: new arrival/price/rating, cuisine, rules
    plan_valid_after: bool = None                  # hidden label: does the pre-change plan still hold
    feasible_after: bool = None                    # hidden label: does any valid plan exist after the change

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)


def rng_for(*parts):
    return random.Random(int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest(), 16) % (2 ** 32))


def sha_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def round_to(x, step):
    return int(round(x / step) * step)


def put_csv(rows, columns, owner):
    """Write an immutable, read-only CSV whose name is a hash of (owner, content): agents learn nothing from the
    path, and every version of a table gets its own file."""
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=columns)
    w.writeheader()
    for r in rows:
        w.writerow({k: r[k] for k in columns})
    text = buf.getvalue()
    path = TABLE_ROOT / f"{sha_text(owner + chr(10) + text)[:16]}.csv"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        tmp.write_text(text, newline="")
        os.chmod(tmp, 0o444)
        os.replace(tmp, path)
    return str(path)


def read_csv(path):
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def sha_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def cuisines_of(text):
    return [c.strip() for c in (text or "").split(",") if c.strip()]


def has_cuisine(text, cuisine):
    return bool(cuisine) and cuisine.lower() in {c.lower() for c in cuisines_of(text)}
