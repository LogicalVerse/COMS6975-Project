"""Frozen study configuration. Change values only before an experiment stage starts, and record why.

Every value here is a declared design decision (see the assumptions list in the README); experiment
manifests store a hash of this module's values so results can be traced to the configuration used.
"""
import hashlib
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path):
    # Minimal KEY=VALUE loader; existing environment variables win.
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")
DATA_DIR = Path(os.getenv("RECOVER_DATA_DIR", ROOT / "data"))
TP_DIR = DATA_DIR / "travelplanner"
TABLE_DIR = DATA_DIR / "flight_tables"
RUN_DIR = DATA_DIR / "runs"
LEDGER_PATH = DATA_DIR / "ledger.jsonl"
DB_URL = os.getenv("RECOVER_DB_URL", f"sqlite:///{DATA_DIR / 'recover.db'}")

# Worker / encoder / coordinator model. gpt-4o-mini passed our handoff and TravelPlanner checks and fits a $25 budget.
MODEL = os.getenv("METAAGENT_MODEL", "gpt-4o-mini")

# USD per 1M tokens (input, cached input, output). List prices as recalled when the study was set up;
# token counts in the ledger are exact, dollar figures are only as accurate as this table.
PRICES = {
    "gpt-4o-mini": (0.15, 0.075, 0.60),
    "gpt-4o": (2.50, 1.25, 10.00),
}

# Hard spending cap across all runs recorded in the ledger (USD). Calls are refused once it is reached.
BUDGET_CAP_USD = float(os.getenv("RECOVER_BUDGET_USD", "15"))

# Recovery study parameters (declared before the pilot).
ACTIONS = ("continue", "retrieve_validate", "revise_validate")
HORIZON_TRANSITIONS = 6        # H: FSM transitions allowed after the intervention
MAX_TURNS_PER_STATE = 4
LAMBDA = 0.25                  # weight of normalized recovery cost in J = 1 - U + lambda * C
OBSERVE_COST_FLOOR = 0.05      # acquisition cost of a zero-token label, as a fraction of the median replay cost
REPLICATES = 2                 # replicate 1 selects (e.g. the oracle action), replicate 2 is used for reporting
MIN_PILOT_SUCCESSES = 5        # fallback rule: below this, the primary outcome becomes constraint satisfaction

# Scenario generation.
SEED = 6975
N_TASKS_PER_SPLIT = int(os.getenv("RECOVER_TASKS_PER_SPLIT", "80"))
PAIR_MIX = {"deadline": 0.4, "budget": 0.4, "companion": 0.2}

# Learning / acquisition.
ENSEMBLE_SIZE = 10
TREE_MAX_DEPTH = 4
TREE_MIN_LEAF = 3
MEMORY_BUDGET = 4              # max predicates a compact controller may retain
ACQ_SEEDS = 5
ACQ_SEED_LABELS = 12
ACQ_EPSILON = 0.1
ACQ_CANDIDATES = 40            # candidates scored per decision-aware step
ACQ_HYPOTHETICALS = 3
BUDGET_FRACTIONS = (0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0)


def config_hash():
    values = {k: v for k, v in globals().items()
              if k.isupper() and isinstance(v, (int, float, str, tuple, dict))}
    blob = json.dumps({k: (list(v) if isinstance(v, tuple) else v) for k, v in values.items()},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]
