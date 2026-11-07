"""Stand-in replay bank for exercising the learning pipeline end to end WITHOUT API calls.

Every LLM role is played by the scripted double in tests/standin.py, so the outcomes describe that script, not LLM
agents: nothing trained or scored on this bank is evidence. It exists to run and inspect the real code path
(harness -> records -> fit -> save/load -> decide) before any paid data exists.

  RECOVER_DATA_DIR=... RECOVER_DB_URL=sqlite:///.../demo.db RECOVER_LEDGER_PATH=.../ledger.jsonl \
  python experiments/standin_demo.py --tasks 40 --noise 0.15
"""
import argparse
import random
import sys
from pathlib import Path

from recover import config   # import first: paths come from this process's environment
from recover.data.travelplanner import Task
from recover.memory.store import Store
from recover.runtime.harness import run_branch, run_project
from recover.tasks import checker
from recover.tasks.generator import build_pair, generate_changes, spec_after

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))
import standin  # noqa: E402

CITIES = ["Austin", "Denver", "Boston", "Tulsa", "Reno", "Omaha", "Fresno", "Akron", "Dayton", "Boise", "Macon",
          "Salem", "Provo", "Ogden", "Butte", "Tampa", "Mobile", "Eugene"]


def flights(rng, n=9):
    rows = []
    for i in range(n):
        dep = rng.randrange(5 * 60, 19 * 60, 15)
        arr = dep + rng.randrange(90, 240, 5)
        rows.append({"FlightNumber": f"F{i + 1}", "Price": rng.randrange(90, 420, 5),
                     "DepTime": f"{dep // 60:02d}:{dep % 60:02d}", "ArrTime": f"{min(arr, 1439) // 60:02d}:{min(arr, 1439) % 60:02d}"})
    return rows


def build(store, n_tasks, seed=0, noise=0.15, install=True):
    if install:   # tests install the double with their own monkeypatch instead
        standin.install()
    standin.FAULTS["noise"] = noise
    standin.RNG.seed(seed)
    rng = random.Random(seed)
    routes = [(o, d) for o in CITIES for d in CITIES if o != d]
    rng.shuffle(routes)
    made = 0
    for i, (o, d) in enumerate(routes[:n_tasks]):
        pair = build_pair(Task(f"sd-{i:03d}", o, d, "2022-03-10", flights(rng)), "train", rng,
                          rng.choice(["deadline", "budget", "companion"]))
        for s in pair or []:
            standin.PLAN[s.table_path] = checker.oracle_plan(s.travelers, checker.load_table(s.table_path))
            ckpt = run_project(store, s, budget_usd=1.0)
            if not ckpt["initial"]["valid"]:
                continue
            for ch in generate_changes(s, ckpt["plan"]):
                standin.PLAN[ch.table_path] = checker.oracle_plan(spec_after(s, ch), checker.load_table(ch.table_path))
                store.put_change(ch)
                for a in config.ACTIONS:
                    for rep in ([1] if a == "continue" else (1, 2)):
                        run_branch(store, ckpt, s, ch, a, rep)
                made += 1
    return made


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--tasks", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--noise", type=float, default=0.15)
    args = ap.parse_args()
    print(f"stand-in change points: {build(Store(), args.tasks, args.seed, args.noise)}")
