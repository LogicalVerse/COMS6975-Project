# Getting started

For anyone new to this repo. Follow it top to bottom: you will have the system running in about 15 minutes, for about
3 cents of API credit if you try every sample. For results and research detail, see [README.md](README.md).

**Current research direction (2026-12-13): SEM, an ICML 2027 method paper.** The offline feasibility work is done.
See [section 14](#14-sem-offline-feasibility-icml-2027-direction) to run it, `experiments/sem/findings.txt` for the
outcome, and `CLAUDE.md` for the context Claude Code loads in this repo.

## 1. What this project is

When several AI agents work on a task and something changes partway through, should they carry on, re-check, or redo
the work? Keeping every message is expensive, and summarising can lose the detail that decides the answer.

We use flight booking as the test. Two travelers can look the same in a summary ("booked on flight A") while one *must*
land by 09:00 and the other only *prefers* to. If that flight is delayed, only one plan is broken.

The project has three parts:

- **A team of agents** that books flights (built on [MetaAgent](https://github.com/SaFo-Lab/MetaAgent)).
- **A memory** that stores what travelers said and how firm each requirement is (PostgreSQL).
- **A small trained coordinator** that picks a response when something changes: `continue`, `retrieve_validate` or
  `revise_validate`.

The research question is how to train that coordinator cheaply: which replay experiments are worth paying for?

## 2. What you need

| Tool | Notes |
|---|---|
| Python 3.10 or newer | `python3 --version`. We used 3.11. |
| Docker Desktop | Runs PostgreSQL. It must be **open and running** before setup. |
| Git | To clone the repo. |
| OpenAI API key | Only for real runs. Setup and tests do not need one. Create one at platform.openai.com, under API keys. Ask the team if the course provides one. |

On macOS, install Docker Desktop from docker.com, open it, and wait until it says it is running. Check with:

```bash
docker info          # prints details if Docker is up; an error means it is not running
```

On Windows, use WSL 2 with Docker Desktop's WSL integration turned on, and run everything from the WSL terminal. This guide
was tested on macOS, not Windows.

## 3. Set up

```bash
git clone <repo-url>
cd COMS6975-Project
./setup.sh                          # about 3-5 minutes; spends no API credits
```

If `python3.11` is not installed, use the version you have: `PYTHON=python3.12 ./setup.sh`.

`setup.sh` is safe to run again. It creates `.venv`, installs everything, creates `.env`, starts PostgreSQL, creates the
databases, downloads the flight data and the full TravelPlanner sandbox database (59 MB, needed by passes 3-5 and
SEM), and runs the offline tests. It should end with a line like `181 passed` and `Done.` `requirements-lock.txt`
lists the exact package versions of a fresh Python 3.12 environment that passed every test, if you need to match it.

Then add your key to `.env` (never commit this file):

```text
OPENAI_API_KEY=sk-...
```

## 4. Try it

### Your first trip

Start an interactive session:

```bash
.venv/bin/python -m recover.app chat
```

At `trip>`, paste this as one line:

```text
Ravi and Priya are flying from New Orleans to Miami. Ravi: $300 is all I've got for the flight, not a cent more. Touchdown after 20:00 is a dealbreaker. Priya: I can pay up to $520. I don't care when we land that day. Same plane as Ravi would be nice but it's not essential.
```

After about 30 seconds you should see JSON like this. Exact flights can differ, because LLM output varies:

```json
{
  "project": "live-2ae225ae",
  "route": "New Orleans->Miami",
  "requirements": {
    "Ravi": {"max_price": 300, "latest_arrival": "20:00", "same_flight_as": null},
    "Priya": {"max_price": 520, "latest_arrival": null, "same_flight_as": null}
  },
  "plan": {"Ravi": "F3688246", "Priya": "F3686109"},
  "valid": true
}
```

Check two things: the limits match what the travelers said, and `valid` is `true`. Note that "would be nice" did not become
a requirement, so `same_flight_as` is `null`.

At `update>`, type a change using a flight from **your** plan:

```text
Flight F3688246 now carries a mandatory fee of $122 per passenger.
```

The `action` field shows what the trained coordinator chose, and `plan` shows the result. Here the fee pushes Ravi over
$300, so it chooses `revise_validate` and rebooks him. Type `quit` to leave.

### The key example: same event, different decision

This shows what the project is about. These two trips differ only in how firm Ravi's deadline is. Run each in its own
`chat` session, and give each the same delay to the flight **Ravi** is booked on.

**Trip 1, firm deadline:**

```text
Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. I must land by 18:00, no exceptions. Diego: My limit is $710 and timing doesn't matter to me.
```

**Trip 2, flexible deadline:**

```text
Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. Try for 18:00. Anything up to 21:00 still works for me. Diego: My limit is $710 and timing doesn't matter to me.
```

**The same update for both:**

```text
Flight <Ravi's flight> is delayed and will now arrive at 20:40.
```

| Trip | Expected `action` | Why |
|---|---|---|
| Firm deadline | `revise_validate` | 20:40 breaks the 18:00 limit, so Ravi is rebooked |
| Flexible deadline | `continue` | 20:40 is inside the 21:00 limit, so no work and $0 |

A summary saying only "Ravi is booked" could not tell these apart. The memory can.

### More samples to try

| Try this | Expected `action` |
|---|---|
| **Cancellation.** Trip below, then `Bad news, flight <booked flight> was just cancelled by the airline.` | `revise_validate`: both are moved to a new flight |
| **Must fly together.** Trip below, then `Flight <booked flight> was cancelled.` | `revise_validate`: Ana and Tom stay on one flight |
| **Harmless change.** Either trip, then `Flight <flight nobody is on> is delayed and now lands at 23:30.` | `continue`: nobody is affected, and it costs $0 |

Cancellation trip:

```text
Maya and Leo are flying from Denver to Atlanta. Maya: I can spend at most $400 and I absolutely must land by 16:00. Leo: Ideally under $300, but I could stretch to $600. Any arrival that day is fine, and I'd like to be on Maya's flight if possible.
```

Must-fly-together trip:

```text
Ana and Tom are flying from Denver to Miami. Ana: My budget is $600, firm. I need to land by 22:00. Tom: My budget is $700. Any time that day is fine. Ana and I have to be on the same flight.
```

Eight more tested trips are in [experiments/sample_prompts.md](experiments/sample_prompts.md).

### These should be refused

Good systems say no clearly. Each of these gives a `Sorry:` message and costs almost nothing:

| Type | Why |
|---|---|
| `Book Ana a flight from Atlantis to Mordor, budget 300.` (at `trip>`) | No flight table for that route |
| `The in-flight movie changed.` (at `update>`) | Not a supported kind of update |
| `Flight F0000 is delayed to 18:00.` (at `update>`) | That flight is not in the table |

If no flight can meet a new limit, the result has a `warning` and `plan_valid_against_memory: false`. That is correct:
it is telling you that it could not confirm a valid plan.

### Without the interactive prompt

Use these in a script, or to look at a trip again later:

```bash
app() { .venv/bin/python -m recover.app "$@"; }   # a shortcut for this terminal
app routes --match Miami              # routes that have flight data
app new 'Maya and Leo are flying from Denver to Atlanta. Maya: at most $400, must land by 16:00. Leo: up to $600.'
app flights <project>                 # the trip's flights, with who is booked on each
app update <project> 'Flight F3527451 was cancelled.'
app show <project>                    # everything stored for that trip
```

`new` prints a project id such as `live-1d2b6d0c`. Use single quotes so the shell leaves `$` alone. If a prompt contains an
apostrophe, use `chat` instead.

### What prompts need

| Needs | Details |
|---|---|
| A known route | Check with `app routes`. The date comes from the stored flight table. |
| Named travelers | Say who each requirement belongs to, with budgets and latest arrival times. |
| A supported update | A cancellation, a delay with a new arrival time, a fee or new price, or a new deadline. |

Each trip plus update costs about half a cent.

## 5. Look at the database

Everything lives in PostgreSQL inside Docker.

```bash
docker compose up -d                                       # start it if it is stopped
docker exec -it recover-pg psql -U recover -d recover_live # open a SQL prompt
```

```sql
\dt                                                        -- list tables
SELECT event_id, speaker, text FROM events LIMIT 20;
SELECT subject, kind, value, strength, limit_value FROM memory_records LIMIT 20;
SELECT system, action, rationale FROM decisions;
\q                                                         -- quit
```

Avoid `SELECT *` on `runs` and `replay_results`: they hold full agent conversations.

| Table | Holds |
|---|---|
| `scenarios` | Each trip, with its travelers |
| `events` | Original messages, exactly as written |
| `memory_records` | Structured facts, each pointing back to its message |
| `runs` | Planning runs, plans and saved checkpoints |
| `changes` | Each change event |
| `working_states` | The yes/no facts the coordinator saw |
| `replay_results` | What each action did, with outcome and cost |
| `decisions` | Which action a coordinator chose |

For a visual tool (DBeaver, pgAdmin, TablePlus), connect to host `localhost`, port **5433**, user `recover`, password
`recover`. This password is only for the local container.

| Database | Contains |
|---|---|
| `recover_live` | Live prompts and comparison runs |
| `recover2` | Second pass, including the sealed final results |
| `recover` | First pass, or a default for study commands run without the pass-2 script |

A fresh clone has empty databases. To see the study's data, ask for the dumps (section 9).

## 6. Everyday commands

| Task | Command |
|---|---|
| After a reboot | Open Docker Desktop, then `docker compose up -d` |
| Start PostgreSQL | `docker compose up -d` |
| Stop PostgreSQL (keeps data) | `docker compose down` |
| Run offline tests | `.venv/bin/python -m pytest` |
| See a team's agents and states | `cd MetaAgent && ../.venv/bin/python cli.py show ../recover/runtime/flight_team.json` |
| Redraw all figures | `.venv/bin/python -m recover.figures experiments/results_second_pass.json experiments/results_first_pass.json experiments/figures` |
| Check spend | Pass-2 status: `./experiments/run_pass2.sh status` |

Do not run `docker compose down -v`. The `-v` deletes the database volume.

You do not need to activate the environment, because every command calls `.venv/bin/python` directly.

## 7. Understand the code

Read in this order:

| # | File | Why |
|---|---|---|
| 1 | `README.md`, "How it works" and "Final results" | The whole study in one page |
| 2 | `experiments/sample_prompts.md` | What the system does from the outside |
| 3 | `recover/app.py` | The clearest end-to-end path through the code |
| 4 | `recover/runtime/flight_team.json` | The agents, states and transitions |
| 5 | `recover/runtime/mas.py` | How MetaAgent runs and how checkpoints work |
| 6 | `recover/runtime/actions.py` | What each recovery action does |
| 7 | `recover/memory/encoder.py`, `state.py`, `store.py` | Messages to records to yes/no facts to PostgreSQL |
| 8 | `recover/tasks/generator.py`, `checker.py` | How test scenarios are built and scored |
| 9 | `recover/learn/models.py`, `acquisition.py` | The controllers and the research method |
| 10 | `recover/analysis.py`, `freeze.py` | Statistics and the protections on the final split (passes 1-2) |
| 11 | `recover/runtime/harness.py` | Checkpoint-replay harness: event log, checkpoints, isolated branches, outcomes |
| 12 | `recover/learn/records.py`, `policy.py`, `train.py` | Replay records, learned and compact controllers, CLI |
| 13 | `recover/learn/acquire.py`, `recover/heldout.py` | Corrected acquisition and the third-pass protocol (section 13) |

`MetaAgent/` is the vendored framework; `MetaAgent/UPSTREAM.md` lists our changes to it. `tests/` is also useful
reading: the tests show how each part is meant to behave.

### Key terms

| Term | Meaning |
|---|---|
| Checkpoint | A saved copy of every agent's conversation, so a run can resume from that point |
| Replay | Restoring a checkpoint and trying one action to see what happens |
| Replay bank | All the replay outcomes, saved |
| Acquisition | Choosing which replays to pay for |
| Predicate | One yes/no fact in compact memory, such as "the delay passes this traveler's limit" |
| J | The score: `1 - success + 0.25 x cost`. Lower is better. |
| Oracle | The best action found by trying them all, used as a reference |
| Flat / Mealy | The two trained controllers. Flat is decision trees; Mealy is a small state machine. |
| Burned split | Tasks whose results we already saw, so they can no longer give clean evidence |
| Final split | The 69 tasks locked until everything was frozen, then scored once |

Nothing here trains an LLM. Only small decision trees are trained; see the README section on what is trained.

## 8. Rerunning experiments

**Read this before spending credits.** Real runs cost money, and there is a hard cap in `.env`.

| What you want | Cost | Command |
|---|---|---|
| Change code and check it | Free | `.venv/bin/python -m pytest` |
| Small real test | Cents | `LIMIT=2 ./experiments/run_pass2.sh train` |
| All training tasks | About $3.50 | `./experiments/run_pass2.sh train` |
| Live comparison | About $0.40 | `.venv/bin/python -m recover.app_eval --pairs 15` |

Rules that protect the results:

- **The final split is used up.** `experiments/final_seal.json` records its one run, so `freeze` and `final` now refuse
  to run. This is deliberate. Do not delete the seal to rerun it, and do not tune anything on those tasks.
- **New claims need new unseen data.** Keep a fresh test set, tune on training data, then freeze.
- **Changing `flight_team.json` invalidates checkpoints,** so planning runs must be redone.
- **Spend is counted per clone,** in `data/ledger.jsonl`. `RECOVER_BUDGET_USD` caps it. The cap protects against loops, and
  your actual credit limit still applies. Use `gpt-4o` only for small slices: it costs about 15 times more.
- **Label anything decided after seeing results** as post-hoc.

The full order for a new study round is in [experiments/PLAN_second_pass.md](experiments/PLAN_second_pass.md).

## 9. Sharing the data

The repo has the code, results, figures and trained controller. The raw replay data is only in the machine that ran
it. The owner can export it:

```bash
docker exec recover-pg pg_dump -U recover -Fc recover2 > recover2.dump
```

Share that file privately, not through git. To load it into your own setup:

```bash
docker exec -i recover-pg pg_restore -U recover -d recover2 --clean --if-exists --no-owner < recover2.dump
```

This is enough for browsing and SQL. Stored flight-table paths point to the original machine, so replays cannot be
resumed from a dump.

## 10. Where things are

| Path | Contents | In git? |
|---|---|---|
| `recover/` | Our code | Yes |
| `MetaAgent/` | Vendored framework | Yes |
| `tests/` | Offline tests | Yes |
| `experiments/` | Plan, manifests, seal, results, figures, sample prompts, controller | Yes |
| `experiments/heldout/` | Third-pass preregistration (draft) and readiness audit | Yes |
| `experiments/review/`, `protocol_changes.json` | Post-seal review: exploratory reanalysis, defects, withdrawn claims | Yes |
| `recover/sem/`, `tests/test_sem_*.py` | SEM offline feasibility code and tests (section 14) | Yes |
| `experiments/sem/` | SEM results: `findings.txt` first, then `feasibility_summary.json` | Yes |
| `CLAUDE.md` | Context Claude Code loads automatically in this repo | Yes |
| `data/` | Downloads, flight tables, ledger, working files | No |
| `.env` | Your key and settings | **No, never** |
| `.venv/` | Python environment | No |

## 11. If something goes wrong

| Problem | Fix |
|---|---|
| `Docker is not running` / `Cannot connect to the Docker daemon` | Open Docker Desktop, wait for it to start, retry |
| `Python not found` | Install Python 3.10+, or run `PYTHON=python3.12 ./setup.sh` |
| Container name `recover-pg` already in use | Another copy of the repo created it. Run `docker rm -f recover-pg`, then rerun setup. |
| Port 5433 in use | Change the left number in `docker-compose.yml` and in the database URLs |
| `No flight table for ...` | Use a route from `recover.app routes` |
| `Sorry: I can handle a cancellation...` | Only the four update types are supported |
| A `warning` about no confirmed plan | No flight may meet those limits. Try relaxing one. |
| `The api_key client option must be set` or a 401 error | Add a valid `OPENAI_API_KEY` to `.env` |
| `BudgetExceeded` | Spend reached the cap. Check it before raising `RECOVER_BUDGET_USD`. |
| `The final split is locked` / `It may only run once` | Working as intended; see section 8 |
| Agents give different answers on repeat runs | Normal. LLM output varies. |

Agent-written code runs in a subprocess on your machine. Its environment is scrubbed (no API keys, and only
`tools/flights.py` is importable), but it is not a security sandbox: it runs as your user with file access, so read
`tools/flights.py` before pointing this at anything sensitive.

## 12. You are set up when

- [ ] `./setup.sh` ends with `181 passed` and `Done.` (the count may grow)
- [ ] `.env` has your key, and `git status` does not list it
- [ ] The Ravi and Priya trip gives `"valid": true`
- [ ] A change to a booked flight gives an `action` and a plan
- [ ] The firm trip gives `revise_validate` and the flexible trip gives `continue`
- [ ] `SELECT * FROM decisions;` in `recover_live` shows your decisions

Then read the [README results](README.md#final-results) and the code in the section 7 order.

## 13. Running the next training round (third pass)

For whoever runs the next round. This trains on routes the project has never used, from the full TravelPlanner sandbox
database (3.8M flight rows), and evaluates on a fresh held-out split that is scored once. The earlier sealed results are
not affected.

**Use `recover.heldout`, not `experiments/run_pass3.sh`.** The post-seal review found that the pass-2 acquisition code,
which `run_pass3.sh` still runs through `recover.pipeline`, ranks candidates by their recorded costs before those labels
are bought, and has no cost-weighted random control. `recover/learn/acquire.py` fixes both, and `recover/heldout.py`
runs the protocol around it. `run_pass3.sh` is kept only as a record. Details are in `experiments/protocol_changes.json`.

**Be clear on what this does.** The flight rows are not training examples. Training comes from agent replays, which cost
money per task. A bigger run gives a larger, independent test and narrower intervals. It may not improve the numbers, and
it does not address the finding that the controller matched a simple rule. Report whatever it shows.

### Before anything is spent

| Step | How |
|---|---|
| Get the code | `git pull` on `main`, then `./setup.sh` (Docker must be running) |
| Make the team decisions | Every value starting with `PENDING` in `experiments/heldout/preregistration.json`: primary metric, primary policy, primary contrast, spending cap, coordinator model, go/no-go and sample-size justification. Commit the filled-in file. |
| Add your key | `OPENAI_API_KEY` in `.env`. Never paste it in chat. |
| Spending cap | Set `RECOVER_BUDGET_USD` in `.env` to cover the preregistered cap plus the pilot. |

With the default 150 train and 150 final tasks, `plan` projects about **$26** (train $10.82, final $13.63, ablations
$1.80) and suggests a cap of $34. The flight database downloads automatically on the first run (59 MB, no key needed).

### Run it, in this order

Each part uses its own database, so nothing mixes with the earlier passes or with each other. The pilot must not share
the held-out database: `recover.heldout` reuses any train scenarios it finds there.

Run everything from the repo root, and set the three exports below in **every** terminal used for the pilot and the
held-out run. `PYTHONPATH` lets scripts find `recover`, which `setup.sh` no longer installs into `.venv` (agents' code
runs with that interpreter and could otherwise import the hidden checker). `RECOVER_TABLE_DIR` keeps the agent-visible
flight tables outside `data/`, away from the ledger. Keep the table folder the same for the whole run, because stored
scenarios point to it. Both are audit requirements ("evaluator separated from agent-visible tools"). If your `.venv` was
created before this change, run `.venv/bin/pip uninstall -y recover` once.

```bash
export PYTHONPATH="$PWD"
export RECOVER_TABLE_DIR="$HOME/recover_tables"
docker exec recover-pg createdb -U recover recover_pilot       # once
docker exec recover-pg createdb -U recover recover_heldout     # once
PG=postgresql+psycopg://recover:recover@localhost:5433

# 1. Headroom pilot on dev tasks only, hard-capped. The audit needs its output.
export RECOVER_DB_URL=$PG/recover_pilot
.venv/bin/python experiments/pilot_headroom.py plan --tasks 21              # no API calls: cost projection
.venv/bin/python experiments/pilot_headroom.py run --tasks 21 --max-usd 5
.venv/bin/python experiments/pilot_headroom.py analyze                     # writes experiments/pilot/

# 2. Held-out protocol.
export RECOVER_DB_URL=$PG/recover_heldout
H() { .venv/bin/python -m recover.heldout "$@"; }
H plan                          # no API calls: run counts and projected cost
H audit                         # every line must say PASS; exits 1 while anything blocks
H freeze --note "third pass"    # refuses unless the audit passes; writes experiments/heldout/manifest.json
H train --workers 6             # paid: train-side replay bank
H final --workers 6             # paid: final-side bank, deployment baselines, targeted ablations
H analyze                       # the one sealed analysis: results/, figures/, claims.csv
H status                        # progress at any time
```

Commit the pilot results and the filled-in preregistration before `audit`: it fails while any code file it tracks has
uncommitted changes, and `freeze` records the commit.

### Rules

- **If the audit fails, fix the cause, not the check.** Do not touch the final split to make it pass.
- **After `freeze`, change nothing.** Paid stages re-check the code fingerprint and the preregistration before every run,
  and refuse if either changed.
- **`analyze` runs once.** Do not delete `experiments/heldout/seal.json` to rerun it.
- **Report the preregistered primary contrast,** whatever it shows. If it fails, say so rather than switching metrics.
- **Changing `flight_team.json`** invalidates checkpoints, so planning and replays must be redone.

### When it finishes

1. Commit `experiments/heldout/` (manifest, results, figures, seal) under your own name.
2. Add a third-pass results section to `README.md`. Keep the second-pass results as they are, and report any null result
   plainly.
3. Update `report/report.tex` if the report will use these numbers.

This flow has been tested end to end offline with a stand-in team (`tests/test_heldout.py`), but never with real model
calls. Treat the pilot as the first real check before spending more.

## 14. SEM offline feasibility (ICML 2027 direction)

**What it is.** SEM (Selective Executable Memory) is the method direction chosen on 2026-12-13:
- A generator turns a conversation plus the public tool catalog into a typed DSL program: constraints, dependencies
  and abstention conditions.
- The program is compiled once. For every later event it answers VALID (no LLM call), BROKEN (repair) or ABSTAIN
  (re-validate).

This section runs the offline feasibility study that decides whether a paid test and training are worth it. Everything
here is free; nothing calls an API.

### Setup (once)

`setup.sh` installs everything and downloads the full database. To do it by hand without Docker (SEM needs no
PostgreSQL):

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r MetaAgent/requirements.txt && .venv/bin/pip install -e MetaAgent
.venv/bin/pip install numpy pandas scipy scikit-learn "sqlalchemy>=2" "psycopg[binary]" mcp matplotlib requests \
    pytest hypothesis
export PYTHONPATH="$PWD"
.venv/bin/python -c "from recover.data import travelplanner as tp; tp.download(); tp.download_database()"
```

Check the database: about 3.8M flights, 5,047 accommodations, 9,551 restaurants. `experiments/sem/env.json` records
the counts and the zip hash we used.

**Calendar data (optional, for the calendar check).** NATURAL PLAN is external and untrusted: keep it in its own
folder and only read it with `json.load`.

```bash
mkdir -p data/natural_plan_untrusted
curl -sSL -o data/natural_plan_untrusted/calendar_scheduling.json \
  https://raw.githubusercontent.com/google-deepmind/natural-plan/main/data/calendar_scheduling.json
```

### Run it, in this order

| Step | Command | Time | Writes |
|---|---|---|---|
| Tests | `.venv/bin/python -m pytest -q` | ~2 min | (181 pass) |
| 1. Certification power and validity (simulated) | `.venv/bin/python -m recover.sem.feasibility calibration` | ~10 s | `experiments/sem/calibration_feasibility.*` |
| 2. Simulated headroom grid | `.venv/bin/python -m recover.sem.feasibility headroom` | ~2 min | `experiments/sem/headroom_simulated.*` |
| 3. Calendar through the same DSL | `.venv/bin/python -m recover.sem.calendar check data/natural_plan_untrusted/calendar_scheduling.json` | ~1 min | `experiments/sem/calendar_parse.json` |
| 4. Score the local-model pilot | `.venv/bin/python -m recover.sem.pilot` | ~3 min | `experiments/sem/local_pilot_results.json` |
| 5. Break-even and budget | `.venv/bin/python -m recover.sem.feasibility costs` | seconds | `experiments/sem/costs_budget.json` |
| 6. Evaluate the pre-declared rule | `.venv/bin/python -m recover.sem.feasibility summary` | seconds | `experiments/sem/feasibility_summary.json` |

**Steps 2 and 4 need the database.** The first call builds `data/sem/tasks.json` (925 route tasks) from it. **The
tests need the query data:** without `tp.download()` the suite gives 1 failure (`test_app`) and 22 skips instead of
181 pass.

**Step 4 re-scores the committed local-model outputs** (`local_pilot_programs.json`, `local_pilot_extractions.json`).
To regenerate them ($0, Apple silicon, about an hour):

```bash
.venv/bin/pip install mlx-lm                                          # not in the requirements: optional
.venv/bin/python -m recover.sem.local_model bench                    # throughput; downloads a 1.7 GB model
.venv/bin/python -m recover.sem.local_model pilot --n 20 --n-train 20 --k 3
.venv/bin/python -m recover.sem.local_model extract
```

### Reading the results

Start with `experiments/sem/findings.txt`, then `feasibility_summary.json`. The rule that decides whether to run the
paid test (`experiments/sem/plan.txt`, section 8) was fixed before any result; deviations are listed in
`findings.txt`. On 2026-12-13 it said **do not run it**:
- (a) holds, with a caveat: real false-approval rates exceed the 5% target;
- (b) abstention headroom is not shown;
- (c) on real outputs nothing breaks even against always-retrieve.

`formulation.txt` has the corrected mathematics, and `prior_art.txt` the related work with evidence tags.

### Rules

- **No paid calls** without an explicit USD cap from the team. The verified model is gpt-6-luna, because gpt-4o-mini
  shuts down on 2027-01-14 (`model_choice.json`).
- **Keep the baseline freeze.** Do not edit the files hashed in `experiments/sem/frozen_baselines.json` when comparing
  against model outputs. If a change is unavoidable, add an amendment entry there.
- **Partitions are by route hash** (`recover/sem/headroom.py`). Never pick thresholds or variants on `final`.
- **Name the estimand.** The pooled ratio and the conversation-averaged risk differ under clustering, so every claim
  must say which one it certifies.

## 15. Pass 6 results and the paper

Pass 6 is finished, and its final requests must not be run again. These commands are free and make no API calls:

```bash
export PYTHONPATH="$PWD"
.venv/bin/python -m pytest -q tests/test_dyn*.py           # 84 tests, about 30 seconds
.venv/bin/python experiments/all_results/check_runs.py     # recomputes 48 published numbers from the saved runs
```

- **See every result:** open `experiments/all_results/results.html` in a browser.
- **Read the design and results:** `experiments/pass6/approach3_dynamic_schema.txt`, sections 12-14.
- **Build the paper** (needs LaTeX):
  ```bash
  cd report/paper
  latexmk -pdf main_revised.tex           # course version
  latexmk -pdf main_acl_submission.tex    # anonymous ACL version
  ```
