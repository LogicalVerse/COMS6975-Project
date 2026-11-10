# Midterm runs: commands, outputs and what they show

Runs done on 9–10 November 2026 on a fresh setup of `main` (commit `847329f`), using `gpt-4o-mini` and a personal API key.
Total spend for everything below: **about $0.05**. Outputs are shortened where marked; numbers are copied from the terminal.

These are demonstration runs on a handful of trips, not an evaluation. The evaluation numbers come from the sealed second pass
(see `HANDOFF.md`). LLM output varies, so a rerun may book different flights.

## Contents
1. [Setup checks](#1-setup-checks)
2. [Live app: firm vs flexible deadline](#2-live-app-firm-vs-flexible-deadline)
3. [Harness: one trip end to end](#3-harness-one-trip-end-to-end)
4. [Inside the database: memory, checkpoints, timing, event log](#4-inside-the-database)
5. [Caching: rerunning costs nothing](#5-caching-rerunning-costs-nothing)
6. [Firm trips: why the key test was often skipped](#6-firm-trips-why-the-key-test-was-often-skipped)
7. [Firm budget trip: the key test](#7-firm-budget-trip-the-key-test)
8. [Third-pass readiness](#8-third-pass-readiness)
9. [Spend](#9-spend)
10. [Design choices the runs show](#10-design-choices-the-runs-show)
11. [Caveats](#11-caveats)
12. [Recomputing the sealed second-pass numbers](#12-recomputing-the-sealed-second-pass-numbers)
13. [Stand-in demo: not rerun, already done by the team](#13-stand-in-demo-not-rerun-already-done-by-the-team)
14. [More live-app behaviours: cancellations, must-fly-together, refusals](#14-more-live-app-behaviours-cancellations-must-fly-together-refusals)

---

## 1. Setup checks

**Docker.** `docker info` reported server version 29.5.2, so Docker Desktop was running.

**Setup.** pyenv had Python 3.11.7 installed but not active, so `setup.sh` was pointed at it directly:

```bash
PYTHON="$(pyenv root)/versions/3.11.7/bin/python3.11" ./setup.sh
```

**Offline tests** (no API calls):

```bash
.venv/bin/python -m pytest -q
```
```text
107 passed in 188.77s (0:03:08)
```

**What it shows:** a fresh copy of the repo installs and passes every offline test. `.env` is git-ignored (`git check-ignore`
confirmed it), so the API key cannot be committed by accident.

---

## 2. Live app: firm vs flexible deadline

The core idea of the project: the same delay should get a different response depending on how firm a requirement is.

### 2a. Firm deadline

```bash
.venv/bin/python -m recover.app chat
```
```text
trip> Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. I must land by 18:00, no exceptions. Diego: My limit is $710 and timing doesn't matter to me.
```
```json
{
  "project": "live-e910931f",
  "route": "Denver->Seattle",
  "date": "2022-03-23",
  "options": 16,
  "requirements": {
    "Ravi":  {"max_price": 360, "latest_arrival": "18:00", "same_flight_as": null},
    "Diego": {"max_price": 710, "latest_arrival": "23:59", "same_flight_as": null}
  },
  "plan": {"Ravi": "F3985832", "Diego": "F3519512"},
  "valid": true,
  "usd": 0.00188
}
```

Flights on the route, with who is booked (`recover.app flights live-e910931f`, shortened):

| Flight | Price | Arrives | Booked |
|---|---|---|---|
| F3519512 | $250 | 08:32 | Diego |
| F3894309 | $257 | 15:30 | |
| F3749404 | $264 | 13:43 | |
| F3985832 | $265 | 16:58 | Ravi |
| F3985833 | $297 | 09:48 | |
| F3834875 | $306 | 20:05 | |
| F3567117 | $351 | 11:37 | |
| *(9 more, over $360 or arriving later)* | | | |

The update, at `update>`:
```text
Flight F3985832 is delayed and will now arrive at 20:40.
```
```json
{
  "action": "revise_validate",
  "plan": {"Ravi": "F3519512", "Diego": "F3519512"},
  "plan_valid_against_memory": true,
  "finished": true,
  "usd": 0.00273,
  "retained": {"chg_delay": true, "hits_plan": true, "aff_deadline_mandatory": true,
               "aff_budget_strict": true, "delay_after_pref": true, "delay_after_limit": true}
}
```

**What it shows:**
- The prompt was read correctly: $360 and 18:00 for Ravi, no time limit for Diego. "Timing doesn't matter" became `23:59`, so
  the `00:00` misreading fixed on 7 November did not occur.
- The delay to 20:40 passes Ravi's firm 18:00 limit (`delay_after_limit: true`), so the coordinator revised. Ravi moved to
  F3519512 ($250, 08:32), which meets both of his limits.
- `retained` lists the yes/no facts from memory that the coordinator used to decide.
- The first booking ($265) was valid but not the cheapest ($250 was available). This is the known "valid, not cheapest" issue:
  nothing scores price.

### 2b. Flexible deadline: same route, same kind of delay

```text
trip> Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. Try for 18:00. Anything up to 21:00 still works for me. Diego: My limit is $710 and timing doesn't matter to me.
```
```json
{
  "project": "live-9db65ed2",
  "requirements": {
    "Ravi":  {"max_price": 360, "latest_arrival": "21:00", "same_flight_as": null},
    "Diego": {"max_price": 710, "latest_arrival": null, "same_flight_as": null}
  },
  "plan": {"Ravi": "F3834875", "Diego": "F3749652"},
  "valid": true,
  "usd": 0.00205
}
```
```text
Flight F3834875 is delayed and will now arrive at 20:40.
```
```json
{
  "action": "continue",
  "plan": {"Ravi": "F3834875", "Diego": "F3749652"},
  "plan_valid_against_memory": true,
  "finished": true,
  "usd": 0.0,
  "retained": {"chg_delay": true, "hits_plan": true, "aff_budget_strict": true, "delay_after_pref": true}
}
```

**What it shows:**
- "Try for 18:00. Anything up to 21:00" was stored as a real limit of 21:00, not 18:00.
- Ravi's flight originally landed at 20:05, so 20:40 is a real delay. It passes his 18:00 preference (`delay_after_pref`) but
  not his 21:00 limit: `delay_after_limit` is absent. The coordinator therefore kept the plan, with no work and $0.

### 2c. Side by side

| | Firm trip | Flexible trip |
|---|---|---|
| Ravi's stated wish | Land by 18:00, no exceptions | Try for 18:00, up to 21:00 works |
| Stored limit | 18:00 (mandatory) | 21:00 (18:00 is only a preference) |
| Update | Delay to 20:40 | Delay to 20:40 |
| Decision | `revise_validate`, rebooked | `continue`, kept |
| Cost of the decision | $0.0027 | $0 |

A summary that only said "Ravi is booked" could not tell these two trips apart. The structured memory can.

### 2d. Decisions stored in PostgreSQL

```bash
docker exec -it recover-pg psql -U recover -d recover_live
```
```sql
SELECT system, action, rationale FROM decisions;
```
```text
    system    |     action      |                        rationale
--------------+-----------------+----------------------------------------------------------
 learned_flat | revise_validate | Flight F3985832 is delayed and will now arrive at 20:40.
 learned_flat | continue        | Flight F3834875 is delayed and will now arrive at 20:40.
```

**What it shows:** both decisions were made by the trained flat controller (`learned_flat`) and stored. The `rationale` column
holds the update text: the trained controller gives no written reason, and its reasoning is the `retained` facts above.

---

## 3. Harness: one trip end to end

The harness runs one trip through the full pipeline: messages, memory, planning, a saved checkpoint, then **every** recovery
action restored from that same checkpoint, each scored by the hidden checker. It used a separate database so the demo data
stayed apart from the study's.

```bash
docker exec recover-pg createdb -U recover recover_demo
export RECOVER_DB_URL=postgresql+psycopg://recover:recover@localhost:5433/recover_demo
.venv/bin/python -m recover.pipeline data --tasks 5      # free: builds trips from TravelPlanner
```
```text
train: 10 histories from 5 tasks
final: 138 histories from 69 tasks
```
```bash
.venv/bin/python -m recover.runtime.harness --budget 0.10 --changes 2
```

The harness picked `test-194-deadline-flexible` (Arjun and Diego, Salt Lake City to Detroit; Arjun would like to land by
19:00 but accepts 22:00). Output, shortened:

```json
{"project": "p56dc85d0fc", "checkpoint": "f4c7d20bf4c2d11c", "completed": true, "valid": true, "usd": 0.00148, "tokens": 9935, "path": ["1","2","3","4"]}
```

| Change | Action | Success | Cost | Calls | Path through the team |
|---|---|---|---|---|---|
| c1: delay to Arjun's flight | `continue` | yes | $0 | 0 | none |
| | `retrieve_validate` | yes | $0.00092 | 3 | 3 → 4 |
| | `revise_validate` | yes | $0.00205 | 6 | 1 → 2 → 3 → 4 |
| | **dependency rule chose** | **`continue`**, success | | | |
| c2: harmless change | `continue` | yes | $0 | 0 | none |
| | `retrieve_validate` | yes | $0.00093 | 3 | 3 → 4 |
| | `revise_validate` | yes | $0.00198 | 6 | 1 → 2 → 3 → 4 |
| | **dependency rule chose** | **`continue`**, success | | | |

Team states: 1 = Search, 2 = Planner, 3 = Verifier, 4 = submit.

**What it shows:**
- Each action starts from the same checkpoint (`f4c7d20bf4c2d11c`), so they are compared from an identical starting point.
- The delay stayed inside Arjun's 22:00 limit, so every action succeeded and the free one is best. The rule chose it.
- **Cost ladder:** re-checking (`retrieve_validate`) skips Search and Planner and costs about half as much as replanning
  (`revise_validate`). `continue` is free.

---

## 4. Inside the database

```bash
docker exec -it recover-pg psql -U recover -d recover_demo
```

### 4a. Memory

```sql
SELECT subject, kind, value, strength, limit_value, source_event_ids FROM memory_records;
```
```text
 subject |       kind       | value | strength | limit_value | source_event_ids
---------+------------------+-------+----------+-------------+------------------
 Arjun   | budget           | 460   | strict   |             | ["e2"]
 Arjun   | arrival_deadline | 19:00 | flexible | 22:00       | ["e3"]
 Diego   | budget           | 870   | strict   |             | ["e6"]
 Diego   | arrival_deadline | 21:00 | flexible | 23:59       | ["e7"]
```

**What it shows:** each fact keeps what was said (`value`), how firm it is (`strength`), the real limit (`limit_value`) and a
pointer to the original message (`source_event_ids`). Arjun's record is the key one: 19:00 is a wish, 22:00 is the limit.

### 4b. Checkpoint

```sql
SELECT checkpoint_id, project_id, length(data::text) AS bytes FROM checkpoints;
```
```text
  checkpoint_id   | project_id  | bytes
------------------+-------------+-------
 f4c7d20bf4c2d11c | p56dc85d0fc | 33065
```

**What it shows:** the whole state after planning fits in about 33 KB. It holds every agent's conversation, the next state,
the plan, the memory records and the flight-table version.

### 4c. Each restored run, with time

```sql
SELECT data::json->>'change_id' AS change, data::json->>'action' AS action, status,
       data::json->>'success' AS success, data::json->>'usd' AS usd, data::json->>'seconds' AS seconds
FROM outcomes WHERE data::json->>'kind' = 'branch' ORDER BY 1, 2;
```

| Change | Action | Status | Success | Cost | Seconds |
|---|---|---|---|---|---|
| c1 delay | `continue` | ok | true | $0 | 0.0 |
| c1 delay | `retrieve_validate` | ok | true | $0.00092 | 3.6 |
| c1 delay | `revise_validate` | ok | true | $0.00205 | 11.3 |
| c2 harmless | `continue` | ok | true | $0 | 0.007 |
| c2 harmless | `retrieve_validate` | ok | true | $0.00093 | 5.3 |
| c2 harmless | `revise_validate` | ok | true | $0.00198 | 10.4 |

### 4d. Speed per run, from the event log

```sql
SELECT run_id, count(*) AS events,
       round((max((data::json->>'t')::float) - min((data::json->>'t')::float))::numeric, 1) AS seconds
FROM run_events GROUP BY run_id ORDER BY min((data::json->>'t')::float);
```

| Run | Events | Seconds |
|---|---|---|
| First planning run (memory, plan, checkpoint) | 26 | 15.1 |
| `continue` (×2) | 2 | 0.0 |
| `retrieve_validate` (×2) | 11 | 3.6, 5.3 |
| `revise_validate` (×2) | 18 | 11.3, 10.4 |

**What it shows:** re-checking is about 2–3 times faster than replanning, and continuing is instant. Choosing the cheapest
action that still works saves both time and money, which is what the coordinator is for.

### 4e. Event log of the first planning run

Run with `\pset pager off` first, so the output prints inline.

```sql
SELECT seq, kind, data::json->>'actor' AS actor, left(data::json->>'text', 80) AS text
FROM run_events WHERE run_id = (SELECT run_id FROM run_events ORDER BY (data::json->>'t')::float LIMIT 1)
ORDER BY seq;
```

| Steps | Kind | Actor | What happened |
|---|---|---|---|
| 0–8 | message | Arjun, Diego | Nine messages, including irrelevant ones: a carry-on bag, a vegetarian meal, a frequent flyer account |
| 9 | memory_write | encoder | **4 records** |
| 10 | input | harness | Task and flight table given to the team |
| 11–15 | turn, tool_call, tool_result, transition | Search agent | Wrote the limits with Arjun's latest arrival as **22:00**; `show_flights` found 2 options; handed to the Planner |
| 16–17 | turn, transition | Planner | Picked F3548287 ($372, lands 11:13) |
| 18–22 | turn, tool_call, tool_result, transition | Verifier | `check_plan`: every check passed |
| 23–24 | turn, end | Verifier | Submitted: both travelers on F3548287 |
| 25 | checkpoint | harness | `f4c7d20bf4c2d11c` |

**What it shows:** nine messages became four facts that matter; the agents used the real limit, not the wish; and every
message, agent turn, tool call and handover is logged in order, ending in the checkpoint.

---

## 5. Caching: rerunning costs nothing

The same harness command, run a second time:

```bash
.venv/bin/python -m recover.runtime.harness --budget 0.10 --changes 2
```

The output was identical, and the final spend line was unchanged:

```text
{"spent_usd": 0.014859749999999993, "cap_usd": 1.0, ...}
```

**What it shows:** every finished run is stored under a key built from the checkpoint, the change and the action. A repeat
returns the stored result without calling the API, so experiments can resume after a crash and are never paid for twice.

---

## 6. Firm trips: why the key test was often skipped

The next goal was the opposite case in the harness: a firm requirement that a change breaks. Four firm trips were tried:

```bash
docker exec recover-pg psql -U recover -d recover_demo -Atc "SELECT scenario_id FROM scenarios WHERE split='train' ORDER BY 1;"
.venv/bin/python -m recover.runtime.harness --scenario <id> --budget 0.10 --changes 2
```

| Trip | Changes generated | Rule chose | Cost |
|---|---|---|---|
| `test-194-deadline-strict` | harmless only | `continue`, success | $0.0044 |
| `validation-130-deadline-strict` | harmless only | `continue`, success | $0.0045 |
| `test-567-budget-strict` | harmless only | `continue`, success | $0.0044 |
| `test-660-budget-strict` | harmless only | `continue`, success | $0.0045 |

In each case the change that would test the firm requirement was not generated. The change generator drops any change that
leaves no valid plan, because no action could fix it (`recover/tasks/generator.py`, line 204). The generator's logic has not
changed since the second pass.

A free check, with no API calls, counted the flights that meet each firm traveler's limits:

```bash
.venv/bin/python - <<'EOF'
from recover.memory.store import Store
from recover.tasks import checker
for sc in Store().get_scenarios("train"):
    if not sc.scenario_id.endswith("strict"):
        continue
    a = sc.travelers[0]
    table = checker.load_table(sc.table_path)
    ok = [f["FlightNumber"] for f in table.values() if checker.valid_for(a, f)]
    print(f"{sc.scenario_id:34} {a.name:8} budget {a.hard_budget}  deadline {a.hard_deadline}  valid flights: {len(ok)} {ok}")
EOF
```
```text
test-194-deadline-strict           Arjun    budget 460  deadline 19:00  valid flights: 1 ['F3548287']
test-567-budget-strict             Hana     budget 220  deadline 11:00  valid flights: 1 ['F3630613']
test-660-budget-strict             Ines     budget 650  deadline 17:00  valid flights: 1 ['F3720439']
validation-130-deadline-strict     Hana     budget 1010  deadline 14:00  valid flights: 1 ['F3518331']
validation-178-budget-strict       Nora     budget 370  deadline 23:30  valid flights: 3 ['F3702793', 'F3908881', 'F3696281']
```

**What it shows:**
- In four of five firm trips, the firm traveler had exactly one flight that met their limits. Any delay, fee or cancellation
  on it leaves nothing to rebook, so the test is correctly dropped.
- This is a property of the data: TravelPlanner routes have only a handful of flights each. It also explains why the sealed
  second pass kept only 37 broken-plan tests from 69 firm/flexible pairs.
- It supports the third-pass choice of the full flight database, which has more flights per route, so fewer tests should
  be dropped.

---

## 7. Firm budget trip: the key test

`validation-178-budget-strict` was the one trip with spare flights (Nora, strict budget $370, three valid flights).

```bash
.venv/bin/python -m recover.runtime.harness --scenario validation-178-budget-strict --budget 0.10 --changes 2
```

| Change | Action | Success | Checks passed | Cost | Calls | Path |
|---|---|---|---|---|---|---|
| c1: fee on Nora's flight | `continue` | **no** | 5 of 6 (0.83) | $0 | 0 | none |
| | `retrieve_validate` | yes | all | $0.00251 | 6 | 3 → 2 → 3 → 4 |
| | `revise_validate` | yes | all | $0.00266 | 6 | 1 → 2 → 3 → 4 |
| | **dependency rule chose** | **`revise_validate`**, success | | | | |
| c2: harmless change | `continue` | yes | all | $0 | 0 | none |
| | `retrieve_validate` | yes | all | $0.00096 | 3 | 3 → 4 |
| | `revise_validate` | yes | all | $0.00290 | 6 | 1 → 2 → 3 → 4 |
| | **dependency rule chose** | **`continue`**, success | | | | |

**What it shows:**
- The fee pushed Nora's flight over her strict budget, so keeping the plan failed. The rule saw this in memory and revised.
- On the harmless change, the same rule kept the plan at no cost.
- `retrieve_validate`'s path (3 → 2 → 3 → 4) shows the Verifier catching the broken plan and sending it back to the Planner.
  The re-check turned into a repair, so it cost about as much as revising.

### Harness results together

| Trip | Change | Right response | Rule chose |
|---|---|---|---|
| Arjun, flexible deadline | Delay inside his limit | Keep the plan | `continue` |
| Nora, strict budget | Fee over her budget | Intervene (`continue` fails) | `revise_validate` |
| All six trips | Harmless change | Keep the plan | `continue` |

---

## 8. Third-pass readiness

Both commands are free.

```bash
.venv/bin/python -m recover.heldout plan
```
```json
{"train_usd": 10.82, "final_usd": 13.63, "ablations_usd": 1.8, "total_usd": 26.26, "suggested_cap_usd": 34}
```

```bash
.venv/bin/python -m recover.heldout audit
```

| Check | Result | Reason |
|---|---|---|
| Preregistration complete | FAIL | Seven team decisions are still `PENDING` |
| Code committed | PASS | HEAD `847329f`, clean |
| Dataset pinned | FAIL | Full flight database not downloaded on this machine |
| Split matches preregistered routes | FAIL | Same reason |
| Model configured | PASS | `gpt-4o-mini`, key present |
| Spending cap authorized | FAIL | Still `PENDING`; projection $26.26 |
| Pilot evidence | FAIL | The capped pilot has not run |
| **Evaluator kept away from agents** | **FAIL** | See below |
| Final split untouched | PASS | 0 final checkpoints |

Result: **NOT READY**, as expected while the team decisions are pending.

**One unexpected failure.** The evaluator-separation check failed on this machine for two reasons:
1. Code written by the agents could import `recover.tasks.checker` and `recover.memory.store`, the hidden scorer and the
   database code. A likely cause, not yet confirmed, is that `setup.sh` installs the project into `.venv`, which agent code
   also runs with.
2. The flight tables (`data/flight_tables/`) are inside the same folder as the spend record (`data/ledger.jsonl`). Setting
   `RECOVER_TABLE_DIR` outside `data/` would probably fix this, but the third-pass steps do not mention it.

Neither affects the demo or the sealed results. Whoever runs the third pass needs both fixed, because the audit blocks the
run until every check passes.

---

## 9. Spend

From the project's spend record (`data/ledger.jsonl`), which uses estimated list prices:

| Runs | Cost |
|---|---|
| Live demo: 2 trips, 1 rebooking | $0.0072 |
| Harness, flexible trip (first run) | $0.0076 |
| Harness rerun (cached) | $0 |
| Harness, four firm trips with the test skipped | $0.0178 |
| Harness, Nora's strict-budget trip | $0.0113 |
| `heldout plan`, `heldout audit`, offline tests, reanalysis | $0 |
| More live-app tests (section 14), including the three-traveler retest | about $0.011 |
| **Total** | **about $0.05** |

---

## 10. Design choices the runs show

| Design choice | Where it shows | Why it matters |
|---|---|---|
| **Memory keeps how firm each requirement is**, with the wish and the real limit stored separately | Arjun: 19:00 flexible, limit 22:00 (§4a). Ravi: 18:00 mandatory vs 21:00 limit (§2) | The same delay gets a different response; this is the core idea |
| **Each fact points to its original message** (`source_event_ids`) | Every memory record (§4a) | Decisions can be traced back to what a traveler actually said; recovery actions quote those messages to the agents |
| **Memory keeps only what decides the plan** | 9 messages became 4 records (§4e) | Bags, meals and loyalty accounts do not distract the coordinator |
| **The coordinator decides from yes/no facts, not raw chat** | `retained` fields (§2) | Decisions are fast, free and explainable |
| **Three recovery actions with a cost ladder** | $0 / about $0.0009 / about $0.002; 0 s / 4–5 s / 10–11 s (§4c, §4d) | Picking the cheapest action that still works saves time and money |
| **Full-state checkpoints** | 33 KB checkpoint with every agent's conversation (§4b) | Any action can resume from the exact point after planning |
| **Every action restored from the same checkpoint** | Same checkpoint id for all six runs (§3, §7) | Actions are compared fairly from an identical start |
| **Content-hashed IDs and stored results** | Rerun returned identical results at $0 (§5) | No double spending; interrupted runs resume |
| **Full event log** | 26 ordered events for one planning run (§4e) | Every message, agent turn and tool call is auditable |
| **Opaque project IDs** | Agents see `p56dc85d0fc`, not `test-194-deadline-flexible` | The hidden variant name stays out of the agents' view; this fixes a defect found after the second pass |
| **Changes with no possible fix are dropped** | Four firm trips lost their test (§6) | Only fixable changes are scored, but routes with one valid flight cannot test firm requirements |
| **Hidden checker scores every outcome** | `success`, `satisfaction` 0.83 for the failed `continue` (§7) | Outcomes are judged against the true requirements, not the agents' own view |
| **Spending caps** | `--budget 0.10` per trip; `RECOVER_BUDGET_USD=1` overall | A loop or bug cannot run up the bill |
| **Separate databases per use** | `recover_live` for the app, `recover_demo` for the harness | Demo data never mixes with study data |

---

## 11. Caveats

- **Small and not an evaluation.** These are seven trips, picked partly to show specific behaviour. The evaluation evidence is
  the sealed second pass: 251 changes on 69 unseen tasks.
- **The rule, not learning.** The harness used the hand-written dependency rule, and the live app the trained controller. In
  the second pass, the trained controller made the same choice as a simple rule on all 251 changes, so these runs show memory
  plus a simple decision working, not learning beyond it.
- **LLM output varies.** Rebooked flights and costs can differ on a rerun.
- **Costs are estimates** from list prices in the code; the OpenAI dashboard has the exact amount billed.
- **Template trips.** The harness trips are generated from templates, with two travelers each.

---

## 12. Recomputing the sealed second-pass numbers

A free check that the evaluation numbers in `HANDOFF.md` follow from the committed results.

```bash
.venv/bin/python experiments/review/pass2_reanalysis.py
git status
```

**Recomputed vs sealed** (each pair is `[recomputed, sealed]`; shortened):

| System | Success | J |
|---|---|---|
| Always continue | 0.5817 = 0.5817 | 0.4183 = 0.4183 |
| Always retrieve | 0.9721 = 0.9721 | 0.3265 = 0.3265 |
| Always revise | 0.9602 = 0.9602 | 0.3816 = 0.3816 |
| Full-history LLM | 0.9363 = 0.9363 | |
| Living-spec LLM | 0.9442 = 0.9442 | |
| Existing team | 0.9363 = 0.9363 | |
| Oracle | 0.9641 = 0.9641 | |

**J at the study's cost weight (λ = 0.25),** from the script's trade-off table: learned flat 0.2068, full-history LLM 0.2855,
always retrieve 0.3265, existing team 0.4527. These match the handoff (0.207, 0.286, 0.326, 0.453).

**Where our system's advantage comes from** (our J minus theirs, split into success and cost):

| Against | J difference | From success | From cost |
|---|---|---|---|
| Existing team | -0.246 | -0.024 | **-0.222** |
| Full-history LLM | -0.079 | -0.024 | -0.055 |
| Living-spec LLM | -0.082 | -0.016 | -0.066 |
| Always revise | -0.175 | 0.000 | -0.175 |
| Always retrieve | -0.120 | +0.012 | -0.132 |

**Cost weight.** Our system beats always-retrieve only when the cost weight λ is above about **0.023**. At λ = 0, 0.01 and
0.02, always retrieving had the lowest J of the systems compared.

**Acquisition with labels matched to random** (difference in J at each budget fraction):

| Budget | Decision-aware | Uncertainty | Passive |
|---|---|---|---|
| 5% | -0.0126 | -0.0042 | -0.0064 |
| 10% | -0.0077 | -0.0049 | -0.0026 |
| 20% | -0.0076 | -0.0063 | -0.0071 |
| 35% | -0.0044 | -0.0034 | -0.0071 |

**What it shows:**
- Every fixed-system and coordinator success rate, and every fixed-system J, recomputes exactly from the committed per-change
  rows. The reanalysis outputs were unchanged in `git status`, so they reproduced byte for byte on this machine.
- The advantage over the existing team is about 90% cost, and the success differences are small.
- Once decision-aware selection is compared at the same number of labels, its 5% gain over random shrinks from -0.050 to about
  -0.013. This is the confound noted in `HANDOFF.md`.
- What this cannot check: the primary acquisition interval needs the replay data, which exists only in Arya's database.

`git status` also showed `experiments/heldout/audit.json` as modified. The `heldout audit` run in section 8 rewrote it with this
machine's results; restore it with `git checkout -- experiments/heldout/audit.json` so the team's version is not overwritten.

---

## 13. Stand-in demo: not rerun, already done by the team

**What it is.** `experiments/standin_demo.py` runs the real pipeline with a scripted fake team in place of every AI role,
including the agents and the memory encoder. It makes no API calls. It invents trips on fictional routes (9 random flights
each), runs the real harness on each (memory, planning, checkpoint, changes), and replays every action from each checkpoint,
scored by the real hidden checker. The scripted Planner always proposes the best valid plan, and the scripted Verifier skips
its check part of the time (`--noise 0.15`) to imitate unreliable agents. The result is a replay bank that the learning and
acquisition code can train on. Because the outcomes describe the script, not AI agents, nothing trained on it is evidence.

**Why it was not rerun.** Ayush already built stand-in banks and ran the corrected acquisition method on them, with the
results committed in `experiments/acquisition/standin_dev_results.json`. The offline test suite also builds a 14-trip stand-in
bank every time it runs (`tests/test_learning_pipeline.py`), and it passed here as part of the 107 tests. A rerun would only show
that the same code runs on this machine.

An attempt was started and stopped. The first try used relative paths, which the agents' tool code could not resolve, so it
recorded no change points. The second hit the `.env` spending cap of $1 on the script's fake costs. No real money was spent.

**The team's results** (development data only: 10 seeds; difference in J as the area under the curve across budgets;
negative means decision-aware did better; brackets are 95% intervals):

| Bank | Contexts | Decision-aware minus random (deployed policy) | Decision-aware minus cost-weighted random (deployed) | Decision-aware minus uncertainty (model's best action) |
|---|---|---|---|---|
| About 60 tasks, CPU at $0.05/h | 179 | +0.0046 [-0.0126, +0.0232] | +0.0028 [-0.0158, +0.0240] | -0.0228 [-0.0368, -0.0090] |
| About 60 tasks, CPU at $5/h | 179 | +0.0031 [-0.0173, +0.0237] | +0.0014 [-0.0174, +0.0222] | -0.0135 [-0.0280, +0.0017] |
| About 120 tasks, CPU at $0.05/h | 328 | +0.0033 [-0.0066, +0.0124] | +0.0016 [-0.0086, +0.0121] | -0.0176 [-0.0270, -0.0085] |

**What it shows:**
- For the policy that would actually be deployed, decision-aware acquisition was **not distinguishable from random or
  cost-weighted random** on any bank: every interval includes zero.
- On the model's best-action policy, decision-aware looked better than uncertainty sampling. The team **withdrew** that claim:
  rebuilding the same bank in a fresh environment, with identical success outcomes, gave -0.0015, outside the original
  interval. Ten development seeds understate how much results vary (`experiments/protocol_changes.json`).
- This is why the third pass compares decision-aware acquisition against cost-weighted random on real agents, and why the
  provisional verdict for learned acquisition is no-go.

---

## 14. More live-app behaviours: cancellations, must-fly-together, refusals

The sample prompts from `GETTING_STARTED.md`, section 4, run in `recover.app chat`. The updates in these runs cost about $0.006 in
total (from the `usd` fields).

### 14a. Unknown route

```text
trip> Book Ana a flight from Atlantis to Mordor, budget 300.
Sorry: No flight table for Atlantis -> Mordor. Run `routes` to see the available routes.
```

### 14b. Preference vs real limit, then a cancellation

```text
trip> Maya and Leo are flying from Denver to Atlanta. Maya: I can spend at most $400 and I absolutely must land by 16:00. Leo: Ideally under $300, but I could stretch to $600. Any arrival that day is fine, and I'd like to be on Maya's flight if possible.
```
```json
{
  "project": "live-7616ade2",
  "route": "Denver->Atlanta",
  "options": 14,
  "requirements": {
    "Maya": {"max_price": 400, "latest_arrival": "16:00", "same_flight_as": null},
    "Leo":  {"max_price": 600, "latest_arrival": "23:59", "same_flight_as": null}
  },
  "plan": {"Maya": "F3527451", "Leo": "F3527451"},
  "valid": true,
  "usd": 0.00124
}
```
```text
update> Bad news, flight F3527451 was just cancelled by the airline.
```
```json
{
  "action": "revise_validate",
  "plan": {"Maya": "F3530512", "Leo": "F3530512"},
  "plan_valid_against_memory": true,
  "finished": true,
  "usd": 0.00181,
  "retained": {"chg_cancel": true, "hits_plan": true, "hits_two": true, "aff_deadline_mandatory": true,
               "aff_budget_strict": true, "plan_shared": true, "b_prefers_companion": true}
}
```

Flights after the cancellation (`recover.app flights live-7616ade2`, shortened):

| Flight | Price | Arrives | Booked |
|---|---|---|---|
| F3530512 | $303 | 10:53 | Maya, Leo |
| F3912008 | $410 | 22:26 | |
| F3532056 | $416 | 14:51 | |
| *(10 more, all over $400)* | | | |

**What it shows:**
- Leo's "ideally under $300, but I could stretch to $600" became a real limit of $600, and "I'd like to be on Maya's flight"
  stayed a preference (`same_flight_as: null`, `b_prefers_companion`).
- After the cancellation, F3530512 was the only flight left at $400 or less. Maya was rebooked onto it, and Leo stayed with her.

### 14c. Harmless change on the same trip

```text
update> Flight F3912008 is delayed and now lands at 23:30.
```
```json
{
  "action": "continue",
  "plan": {"Maya": "F3530512", "Leo": "F3530512"},
  "usd": 0.0,
  "retained": {"chg_delay": true, "plan_shared": true, "b_prefers_companion": true}
}
```

**What it shows:** nobody was on F3912008 (no `hits_plan`), so the coordinator kept the plan at no cost. The plan shown is the
rebooking from 14b, so the app tracks the latest plan.

### 14d. Must fly together, refusals, then a cancellation

```text
trip> Ana and Tom are flying from Denver to Miami. Ana: My budget is $600, firm. I need to land by 22:00. Tom: My budget is $700. Any time that day is fine. Ana and I have to be on the same flight.
```
```json
{
  "project": "live-9569c537",
  "route": "Denver->Miami",
  "options": 5,
  "requirements": {
    "Ana": {"max_price": 600, "latest_arrival": "22:00", "same_flight_as": null},
    "Tom": {"max_price": 700, "latest_arrival": "23:59", "same_flight_as": "Ana"}
  },
  "plan": {"Ana": "F3897225", "Tom": "F3897225"},
  "valid": true,
  "usd": 0.00121
}
```
```text
update> The in-flight movie changed.
Sorry: I can handle a cancellation, a delay, a fee or price change, or a new deadline.

update> Flight F0000 is delayed to 18:00.
Sorry: Flight F0000 is not in this trip's flight table.

update> Flight F3897225 was cancelled.
```
```json
{
  "action": "revise_validate",
  "plan": {"Ana": "F3689549", "Tom": "F3689549"},
  "plan_valid_against_memory": true,
  "finished": true,
  "usd": 0.00172,
  "retained": {"chg_cancel": true, "hits_plan": true, "hits_two": true, "aff_deadline_mandatory": true,
               "aff_budget_strict": true, "aff_must_companion": true, "plan_shared": true}
}
```

Flights after the cancellation (`recover.app flights live-9569c537`):

| Flight | Price | Arrives | Booked |
|---|---|---|---|
| F3689549 | $559 | 17:59 | Ana, Tom |
| F3956148 | $636 | 16:37 | |
| F3566470 | $747 | 06:24 | |
| F3621829 | $815 | 18:45 | |

**What it shows:**
- "Ana and I have to be on the same flight" became a requirement (`same_flight_as: "Ana"`, `aff_must_companion`), unlike
  Leo's "I'd like to" in 14b. The wording decides what memory stores.
- After the cancellation, F3689549 was the only flight within Ana's $600, and both travelers were moved to it together.
- Unsupported updates and unknown flights are refused clearly, at almost no cost.

### 14e. Summary

| Test | Expected | Result |
|---|---|---|
| Unknown route | Refused | `Sorry:` |
| Cancellation, travelers who prefer to fly together | Rebook within limits | `revise_validate`; both on the only flight within $400 |
| Delay to a flight nobody is on | Keep the plan | `continue`, $0 |
| Unsupported update | Refused | `Sorry:` |
| Unknown flight | Refused | `Sorry:` |
| Cancellation, travelers who must fly together | Rebook together within limits | `revise_validate`; both on the only flight within $600 |

All six behaved as `GETTING_STARTED.md` describes.

### 14f. Three travelers: the known problem, retested once

`HANDOFF.md` lists three travelers as a known problem: in 1 of 1 tries, a cancellation did not finish, and the app warned but
still showed the cancelled flight as the plan. The study itself only uses two travelers. This prompt was written for this retest
(cost about $0.005):

```text
trip> Maya, Leo and Ana are flying from Denver to Atlanta. Maya: I can spend at most $400 and I must land by 16:00. Leo: My budget is $600; any arrival that day is fine. Ana: My budget is $500 and I need to land by 20:00. Leo and Maya have to be on the same flight.
```
```json
{
  "project": "live-f0406aaa",
  "requirements": {
    "Maya": {"max_price": 400, "latest_arrival": "16:00", "same_flight_as": null},
    "Leo":  {"max_price": 600, "latest_arrival": "23:59", "same_flight_as": "Maya"},
    "Ana":  {"max_price": 500, "latest_arrival": "20:00", "same_flight_as": null}
  },
  "plan": {"Maya": "F3527451", "Leo": "F3527451", "Ana": "F4004685"},
  "valid": true,
  "usd": 0.00192
}
```
```text
update> Bad news, flight F3527451 was just cancelled by the airline.
```
```json
{
  "action": "revise_validate",
  "plan": {"Maya": "F3530512", "Leo": "F3530512", "Ana": "F3530512"},
  "plan_valid_against_memory": true,
  "finished": true,
  "usd": 0.00267,
  "retained": {"chg_cancel": true, "hits_plan": true, "hits_two": true, "aff_deadline_mandatory": true,
               "aff_budget_strict": true, "aff_must_companion": true, "plan_shared": true}
}
```

**What it shows:**
- All three travelers' limits and Leo's must-fly link were read correctly, and the first plan was valid.
- After the cancellation, the recovery finished with a valid plan and no warning. Maya and Leo moved together to F3530512
  ($303, lands 10:53), the only flight left within Maya's $400. The handoff's failure did not occur this time.
- **Quirk:** Ana was moved too, from F4004685 ($459, 15:00) to F3530512, although her flight was not cancelled. The new flight
  is valid and cheaper, but the revise instruction says to keep other travelers' flights unless their requirements force a
  change. The checker does not score this, because it only checks that limits are met.
- Three travelers now stand at 1 success and 1 failure across two tries: the problem is intermittent, and still essentially
  untested.
