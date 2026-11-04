#!/bin/bash
# Second pass. Uses its own database and data folder; the ledger (and spending cap) is shared with the first pass.
#   ./experiments/run_pass2.sh train     all train tasks + tuning (no final-split access)
#   ./experiments/run_pass2.sh freeze    fingerprint everything; unlocks the final split
#   ./experiments/run_pass2.sh final     final-split runs + the one-time sealed analysis
set -e
cd "$(dirname "$0")/.."
export RECOVER_DATA_DIR=$PWD/data/pass2
export RECOVER_LEDGER_PATH=$PWD/data/ledger.jsonl
export RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover2
docker exec recover-pg psql -U recover -d postgres -tc "SELECT 1 FROM pg_database WHERE datname='recover2'" | grep -q 1 \
  || docker exec recover-pg createdb -U recover recover2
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
    P bank --split train --limit 4 --actions existing_team --reps 1 --workers $W   # pilot for the outcome rule
    P fidelity --n 12 --workers $W
    P tune
    ;;
  freeze) P freeze --note "${NOTE:-second pass}" ;;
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
