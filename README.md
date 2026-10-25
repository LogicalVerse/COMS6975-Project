# Learning What to Remember and When to Intervene in Multi-Agent Systems

COMS6975 (Agentic Capability and Reliability, Fall 2026) — Ayush Verma, Arya Shidore, Sriya Rallabandi.

**Research question:** at equal acquisition cost, can targeted (decision-aware) replay learn compact memory and
recovery policies more efficiently than passive collection, random replay, or uncertainty sampling?

**Status (2026-10-25):** first pass complete. Every component is implemented and tested, the full study has
run on 80 + 80 TravelPlanner-derived tasks with `gpt-4o-mini`, and results are in
`experiments/results_first_pass.{json,log}`. Spend: **$9.37** recorded by the ledger (about $1 of earlier
setup tests was not recorded). See [Results](#results-first-pass) and [Things to be done](#things-to-be-done).

---

## Contents
- [Quick start](#quick-start)
- [Running the study](#running-the-study)
- [Repository layout](#repository-layout)
- [How it works](#how-it-works)
- [What we did](#what-we-did)
- [Results (first pass)](#results-first-pass)
- [Assumptions](#assumptions)
- [Things to be done](#things-to-be-done)
- [Important information](#important-information)
- [Troubleshooting](#troubleshooting)

---

## Quick start

Requirements: Python 3.10+, Docker (for PostgreSQL), an OpenAI API key.

```bash
python3.11 -m venv .venv
.venv/bin/pip install -r MetaAgent/requirements.txt pytest
.venv/bin/pip install -e MetaAgent -e .          # MetaAgent + our `recover` package, importable anywhere
cp .env.example .env                              # then fill in OPENAI_API_KEY (never commit .env)
docker compose up -d                              # PostgreSQL 16 on localhost:5433
.venv/bin/python -m pytest                        # 24 offline tests, no API calls, ~20 s
```

`.env` keys:

| Key | Purpose |
|---|---|
| `OPENAI_API_KEY` | Required for real runs. |
| `METAAGENT_MODEL` | Worker / encoder / coordinator model. Default and tested: `gpt-4o-mini`. |
| `RECOVER_DB_URL` | `postgresql+psycopg://recover:recover@localhost:5433/recover`. Omit to use SQLite in `data/`. |
| `RECOVER_BUDGET_USD` | Hard spending cap across all recorded calls (default 15). Calls are refused once reached. |
| `OPENAI_BASE_URL` | Optional: any OpenAI-compatible endpoint (vLLM on university GPUs, OpenRouter, ...). |

## Running the study

Full pipeline (resumable; finished work is detected in the database and skipped):

```bash
./experiments/run_all.sh                         # ~2.5 h wall time, ~$9 with gpt-4o-mini, WORKERS=12 by default
.venv/bin/python -m recover.pipeline analyze     # ~25 min CPU, no API cost -> data/results/report.json + log
.venv/bin/python -m recover.pipeline status      # spend by purpose and progress counts
```

Individual stages (all take `--split train|heldout`, `--limit N` pairs, `--workers W`):

| Stage | What it does | Cost (first pass) |
|---|---|---|
| `data` | Download TravelPlanner, build route-grouped splits, generate paired scenarios | free |
| `initial` | Team plans each history from scratch; saves final + mid-run checkpoints | $0.65 |
| `encode` | Encoder v1 turns session messages into memory records | $0.08 |
| `changes` | Change events + compact working state at each change | free |
| `bank` | Replays every action x 2 replicates from each checkpoint | $5.90 |
| `baselines` | Held-out: existing-team runs, full-history and living-spec coordinators | $0.92 |
| `fidelity` | Restores 12 mid-run checkpoints twice and compares with the originals | $0.03 |
| `memory2` | Post-hoc encoder v2 + gold-memory diagnostic working states | $0.09 |
| `ablations` | Summarized / role-scoped worker context, single agent, gpt-4o slice | $1.71 |
| `analyze` | Gates, acquisition comparison, held-out evaluation, audits, statistics | free |

Small smoke test before spending anything: `--limit 2` on `initial`/`encode`/`changes`/`bank` costs a few cents.
Offline end-to-end test of the whole pipeline with a scripted LLM: `pytest tests/test_pipeline_e2e.py`.

Inspect a team or watch it run (from `MetaAgent/`):

```bash
cd MetaAgent
../.venv/bin/python cli.py show ../recover/runtime/flight_team.json        # states, transitions, Mermaid diagram
../.venv/bin/python cli.py run examples/travel/flight_team.json "..." --mock   # walk an FSM offline
```

MCP server over the memory store: `.venv/bin/python -m recover.memory.mcp_server` (stdio).

## Repository layout

```
MetaAgent/                 vendored SaFo-Lab/MetaAgent @597469f with our fixes (see MetaAgent/UPSTREAM.md)
recover/
  config.py                every frozen study parameter (model, H, lambda, budgets, seeds, ...)
  ledger.py                cost ledger + hard spending cap (hooks into MetaAgent's LLM class)
  pipeline.py              CLI stages listed above
  analysis.py              gates, acquisition curves, held-out comparison, audits, ablation comparison
  data/travelplanner.py    TravelPlanner -> per-task outbound flight tables, route-grouped splits
  tasks/                   hidden traveler spec, scenario + change generator, oracle solver, checker
  runtime/                 checkpointable MetaAgent runner, recovery actions, team specs (JSON)
  tools/flights.py         user-visible tools the agents call (show_flights, check_plan)
  memory/                  PostgreSQL store, encoder (v1, v2, gold), compact predicates, MCP server
  learn/                   replay bank, tree ensemble, flat + Mealy controllers, acquisition strategies
  eval/                    lookup evaluation, clustered bootstrap, LLM coordinator baselines
tests/                     offline tests (scripted LLM, SQLite)
experiments/               run_all.sh, freeze manifest, first-pass results
docker-compose.yml         local PostgreSQL
data/                      (git-ignored) downloads, flight tables, ledger, results
```

## How it works

1. **Tasks.** Each TravelPlanner query ships its own flight options. We take the first outbound leg (same-day
   flights, at least 4 options). Each task becomes a *pair* of two-traveler, two-session histories that differ in
   exactly one statement:
   - `deadline` pair: A's arrival deadline is mandatory vs flexible ("ideally 09:00, anything before 12:00 works");
   - `budget` pair: A's budget is strict vs can stretch to a higher limit;
   - `companion` pair (control): B must vs prefers to fly with A.
   A hidden spec, an oracle solver and a deterministic checker score plans. Workers never see them.
2. **Team.** A fixed MetaAgent FSM team (`recover/runtime/flight_team.json`): Search (code) -> Planner -> Verifier
   (code) -> submit. `CheckpointableMAS` runs MetaAgent's FSM as a loop so every agent's message history and the
   next state can be snapshotted to JSON and restored into a fresh team.
3. **Memory.** The encoder turns each session's messages into typed records (subject, speaker, kind, value,
   strength, limit) with pointers to the original statements. At a change, a fixed library of 22 observable
   yes/no predicates is computed from records + plan + change notice: the *compact working state*.
4. **Changes and actions.** After the initial plan, each history gets up to two changes: a probe of its
   distinguishing fact (flight delay / per-passenger fee / A's new deadline) and either a cancellation of A's
   flight or a harmless update to a flight nobody is on. The coordinator picks the *first* action:
   - `continue`: keep the plan (no LLM calls);
   - `retrieve_validate`: retrieve the affected travelers' original statements, Verifier re-checks the plan;
   - `revise_validate`: same retrieval, Search lists fresh candidates, Planner re-plans, Verifier checks.
   The fixed FSM then continues for at most H = 6 transitions.
5. **Replay bank.** From every checkpoint we execute every action twice (plus the `existing_team` baseline) and
   score each outcome with the hidden checker. Loss: `J = 1 - success + 0.25 * cost / median_initial_cost`.
6. **Learning.** A bootstrap ensemble of 10 depth-4 regression trees predicts J(predicates, action).
   - *flat* controller: argmin over predicted J using all predicates;
   - *flat_k*: same, restricted to the 4 most important predicates;
   - *Mealy* controller: abstract states from at most 4 predicates; a state is split only if it lowers the
     shared-action penalty G(z) = min_a mean J(h, a) - mean min_a J(h, a).
7. **Acquisition.** Strategies buy (context, action, replicate) labels from the training bank at equal cost:
   `passive` (random behaviour policy, one action per context), `random`, `uncertainty` (ensemble spread per
   cost), `decision` (expected reduction in posterior decision regret per cost, from hypothetical outcomes and
   cheap refits, 10% exploration). All start from the same 12 seed labels; 5 seeds.
8. **Evaluation.** A controller only chooses the first action, so its held-out outcome is the recorded outcome
   of that action (replicate 2; replicate 1 is used only to pick the empirical oracle). Baselines: always-X
   rules, empirical oracle, full-history LLM coordinator, living-spec coordinator, existing team. Differences
   use 95% bootstrap intervals clustered by source task.

## What we did

1. **Set up MetaAgent** and fixed what blocked it: forced Azure, hardcoded gpt-4o, fragile `<STATE_TRANS>`
   parsing (now tolerant, with the valid transitions listed at every step), code blocks mangled ("python"
   deleted, truncated at tags), prompts duplicated on reuse, logs tied to the working directory, leaked keys
   removed. Full list in `MetaAgent/UPSTREAM.md`.
2. **Built the `recover` package**: data adapter, scenario/change generator, oracle + checker, checkpointable
   runner, recovery actions, PostgreSQL store, encoder, predicates, MCP server, learners, acquisition, evaluation,
   cost ledger with hard cap, resumable pipeline, offline tests.
3. **Pilot** on 4 train pairs (train data only) and fixed the team before freezing:
   - prompts now state the table schema, that code blocks run in fresh processes, and exact helper calls;
   - one shared rule for reading hard vs soft requirements in all three agents;
   - `revise_validate` enters at Search (the Planner, without tools, was inventing flight numbers);
   - the Planner may only use flights from the latest search; the Verifier can send the plan back to Search;
   - generator fixes (B's budget never affected by A's fee probe; infeasible changes dropped).
   Recorded in `experiments/manifest_freeze1.json` (config hash `de7028f680bd`, team hash `81f887a11b43`).
4. **Full run**: 320 histories, 564 change points, 3,120 bank replays, 737 coordinator decisions, 12 fidelity
   checks, then audits, diagnostics and ablations.
5. **Post-hoc changes made after seeing held-out results** (reported as such):
   - encoder v2 (clearer strength rules + consistency normalization); the pre-registered v1 stays primary;
   - fitted controllers now use a canonical label order (bug fix: results had depended on purchase order).

## Results (first pass)

Held-out: 289 change points from 80 tasks. J is lower-is-better. Full numbers in `experiments/results_first_pass.log`.

| Claim | Verdict | Evidence |
|---|---|---|
| Checkpoints restore faithfully | Supported | 12/12 restored runs valid; 96% same plan as original; replicates agree 95% |
| Workers are competent | Supported | 317/320 initial plans valid (99%) |
| Action choice matters (headroom) | Supported | oracle J 0.191 vs best fixed action 0.437; gap 0.245 [0.21, 0.29] |
| **Decision-aware > random acquisition (primary)** | **Partly** | v1: better at 5% budget (-0.055 [-0.075, -0.037]) and 50%, slightly worse at 75%; mean over budgets 0.317 vs 0.329. Gold memory: better at every budget up to 50% (-0.11 to -0.03) |
| Learned controller > practical baselines | Mostly | beats fixed rules (-0.12), existing team (-0.13), living spec (-0.039 [-0.069, -0.012]) |
| ... > full-history LLM coordinator | No (tie) | -0.006 [-0.035, +0.022] with v1; better only with gold memory (-0.035 [-0.065, -0.003]) |
| Compact memory suffices | Supported | 4 predicates (J 0.307) match all 15 used (0.316) |
| Mealy controller > flat predictor | Not supported | worse with every memory source (0.340 vs 0.316) |
| Encoder preserves distinctions | Not supported | v1 accuracy: A's budget strength 45%, deadline strength 61% (v2: 85% / 81%, but companion 45%) |
| Multi-agent team > single agent | Weakly | initial plans 100% vs 83% (n=24); revise recovery 90% vs 71% (n=31, CI touches 0) |
| Retrieval compensates for compressed context | Partly | summarized context: retrieve_validate 88% -> 76% (-12 pts [-19, -5]); role-scoped: no loss |

Other findings:
- The learned controller rarely intervenes unnecessarily (3% vs 44% for the full-history coordinator) and costs
  half as much, but succeeds less often (81% vs 93%): it misses invalidations because the encoder misreads strengths.
- `retrieve_validate` is almost never the best action; the decision is effectively continue vs revise.
- Nearly all recovery failures are runs that hit H = 6 transitions or stall (Planner/Verifier loops), not wrong plans.
- gpt-4o workers (n = 17): retrieve_validate 100% vs 82% success, at 14-18x the cost.
- Bootstrap intervals resample tasks only; seed-to-seed variation of a controller's J is about 0.01-0.04.

## Assumptions

Data and tasks
- Only the first outbound leg of each TravelPlanner query; same-day flights; at least 4 options; overnight
  arrivals dropped. This is a *flight-planning adaptation derived from TravelPlanner*, not TravelPlanner results.
- Our own splits: route-grouped hash split of the train + validation + test queries, at most one task per route.
- TravelPlanner's flight options are used as given and frozen; changes write new table versions.

Scenarios
- Template-generated messages, two travelers, two sessions, paired histories differing in one statement.
- Only traveler A's attributes are probed; B's budget sits above A's stretch limit so probes never affect B.
- Change notices arrive in structured form (airline feed / requirement form); changes that leave no feasible
  plan are dropped. About 30% of A's deadline statements are relayed by B (speaker differs from subject).

Outcome, cost, actions
- Success = every hard constraint satisfied (assigned an existing flight, budget, deadline, must-fly-with).
  Choosing the cheapest option is instructed but not scored. Not finishing within H = 6 transitions fails.
- Pre-declared rule: if the existing workflow had fewer than 5 pilot successes, use constraint satisfaction.
  It had 9/11, so the primary outcome is full success.
- Cost = USD from token counts at recalled list prices (gpt-4o-mini $0.15 / $0.60 per 1M in / out),
  normalized by the median initial-run cost. lambda = 0.25. Zero-token labels cost 5% of a median replay.
- The coordinator chooses only the first action; the fixed team continues. All models are frozen (no
  fine-tuning); gpt-4o-mini at temperature 0.2; encoder and coordinators at temperature 0.

Learning and evaluation
- A fixed, hand-designed library of 22 predicates is the candidate memory; memory budget 4 predicates.
- Lookup evaluation is valid because the continuation after the first action is fixed.
- Replicate 1 selects the oracle action, replicate 2 is reported. Acquisition is simulated over the
  precomputed bank; actual bank cost is reported separately from simulated acquisition cost.
- No dev split: hyperparameters were declared before the pilot rather than tuned.

## Things to be done

Highest value first:
1. **Fix the encoder.** It is the main bottleneck (gold memory improves both the controller and the acquisition
   result). Options: structured-output / JSON-schema extraction, per-traveler extraction, a verification pass,
   or a stronger model for the encoder only. Re-run `memory2` + `analyze` (encoder changes need no new replays).
2. **Reduce unfinished recoveries:** raise H or stop Planner/Verifier loops (e.g. Verifier must state which
   requirement failed; Planner must re-search after two rejections). Needs new replays (~$6 for both banks).
3. **Improve the Mealy controller** (lookahead / pairwise splits, tuned min_gain) or report it as a negative result.
4. **Statistics:** more acquisition seeds; include model-fitting variance in the intervals; a dev split for
   the controller hyperparameters.
5. **Realism:** an externally authored change set (e.g. MemoryArena group travel) alongside our generated one;
   more than two travelers / sessions; free-form (non-template) messages.
6. **Optional arms:** the `clarify` action with a simulated user; a fine-tuned or few-shot LLM coordinator
   trained on the replay bank; an open-weight worker model via vLLM on university GPUs.
7. **Write-up:** related-work comparison (Gated-Memory Routing, Dependency-Guided Rollback Repair, Zero-Replay
   Debugging, state abstraction / value of information) and the report.

## Important information

- **Never commit `.env`** or paste API keys in chat. Rotate the course key if it was ever shared in plain text.
- **Budget:** every LLM call goes through `recover/ledger.py`; `data/ledger.jsonl` is the source of truth for
  spend. Raise `RECOVER_BUDGET_USD` deliberately. Develop with `--limit 2`, mock mode, or the offline tests.
- **Checkpoints are tied to the team spec.** Editing `recover/runtime/flight_team.json` changes the team hash:
  old snapshots refuse to restore and new replays are stored under new keys, so initial runs must be redone.
- **Frozen decisions** live in `recover/config.py` and `experiments/manifest_freeze1.json`. Record any change and
  label results produced after looking at held-out data as post-hoc.
- **Do not claim** a first multi-user memory system, a guaranteed gain over full-history context, official
  TravelPlanner scores, or generality beyond this flight setting.
- Use `gpt-4o` only for small slices: it costs about 15x more per run than `gpt-4o-mini`.
- The agents' code runs unsandboxed on your machine (subprocess); it only needs to read the flight CSVs.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `CERTIFICATE_VERIFY_FAILED` on download (python.org Python on macOS) | already handled with `requests`; or run `Install Certificates.command` |
| `Cannot connect to the Docker daemon` | start Docker Desktop, then `docker compose up -d` |
| `BudgetExceeded` | spend reached `RECOVER_BUDGET_USD`; check `pipeline status` before raising it |
| `Snapshot was taken with a different team specification` | the team JSON changed; re-run the `initial` stage |
| Agents stall at a handoff | use `gpt-4o-mini` or stronger; inspect `trace` in `replay_results` or `runs.snapshot` |
| Tests touch the real database | they set their own temporary SQLite DB in `tests/conftest.py`; run `pytest` from the repo root |
