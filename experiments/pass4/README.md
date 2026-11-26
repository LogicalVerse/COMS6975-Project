# Pass 4: restaurants only, and flight + hotel + restaurant

Pass 4 extends the study from flights alone to two new TravelPlanner domains. The agents, memory, checkpoint replay,
coordinator and protocol are the same as passes 2-3. Results are in [REPORT.md](REPORT.md); per-domain numbers are in
`dinner/results.json` and `trip/results.json`.

| Domain | What is booked | TravelPlanner data | Tasks (train + test) |
|---|---|---|---|
| **dinner** | one restaurant per traveler, tonight, in one city | restaurant table (9,551 rows; rated places only) | 60 + 60 cities |
| **trip** | one flight per traveler, one shared hotel for 2 nights, one group dinner | flight database (3.8M rows), accommodation table (5,047), restaurant table | 100 + 100 routes |

**Splits.**
- **trip:** grouped by route hash, as in pass 3. It excludes all 582 routes used by passes 1-3 (every TravelPlanner
  query route and the pass-3 train and final routes), so no trip route overlaps any earlier pass.
- **dinner:** grouped by city hash.
- **Code:** all of it is new and sits beside the frozen flight study, which it does not change. It is in
  `recover/multi/`, `recover/tools/dinner.py`, `recover/tools/trip.py` and `tests/test_multi.py`.

## Headline results (held-out test split)

| | Dinner: 59 tasks, 327 changes | Trip: 99 tasks, 497 changes |
|---|---|---|
| **Rule on memory**: decision / intervention accuracy | 92.0% / 100% | 94.6% / 100% |
| Rule on memory: task success, loss J | 99.9%, 0.171 | 95.1%, 0.149 |
| **Learned coordinator**: decision / intervention accuracy | 88.7% / 94.5% | 82.9% / 87.5% |
| Learned coordinator: task success, loss J | 94.3%, 0.205 | 84.5%, 0.218 |
| Full-history LLM: decision / intervention accuracy | 39.1% / 69.7% | 36.2% / 57.6% |
| Existing team (no memory): task success, loss J | 93.9%, 0.428 | 91.8%, 0.419 |
| Oracle (reference): decision accuracy, loss J | 96.0%, 0.165 | 98.6%, 0.129 |
| Rule minus existing team, loss J [95%] | −0.273 [−0.330, −0.222] | −0.277 [−0.309, −0.245] |
| Decision-aware minus random, held-out J | −0.015 [−0.025, −0.004] | −0.013 [−0.017, −0.007] |
| **Decision-aware minus cost-weighted random** | **−0.002 [−0.007, +0.004]** | **+0.015 [+0.011, +0.019]** |

What these show:

- **Memory makes recovery work.** It works in two new domains, on fresh data:
  - the rule on memory acts exactly when a change breaks the plan (100% intervention accuracy in both domains);
  - it cuts loss by about 0.27 against the existing team in both domains;
  - it raises task success by 7.1 points for dinner and 4.0 points for trips.
- **The learned coordinator trails the rule.** It is close on frequent changes, but weak on rare ones:
  - cuisine changes: 53% decision accuracy for dinner and 48% for trips;
  - cancellations in trips: 0-20%.

  It also reads distractor facts, a sign of overfitting with this much data.
- **Choosing replays.** Decision-aware selection beats random and uncertainty sampling at equal spend, but the gain
  comes from buying many free "continue" labels. Against cost-weighted random, which buys as many, it ties for dinner
  and is worse for trips. This matches pass 3.

## Design

**Travelers and requirements.** Two travelers per task.

- **Traveler A** states several requirements. Each can be firm or flexible:

  | Domain | A's requirements |
  |---|---|
  | dinner | budget per person; minimum rating; a cuisine to avoid (allergy, or only a dislike) |
  | trip | arrival deadline; **total trip budget** (flight + half the hotel + dinner); a cuisine to avoid; in pet pairs, a dog |

- **Traveler B** has a loose, firm budget.
- **Pairs.** Each task gives one firm/flexible pair of histories, which differ only in how firm one requirement is.
  Some statements are relayed by the other traveler.
- **What is real and what is generated.** Every flight, hotel and restaurant row is real TravelPlanner data. The
  conversations and changes are generated.

**Changes.** About 2.5 per history, and only changes after which a valid plan still exists.
1. **A probe of the pair's distinguishing fact.** It breaks the firm variant but not the flexible one.
2. **A cancellation or a harmless update.** Either a booked item is cancelled, or something nobody booked changes.
3. **A random price rise, rating drop or delay on a booked item.**

In trips a change to one part can break a limit stated about the whole trip. For example, a hotel price rise can push
A over their total budget.

**Same machinery as passes 2-3:**
- the 3-agent MetaAgent team on `gpt-4o-mini` (Search → Planner → Verifier);
- memory records in PostgreSQL, extracted by the encoder;
- yes/no facts computed from memory (23 for dinner, 29 for trip);
- three first actions: `continue`, `retrieve_validate`, `revise_validate`;
- each changed checkpoint replayed with every action, 2 replicates each;
- J = failure + 0.25 × cost / median initial-run cost;
- a hidden checker that agents cannot import: they see only the tool modules, with no API key. This is tested.

**Systems compared on the test split:**
- always continue, always retrieve, always revise;
- the existing team (unmodified MetaAgent, no memory);
- the pre-declared dependency rule;
- the learned flat controller (10 trees, depth 4, leaf 3, 5 seeds, argmin);
- the full-history LLM coordinator;
- the cross-fit oracle, for reference only.

**Accuracy measures:**
- **Decision accuracy:** the chosen action has the lowest mean J for that change.
- **Intervention accuracy:** the system acts exactly when the change broke the plan.
- **Task success:** the final plan meets every hidden hard requirement.

**Research question (A).** The analysis also simulates replay acquisition on the paid train bank. Passive, random,
uncertainty and decision-aware selection each spend the same dollars, and each resulting coordinator is scored on the
test split. This is exploratory: it was not pre-registered.

## Protocol

1. **Build** histories from the tasks (free).
2. **Capped pilot** on 6 train histories per domain ($0.35). It found three problems, all fixed before training:
   - changes that left no valid plan;
   - encoder slips (a flexible limit swapped with the preferred value, or "strict" written with a fallback limit),
     fixed with the flight encoder's consistency rules;
   - ambiguous relayed messages.

   The pilot data was then discarded.
3. **Train bank.**
4. **Freeze:** `experiments/pass4/<domain>/manifest.json` hashes the code, the dependency rule and the learner before
   any test outcome.
5. **Test bank:** adds the existing team and the LLM coordinator.
6. **One analysis.**

Spend is recorded in `data/pass4/ledger_<domain>.jsonl`, with a hard cap: $9 for dinner and $16 for trip.

## Deviations and incidents, recorded as they happened

1. **Dinner tool bug, found during training.**
   - **Problem:** agents quoted restaurant names instead of ids, so `check_dinner` reported "restaurant does not exist"
     and about 30% of initial plans looped until the step limit.
   - **Fix:** the tools and the plan reader now accept an exact name and read it as its id, and the prompts ask for
     ids.
   - **Rerun:** dinner training was stopped and its database reset, then training restarted on the fixed code. The
     aborted run cost about $1.07 and is kept in `data/pass4/aborted_train_dinner.out`. Trip was not affected.
2. **Duplicate ledger rows on the dinner final.**
   - **Cause:** `get_ledger()` is lazy and not thread-safe. Eight worker threads started at once and installed eight
     ledgers, so each real call was written once as tracked and seven more times as "untracked". The duplication
     started 4 seconds into the run.
   - **Check:** every untracked row has a tracked twin with identical token counts within 2 s, so these were
     duplicate records, not extra API calls.
   - **Response:** the run was stopped and the raw file kept as `data/pass4/ledger_dinner.raw_with_duplicates.jsonl`.
     `ledger_dinner.jsonl` now holds the tracked rows plus the 33 calls of a one-history debug run.
   - **Fix:** `recover/multi/run.py` now creates the ledger before starting threads. The final resumed from its
     cached branches, and no duplicates occurred afterwards. The trip ledger never had any.
3. **Edits after a freeze.** Neither touches what agents or coordinators see or how outcomes are scored.
   - `run.py` (not in the manifest): the ledger fix above.
   - `trip.parse_plan` accepts an unused `tables` argument, so `runtime.py` passes the tables to every domain's parser.
     This happened during trip training and does not change trip behaviour.
   - `learn.acquisition` scores all candidates in one batch instead of one at a time. Its dinner output was checked
     to be **identical** to the original code's, and it runs in 69 s instead of about 20 min.
4. **A cost-weighted random control was added after the first results** (CPU only).
   - **Why:** decision-aware selection bought 4-5x more labels than random at low budgets, because "continue" labels
     cost $0.
   - **What changed:** the control draws cells at random, weighted by 1 / predicted cost, from the same seed data and
     with the same dollar budgets.
   - **Check:** the earlier strategies' numbers were confirmed unchanged.
5. **The learned controller was not tuned.** Its hyperparameters were fixed in advance (pass-3 values), and nothing was
   selected on the final split.

## Reproduce

```bash
export PYTHONPATH="$PWD" RECOVER_TABLE_DIR="$HOME/recover_tables_pass4"
docker exec recover-pg createdb -U recover recover_dinner   # once; likewise recover_trip
for d in dinner trip; do
  export RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover_$d
  export RECOVER_LEDGER_PATH="$PWD/data/pass4/ledger_$d.jsonl" RECOVER_BUDGET_USD=16
  python -m recover.multi.run build   --domain $d --train 60 --final 60   # trip: 100 and 100
  python -m recover.multi.run bank    --domain $d --split train --workers 8
  python -m recover.multi.run freeze  --domain $d
  python -m recover.multi.run bank    --domain $d --split final --workers 8
  python -m recover.multi.run analyze --domain $d
done
python -m recover.multi.report      # writes experiments/pass4/REPORT.md
python -m pytest -q tests/test_multi.py   # offline, no API calls
```

`setup.sh` no longer installs `recover` into `.venv`. If your `.venv` is older, run `.venv/bin/pip uninstall -y recover`
once, so that agent code cannot import the hidden checker.
