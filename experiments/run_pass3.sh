#!/bin/bash
# Third pass: new routes from the full TravelPlanner sandbox database, in its own database, folder, freeze and seal.
#   N=150 ./experiments/run_pass3.sh train | freeze | final | status     (LIMIT=2 for a small real check)
set -e
cd "$(dirname "$0")/.."
export RECOVER_DATA_SOURCE=database
export RECOVER_TASKS_PER_SPLIT=${N:-150} RECOVER_FINAL_TASKS=${N:-150}
export RECOVER_DATA_DIR=$PWD/data/pass3 RECOVER_LEDGER_PATH=$PWD/data/ledger.jsonl
export RECOVER_TP_DIR=$PWD/data/travelplanner
export RECOVER_FREEZE_PATH=$PWD/experiments/pass3/manifest_freeze.json RECOVER_SEAL_PATH=$PWD/experiments/pass3/final_seal.json
export RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover3
mkdir -p experiments/pass3 data/pass3/results
docker exec recover-pg psql -U recover -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='recover3'" | grep -q 1 \
  || docker exec recover-pg createdb -U recover recover3
P() { .venv/bin/python -m recover.pipeline "$@"; }
W=${WORKERS:-12}
case "$1" in
  train)
    P data
    P initial --split train --workers $W ${LIMIT:+--limit $LIMIT}
    P encode  --split train --workers $W ${LIMIT:+--limit $LIMIT}
    P changes --split train ${LIMIT:+--limit $LIMIT}
    P bank    --split train --workers $W ${LIMIT:+--limit $LIMIT}
    [ -n "$LIMIT" ] && exit 0
    P memory2 --split train
    P bank --split train --limit 4 --actions existing_team --reps 1 --workers $W
    P fidelity --n 12 --workers $W
    P tune
    ;;
  freeze) P freeze --note "${NOTE:-third pass, database tasks}" ;;
  final)
    P initial --split final --workers $W
    P encode  --split final --workers $W
    P changes --split final
    P bank    --split final --workers $W
    P memory2 --split final
    P baselines --workers $W
    P final
    ;;
  status) P status ;;
  *) echo "usage: $0 train|freeze|final|status"; exit 1 ;;
esac
