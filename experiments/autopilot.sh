#!/bin/bash
# Waits for the training run, then: gates -> freeze -> final split -> sealed analysis -> figures.
# Stops at the first failed step, before spending anything further. Progress: data/pass2/results/autopilot.log
cd "$(dirname "$0")/.."
R=data/pass2/results
LOG=$R/autopilot.log
say() { echo "[$(date '+%H:%M:%S')] $*" | tee -a "$LOG"; }
stop() { say "STOPPED: $*"; exit 1; }

say "waiting for the training run"
until grep -q '^exit=' "$R/train.log"; do sleep 60; done
grep -q '^exit=0' "$R/train.log" || stop "training run failed: $(tail -1 "$R/train.log")"
grep -q 'failed:' "$R/train.log" && stop "some training jobs failed"
say "training finished; spend so far: $(grep -E 'spent so far' "$R/train.log" | tail -1)"

.venv/bin/python experiments/check_gates.py "$R/tuning.json" > "$R/gates.log" 2>&1
GATE=$?
grep -E '^\[(PASS|FAIL)\]' "$R/gates.log" | tee -a "$LOG"
[ $GATE -eq 0 ] || stop "a training gate failed; the final split was not touched"

./experiments/run_pass2.sh freeze > "$R/freeze.log" 2>&1 || stop "freeze failed: $(tail -1 "$R/freeze.log")"
say "frozen; starting the final split"

./experiments/run_pass2.sh final > "$R/final.log" 2>&1 || stop "final stage failed: $(tail -1 "$R/final.log")"
grep -q 'failed:' "$R/final.log" && say "WARNING: some final jobs failed; see $R/final.log"
say "final analysis sealed"

mkdir -p experiments/figures
cp "$R/final_report.json" experiments/results_second_pass.json
cp "$R/final.log" experiments/results_second_pass.log
cp "$R/tuning.json" experiments/tuning_second_pass.json
.venv/bin/python -m recover.figures experiments/results_second_pass.json experiments/results_first_pass.json experiments/figures \
  >> "$LOG" 2>&1 || stop "figures failed; results are saved"
say "DONE"
