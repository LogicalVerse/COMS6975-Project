#!/bin/bash
# Full first-pass study. Resumable: re-running skips finished work. Spend is capped by RECOVER_BUDGET_USD.
set -e
cd "$(dirname "$0")/.."
P() { .venv/bin/python -m recover.pipeline "$@"; }
W=${WORKERS:-12}
P data
for split in train heldout; do
  P initial --split $split --workers $W
  P encode  --split $split --workers $W
  P changes --split $split
  P bank    --split $split --workers $W
done
P bank --split train --limit 4 --actions existing_team --reps 1 --workers $W   # pilot for the outcome rule
P baselines --workers $W
P fidelity --n 12 --workers $W
P memory2 --workers $W     # post-hoc encoder v2 + gold-memory diagnostic (labelled as such)
P ablations --workers $W   # summarized / role-scoped context, single agent, gpt-4o slice
P status
