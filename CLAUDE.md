# CLAUDE.md: context for Claude Code in this repo

COMS6975 (Agentic Capability and Reliability, Fall 2026), team Ayush Verma, Arya Shidore, Sriya Rallabandi.
Read this first, then `HANDOFF.md` (state and open items), `README.md` (all results), `GETTING_STARTED.md`
(setup and commands).

## What the project is

A fixed MetaAgent team (Search → Planner → Verifier, gpt-4o-mini) plans trips from TravelPlanner data. Typed memory of
user requirements lives in PostgreSQL. When a booking changes, a coordinator picks the first recovery action. A
checkpoint-replay harness scores every action from the same saved state.

**Passes 1-6 are finished and must not be rerun or edited:**
- 2-3 are sealed;
- 4 is frozen;
- 5 is a paired comparison;
- 6 was frozen and scored once.

The outcome of passes 1-5: memory plus a pre-declared rule beats every deployable baseline, and learning added nothing over the
rule.

## Current state (2026-12-31): pass 6 done, paper updated

- **Pass 6** generates Approach 3's task schema from the data tables (`recover/dyn/`, design and results in
  `experiments/pass6/approach3_dynamic_schema.txt`). Agents use Claude Haiku 5.5 and Claude Opus 5.5 wrote the schema,
  so never compare its numbers with passes 1-5 (`gpt-4o-mini`).
- **Result:** valid first plans on new kinds of trip parts, 83/83 against 76/83 for the strengthened fixed team
  (+8.4 points [+3.6, +14.5]). No gain on known requests, new limits or recovery. Do not claim more than this.
- **The 251 final requests are spent.** Never rerun or tune on them.
- **Paper:** edit `report/paper/main_revised.tex` only. `main_acl_submission.tex` builds the anonymous version from it;
  `main_reviewed.tex` stays unchanged. The main text must fit in 8 pages.
- **All results:** `experiments/all_results/`. Team to-dos: `HANDOFF.md`, "Start here".

## Earlier state (2026-12-14): course final report; SEM shelved as future work

Ayush chose **Option B: no fine-tuning**. The ICML 2027 SEM paper is shelved. Its offline code stays as a feasibility
study and as the "vision" of the report.

The final report is framed as a memory-and-state layer for a multi-agent team:
- typed PostgreSQL memory;
- checkpointed team state;
- a Schema Agent that sets a *dynamic task schema*. The database tables are fixed; never claim that the database
  schema is dynamic.

`report.md` (repo root) is the source pack for writing the ACL-style paper. It is the one Markdown exception the user
asked for: every number in it is copied from `report/final_report.tex` or `experiments/`.

## Earlier direction (decided 2026-12-13): SEM, an ICML 2027 method paper

**Selective Executable Memory:**
- A generator reads the conversation and the public tool catalog.
- It emits a typed DSL program: constraints, dependencies and **abstention conditions**.
- The program is compiled once and reused on a stream of future events. For each event it says VALID (0 LLM calls),
  BROKEN (repair) or ABSTAIN (re-validate).
- The claimed contribution is *training* the generator by execution reward so that it writes abstention conditions,
  with conversation-level certified risk.

**Prior art already owns** in-program abstention (SEED), per-program thresholds (Snuba, PAJAMA), executable memory from
conversation ("User as Code"), and certain answers (El-Yaniv & Wiener CSS). See `experiments/sem/prior_art.txt`.

**Status: offline feasibility is done. The pre-declared rule says do NOT run the paid test yet.**
- Read `experiments/sem/findings.txt` and `experiments/sem/feasibility_summary.json`.
- Short version:
  - on real local-model outputs, no deployable system beats always-retrieve, and the gap to a correct program is a
    generator-competence gap;
  - abstention headroom is "not shown";
  - real program false-approval rates are mostly above the 5% target.
- An independent ICML-style review scored it 2/10 (not ICML-ready); see HANDOFF.md, "ICML readiness".
- The team must decide the next step (see HANDOFF.md, "SEM: decisions pending").

## Hard rules

Set by Ayush on 2026-12-13 for the SEM work. Check with the team before relaxing them.


- **Money:**
  - No paid API call without an explicit USD cap from the user in the current conversation.
  - Total future budget is $25; the first paid SEM test was proposed at ≤ $3 and is NOT approved.
  - Every call goes through the ledger (`recover/ledger.py`, `RECOVER_BUDGET_USD`).
- **Models:** gpt-4o-mini shuts down 2027-01-14. The verified replacement is gpt-6-luna ($0.10 / $0.50 per 1M
  tokens; `experiments/sem/model_choice.json`). Re-verify status and price before any run.
- **Keys:** never create or commit a `.env` with real keys, and never paste keys in chat.
- **Frozen and sealed artifacts:**
  - Never edit `experiments/final_seal.json`, `experiments/heldout/*`, `experiments/pass4/*`, `experiments/pass5/*`,
    the frozen pass-2/3/4 code listed in `recover/freeze.py`, `recover/heldout.py` or `recover/multi/run.py`, or the
    report sources, unless the user asks.
  - SEM's baseline definitions are hashed in `experiments/sem/frozen_baselines.json`: `recover/sem/errors.py`,
    `systems.py`, `dsl.py`, `checker.py`, `domain.py`, `events.py` and `calibrate.py`. Editing them invalidates
    comparisons with model outputs; record an amendment there if a change is unavoidable.
- **Splits:** the pass-1 held-out split is burned; the pass-2 and pass-3 final splits are spent. SEM's partitions are
  by route hash (`recover/sem/headroom.py`). Never tune on `final`.
- **Agent safety:** `recover` is deliberately NOT installed into `.venv`, so agent code cannot import the checker.
  Always run with `export PYTHONPATH="$PWD"`.
- **Commits:** only when asked; branch first if on `main`.
- **Outputs:** new results go to `experiments/sem/` as JSON, CSV or TXT. No new Markdown reports beyond these docs and
  `report.md` (the user's exception, 2026-12-14).
- **Reporting:** honest, with evidence tags and intervals. Respect pre-declared kill or go rules: the third pass ran
  despite a NO-GO pilot, and that is a known regret.

## How to run (all free)

```bash
./setup.sh                                   # needs Docker running; or follow GETTING_STARTED.md section 14 by hand
export PYTHONPATH="$PWD"
.venv/bin/python -m pytest -q                # 181 offline tests, a few minutes, no API calls
# SEM offline feasibility (needs the full TravelPlanner database: setup.sh downloads it)
.venv/bin/python -m recover.sem.feasibility calibration     # certification power/validity simulation (~10 s)
.venv/bin/python -m recover.sem.feasibility headroom        # simulated headroom grid, 5 error settings (~2 min)
.venv/bin/python -m recover.sem.calendar check data/natural_plan_untrusted/calendar_scheduling.json
.venv/bin/python -m recover.sem.pilot                       # re-scores the committed local-model pilot outputs
.venv/bin/python -m recover.sem.feasibility costs           # break-even + budget
.venv/bin/python -m recover.sem.feasibility summary         # evaluates the pre-declared rule
# optional, Apple silicon only, $0 but slow (~1 h): regenerate the pilot with a local model
.venv/bin/pip install mlx-lm
.venv/bin/python -m recover.sem.local_model bench
.venv/bin/python -m recover.sem.local_model pilot --n 20 --n-train 20 --k 3
.venv/bin/python -m recover.sem.local_model extract
```

The NATURAL PLAN file is untrusted data, downloaded into `data/natural_plan_untrusted/` (see GETTING_STARTED.md
section 14). Read it only with `json.load`.

## Code map

- **Passes 1-3:** `recover/{runtime,memory,learn,eval,tasks,tools,data}`, `recover/heldout.py`.
- **Passes 4-5:** `recover/multi/*`.
- **Pass 6:** `recover/dyn/*`; tests in `tests/test_dyn*.py`.
- **SEM:** `recover/sem/`. Start with its `__init__.py` docstring.
  - `dsl.py`: restricted JSON DSL with an allowlisted Kleene interpreter; never eval/exec model output.
  - `catalog.py`, `domain.py`: open-requirement travel generator and gold program.
  - `checker.py`: independent checker and oracle.
  - `events.py`: event sampler.
  - `solver.py`: program-side re-solve.
  - `errors.py`: frozen error model and B5 expander.
  - `systems.py`: baselines B1-B10.
  - `calibrate.py`: clustered linearized LTT.
  - `costmodel.py`, `headroom.py`, `pilot.py`, `local_model.py`, `calendar.py`, `feasibility.py`: runs and outputs.
- **Tests:** `tests/` (`test_sem_*` for SEM) and `MetaAgent/tests/`.
