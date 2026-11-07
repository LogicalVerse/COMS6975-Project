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
TP_DIR = Path(os.getenv("RECOVER_TP_DIR", ROOT / "data" / "travelplanner"))
# Agent-visible flight tables. Held-out runs put them in their own tree, apart from the store and ledger (which hold
# hidden specs and costs), so a table path never leads an agent's code to evaluator data.
TABLE_DIR = Path(os.getenv("RECOVER_TABLE_DIR", DATA_DIR / "flight_tables"))
TP_DB_DIR = Path(os.getenv("RECOVER_TP_DB_DIR", ROOT / "data" / "tp_database"))
RUN_DIR = DATA_DIR / "runs"
LEDGER_PATH = Path(os.getenv("RECOVER_LEDGER_PATH", DATA_DIR / "ledger.jsonl"))   # shared across passes
TUNED_PATH = Path(os.getenv("RECOVER_TUNED_PATH", DATA_DIR / "tuned.json"))
FREEZE_PATH = Path(os.getenv("RECOVER_FREEZE_PATH", ROOT / "experiments" / "manifest_freeze2.json"))
SEAL_PATH = Path(os.getenv("RECOVER_SEAL_PATH", ROOT / "experiments" / "final_seal.json"))
DB_URL = os.getenv("RECOVER_DB_URL", f"sqlite:///{DATA_DIR / 'recover.db'}")

# Worker / encoder / coordinator model. gpt-4o-mini passed our handoff and TravelPlanner checks and fits a $25 budget.
MODEL = os.getenv("METAAGENT_MODEL", "gpt-4o-mini")

# Model for the LLM coordinator baselines (full history, living spec); defaults to the workers' model.
COORDINATOR_MODEL = os.getenv("RECOVER_COORDINATOR_MODEL", MODEL)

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
HORIZON_TRANSITIONS = 8        # H: FSM transitions allowed after the intervention (6 in the first pass)
MAX_TURNS_PER_STATE = 4
LAMBDA = 0.25                  # weight of normalized recovery cost in J = 1 - U + lambda * C
OBSERVE_COST_FLOOR = 0.05      # acquisition cost of a zero-token label, as a fraction of the median replay cost
REPLICATES = 2                 # replicate 1 selects (e.g. the oracle action), replicate 2 is used for reporting
MIN_PILOT_SUCCESSES = 5        # fallback rule: below this, the primary outcome becomes constraint satisfaction

# Scenario generation.
SEED = 6975
N_TASKS_PER_SPLIT = int(os.getenv("RECOVER_TASKS_PER_SPLIT", "80"))   # train tasks; also the burned held-out tasks
N_FINAL_TASKS = int(os.getenv("RECOVER_FINAL_TASKS", "69"))           # unused held-out routes: the final split
DATA_SOURCE = os.getenv("RECOVER_DATA_SOURCE", "queries")   # "queries" (TravelPlanner tasks) or "database" (full sandbox)
DEV_FRACTION = 0.25            # share of train routes used only for hyperparameter selection
PAIR_MIX = {"deadline": 0.4, "budget": 0.4, "companion": 0.2}

# Learning / acquisition.
ENSEMBLE_SIZE = 10
TREE_MAX_DEPTH = 4
TREE_MIN_LEAF = 3
MEMORY_BUDGET = 4              # max predicates a compact controller may retain
MEMORY_COST_J = 0.01           # loss charged per retained predicate per decision: a distinction must buy >= 0.01 J
POLICY_MIN_SUPPORT = 2         # predictor falls back unless >= this many training replicates share the state & action
POLICY_MIN_CONFIDENCE = 0.75   # ...and >= this share of bootstrap trees agree on the best action
ACQ_SEEDS = 20
MEALY_MIN_GAIN = 0.005
CPU_USD_PER_HOUR = 0.05        # selection overhead is charged to the acquisition budget at this rate
CPU_USD_PER_HOUR_SENSITIVITY = 5.0
ANALYSIS_WORKERS = int(os.getenv("RECOVER_ANALYSIS_WORKERS", "8"))
ACQ_SEED_LABELS = 12
ACQ_EPSILON = 0.1
ACQ_CANDIDATES = 40            # candidates scored per decision-aware step
ACQ_HYPOTHETICALS = 3
BUDGET_FRACTIONS = (0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0)


# Hyperparameters selected on the dev split (written by the `tune` stage).
if TUNED_PATH.exists():
    globals().update(json.loads(TUNED_PATH.read_text()))


def config_hash():
    # Environment plumbing (paths, cap, parallelism) does not affect results, so it is not part of the hash.
    skip = {"DB_URL", "BUDGET_CAP_USD", "ANALYSIS_WORKERS"}
    values = {k: v for k, v in globals().items()
              if k.isupper() and k not in skip and isinstance(v, (int, float, str, tuple, dict))}
    blob = json.dumps({k: (list(v) if isinstance(v, tuple) else v) for k, v in values.items()},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:12]
