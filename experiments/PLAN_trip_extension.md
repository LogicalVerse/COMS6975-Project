# Plan: flight + hotel + restaurant trips (pass 4)

Status: proposal, not started. Written 2026-11-25 on `main` at `b158651`. Nothing here is committed or paid for yet.

## Is it possible?

**Yes, with three conditions:** a free offline check shows the new decisions are not "rule-easy", a capped pilot shows
`gpt-4o-mini` can still build valid three-part plans, and there is a key with roughly $20-40.

- **The data is already on disk.** It is in `data/tp_database/raw/database/` (TravelPlanner sandbox).
  - 5,047 hotels and 9,551 restaurants.
  - 312 of the 313 cities our flights land in have at least 5 hotels and 10 restaurants.
- **After cleaning, enough choice remains.** Keeping hotels with at most 2 minimum nights that fit 2 people:
  - 252 cities still have at least 4 hotels;
  - 275 cities have both pet-friendly and no-pets options;
  - 304 have both entire-home and room options.

  That is enough to build firm/flexible pairs.
- **Fresh routes are left.** 856 train-side and 787 final-side database routes are unused by passes 1-3.
- **The code is small.** About 4,900 lines. The flight-only core is compact: checker 97 lines, spec 88, generator 235.
  New modules can sit beside the frozen ones, so both sealed passes stay reproducible.

## Why this is worth doing

Both sealed tests show memory works, but the learned coordinator had nothing to add: one or two stored facts decide the
action, and the pre-declared rule is only 0.020 J from the oracle. A trip with three parts creates **cross-part
dependencies**, where the right action depends on several facts at once. These are the "harder cases" already in our
plan. It also answers the question "is this only flights?".

## Task design

**Trip:**
- a same-day, one-way flight (as now);
- a hotel for 2-3 nights;
- one dinner reservation on the arrival evening.

Two travelers to start; three is optional later.

**Requirements.** Each one is stated as firm or flexible, which is the mechanism the project studies.

| Part | Requirement | Firm example | Flexible example | TravelPlanner field |
|---|---|---|---|---|
| Flight | Arrival deadline | "Must land by 18:00" | "Try for 18:00, 21:00 works" | `ArrTime` (as now) |
| Whole trip | Total budget per traveler (flight + hotel share + dinner) | "$900, not a cent more" | "Around $900, up to $1,000" | flight, hotel and restaurant prices |
| Hotel | Room type | "We need the entire place" | "A private room is fine" | `room type` |
| Hotel | Needs that meet house rules | "I'm bringing my dog" | "I'd bring the dog if allowed" | `house_rules` (pets, children under 10, smoking, parties, visitors) |
| Hotel | Fits the group and the stay | (hard constraint) | | `maximum occupancy`, `minimum nights` |
| Dinner | Cuisine | "Allergic to seafood" | "We'd love Mexican" | `Cuisines` (15 types) |
| Dinner | Reservation time | "Anniversary dinner at 20:00, can't miss it" | "Dinner whenever we arrive" | synthetic time (the data has no hours) |

The total budget replaces today's flight-only budget, so a change to one part can break another.

**Changes.** These are synthetic, as now; the flight, hotel and restaurant facts are real.

| Part | Change |
|---|---|
| Flight | delay, cancellation, fee (existing) |
| Hotel | listing cancelled, price increase, house-rule change ("now no pets") |
| Dinner | restaurant fully booked, reservation moved |
| Requirements | a pet is added, an extra night, a new dietary need |

**Designed cascades.** These are the cases where one fact cannot decide:
- a flight delay matters only if it misses a **firm** dinner time;
- a flight fee or a hotel price rise matters only if the **total** budget breaks;
- an added pet matters only if the booked hotel has a no-pets rule.

**Actions.** This needs a decision: keep 3, or move to 4.

| Action | Does |
|---|---|
| `continue` | keep the plan |
| `retrieve_validate` | re-check the plan against memory |
| `revise_affected` (new) | re-plan only the part the change hit; keep the rest |
| `revise_all` (today's `revise_validate`) | re-plan the whole trip |

Choosing between a local fix and a full re-plan is a decision a learner could get right where a simple rule cannot. A
flight fee, for example, is sometimes cheaper to absorb by switching hotel. The cost of the extra action: 8 replays per
change (4 actions × 2 repeats) instead of 6.

## Code changes

All of these are new modules or a `--domain trip` switch. Frozen files keep their hashes.

- `recover/data/trip.py`: load hotels and restaurants and clean them. Drop listings with more than 30 minimum nights
  (84 rows) and keep sensible prices; the median usable hotel is $609/night. Build the tables for each task.
- `recover/tasks/trip_spec.py`, `trip_generator.py`, `trip_checker.py`: firm/flexible pairs, changes, cascades, and
  the hidden checker and oracle plan, including how hotel and dinner costs are shared.
- `recover/tools/trip.py`: agent-visible `show_hotels`, `show_restaurants` and `check_trip`. Like `check_plan`, they
  only check what the agent passes in.
- `recover/runtime/trip_team.json`: Search, Planner and Verifier prompts for three parts. The plan format becomes
  `{flights, hotel, dinner}`.
- `actions` and `harness`: render the three-part plan, and add the `revise_affected` entry point.
- Memory:
  - **Encoder:** new record kinds (`total_budget`, `room_type`, `house_rule_need`, `cuisine`, `dinner_time`,
    `stay_nights`), plus gold records for them.
  - **Yes/no facts:** about 22 → 35. New ones include `chg_hotel_cancel`, `hits_hotel`, `hits_dinner`,
    `total_over_limit`, `hotel_rule_conflict`, `dinner_missed_firm` and `room_type_mandatory`.
- Coordinators: the LLM baselines see all three parts, and the dependency rule is extended and **declared before any
  outcome**.
- `recover/heldout.py`: `--domain trip`, with new databases `recover_trip_pilot` and `recover_trip_heldout`.
- Tests: offline tests for the checker, the pairs, the facts and the tools, plus an end-to-end run in mock mode
  (`METAAGENT_MOCK`, no API calls).
- The live app is optional and comes later.

## Phases: free work first, money only after the gates

| Phase | Work | Cost | Time | Gate to continue |
|---|---|---|---|---|
| 0 | Decisions below | free | 0.5 day | decisions recorded |
| 1 | Data, generator, hidden checker, changes, cascades | free | 1-2 days | every task has a valid oracle plan for both variants; paired variants need different actions |
| 2 | **Offline headroom check**: simulate outcomes with the checker, then compare the declared rule with the oracle (as in `experiments/hard_cases_headroom.py`) | free | 0.5 day | J gap between rule and oracle, lower bound above 0.05 (the pilot's rule). Otherwise redesign the cases before paying |
| 3 | Agent tools and prompts, memory, coordinators, tests in mock mode | free | 2-3 days | all offline tests pass |
| 4 | Paid smoke test, then a capped dev pilot | $3-5 cap | 0.5 day | initial plans valid ≥ 95%, replays finish ≥ 95%, encoder fields ≥ 95%; unit cost measured |
| 5 | Pre-register, freeze, train, final, seal | see below | 1-2 days of runs | single sealed analysis |

The total is about 1-1.5 weeks of work for one person, plus run time.

## Cost

These are rough estimates; the pilot will measure the real numbers.

**Basis, pass 3:**
- about 21 replays per task at about $0.002 each, so about $0.04 per task;
- $11.74 for 300 tasks (train + final).

**Assumptions for a trip:**
- each replay uses 2-2.5× more tokens (three tables, bigger plans);
- about 5 changes per task;
- 4 actions, giving about 40 replays per task at $0.004-0.005 each.

| Tasks (train + final) | 4 actions | 3 actions |
|---|---|---|
| 60 + 60 | $20-25 | $15-19 |
| 80 + 80 | $26-32 | $19-24 |
| 100 + 100 | $32-40 | $24-30 |
| 150 + 150 | $48-60 | $36-45 |

The pilot adds $3-5. With about $24, the realistic choices are 60 + 60 with 4 actions, or 80 + 80 with 3.

## Risks

1. **Bigger plans could make the agents fail.** Stalls were already the top failure in pass 3 (149 branches).
   Mitigations: the phase-4 gate; one dinner only; a stronger worker model as a fallback (higher cost).
2. **The decisions could still be rule-easy.** The phase-2 gate catches this before any money is spent.
3. **The encoder could misread the new requirement kinds.** The phase-4 gate catches this; fix the prompt before freezing.
4. **Parts of the task are synthetic.** Conversations, changes and dinner times are generated; flight, hotel and
   restaurant facts are real. Say this in the report.
5. **The hotel data has quirks.** Some listings have extreme minimum-night values, and prices reach $1,200/night.
   Filter them, and scale budgets to the data.
6. **Timeline.** If the final report is close, present phases 1-2 and the pilot as the next step rather than rushing a
   sealed run.
7. **Protocol.** It is still not a blind pre-registration, but the routes and task type are new.

## Decisions needed before phase 1

1. Budget and API key for phases 4-5.
2. The final report deadline, which decides whether phase 5 fits.
3. Actions: 3, or 4 with `revise_affected`.
4. Travelers: 2, or up to 3.
5. Who owns which phase.
