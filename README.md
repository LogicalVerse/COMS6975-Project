# Learning What to Remember and When to Intervene in Multi-Agent Systems

COMS6975 (Agentic Capability and Reliability, Fall 2026) — Ayush Verma, Arya Shidore, Sriya Rallabandi.

**Research question:** at equal acquisition cost, can targeted (decision-aware) replay learn compact memory and
recovery policies more efficiently than passive collection, random replay, or uncertainty sampling?

**Status (2026-12-31): pass 6 is complete.** Approach 3 now generates its *task schema* from the data tables instead of
using a hand-written menu. On kinds of requests nobody planned for (attractions, driving), it gave valid first plans
for 83 of 83 requests, against 76 of 83 for a strengthened fixed team (+8.4 points [+3.6, +14.5]). It showed no gain on
familiar requests or new limits. The final set was scored once and is spent. See
[Generated task schema (pass 6)](#5-generated-task-schema-pass-6). Teammates: start with `HANDOFF.md`.

- **All results in one place:** `experiments/all_results/` (open `results.html` first; individual runs are in `runs/`).
- **Paper:** `report/paper/main_revised.pdf` (course version) and `report/paper/main_acl_submission.pdf` (anonymous ACL
  version).

**Status (2026-12-13): SEM** (shelved as future work on 2026-12-14)**.**
- **The direction.** The team chose Selective Executable Memory (SEM) as an ICML 2027 method direction. A generator
  writes typed DSL programs with abstention conditions; each program is compiled once and returns VALID, BROKEN or
  ABSTAIN for each later event.
- **What was done.** The offline feasibility study is done ($0, no training).
- **Outcome.** The pre-declared rule says **do not run the paid test yet**:
  - headroom for learned abstention is not shown;
  - on real local-model outputs nothing breaks even against always-retrieve;
  - real program false-approval rates are mostly above the 5% target.
- **Independent ICML-style review:** 2/10, strong reject; not at ICML level yet. See `HANDOFF.md`, "ICML readiness".
- **More detail:** [SEM offline feasibility](#4-sem-offline-feasibility-2026-12-13), `experiments/sem/findings.txt`,
  and `HANDOFF.md`. Claude Code users: `CLAUDE.md` holds the shared context.

**Status (2026-11-26):** two more passes extend the study beyond flights.
- **Pass 4:** restaurants only, and flight + hotel + restaurant trips, on fresh TravelPlanner routes and cities.
- **Pass 5:** a new **Schema Agent**, which reads each request and builds its booking schema, against a fixed-schema
  team, over 7 request types.

Memory plus the selective coordinator beat the original team in every domain. The Schema Agent raised valid initial
plans from 82.4% to 94.3% (+11.9 points [+6.7, +17.6]). See [Three approaches compared](#three-approaches-compared),
`experiments/pass4/`, `experiments/pass5/` and the new report `report/report_extended.pdf`. Passes 4-5 cost $30.94.

**Earlier status (2026-11-16):** the third pass is complete and sealed. It tested on 150 unseen tasks from the 3.8M-row flight
database. **Its primary result is not supported:** decision-aware minus random was -0.0010 [-0.0108, +0.0088] in J.
The pre-declared dependency rule beat every learned and LLM coordinator. See
[Third pass: held-out test](#third-pass-held-out-test). The third pass cost $14.00 on a new key.

**Earlier status (2026-11-06):** the second pass is complete and its final analysis is sealed (2026-11-04). A post-seal
review (below) found that its primary acquisition result is confounded. Recorded spend: **$21.43** at the seal and
$21.62 by 2026-11-06 after live-demo checks (about $1 of early setup tests was not recorded).

## Three approaches compared

**What each approach is.** All three use the same agents, memory, replay and pre-declared rule coordinator, on unseen
TravelPlanner data. They differ in what requests they handle and how the request is understood:

**Approach 3 has a newer version.** This section describes pass 5, where we wrote the Schema Agent's menu by hand. In
pass 6 the menu is generated from the data. Pass 6 used a different model, so its numbers are not in these tables. See
[Generated task schema (pass 6)](#5-generated-task-schema-pass-6).

| | 1. Flights only | 2. Fixed multi-part teams | 3. Schema Agent |
|---|---|---|---|
| Passes | 2, 3 (sealed) | 4 (frozen before testing) | 5 (paired comparison, not frozen) |
| Requests | one flight per traveler | restaurants only; or flight + hotel + dinner | any mix of flight, hotel, dinner (7 types) |
| How the request is understood | implicit, one shape | implicit, one team per shape | a Schema Agent writes the parts and fields, and the team, tools and memory are generated from it |
| Code | `recover/runtime`, `recover/heldout.py` | `recover/multi/{dinner,trip,run,learn}.py` | `recover/multi/{general,general_run}.py` |

**Our system in each approach, on unseen data.**
- A1 uses pass 3, with pass 2 in parentheses.
- A2 shows trips ; restaurants.
- A3 shows all 7 types ; the flight + hotel subset.
- "n/r" means pass 3's raw data is not on this machine, so the metric was not recomputed.

| Metric | A1: flights only | A2: fixed multi-part teams | A3: Schema Agent |
|---|---|---|---|
| Test size (tasks / changes) | 150 / 538 (69 / 251) | 99 / 497 ; 59 / 327 | 210 / 332 ; 30 / 49 |
| Valid initial plan | n/r (99.3%) | 94.0% ; 99.2% | 94.3% ; 100% |
| Recovery success | 96.7% (96.1%) | 95.1% ; 99.9% | 93.2% ; 98.0% |
| Decision accuracy | n/r (probes 100% / 0%) | 94.6% ; 92.0% | 92.8% ; 95.9% |
| Intervention accuracy | n/r (0.2% unneeded) | 100% ; 100% | 99.1% ; 98.0% |
| Recovery loss J | 0.212 (0.207) | 0.149 ; 0.171 | 0.195 ; 0.139 |
| Recovery cost per change | $0.0011 | $0.0009 ; $0.0010 | $0.0008 ; $0.0008 |
| End-to-end success | n/r | 89.3% ; 99.0% | 88.7% ; 98.3% |
| Setup cost per request | (median plan $0.0016) | $0.0027 ; $0.0018 | $0.0020 ; $0.0019 |
| Main comparison | J −0.192 vs original team | J −0.277 ; −0.273 vs original team | valid +11.9 pts vs fixed schema |
| vs full-history LLM (J) | −0.067 | −0.123 ; −0.117 | not run |
| LLM spend | $14.00 ($21.62) | $13.36 ; $7.61 | $9.97 |

**Approach 3 in detail (210 requests per system, Schema Agent v2 vs fixed schema):**

| Metric | Fixed schema | Schema Agent | Difference [95%] |
|---|---|---|---|
| Valid initial plan | 82.4% | **94.3%** | +11.9 pts [+6.7, +17.6] |
| Missed a requested part | 14.8% | **4.3%** | −10.5 pts [−15.7, −5.7] |
| End-to-end success | 77.4% | **88.7%** | +11.3 pts [+6.2, +17.1] |
| Recovery loss J (same rule) | 0.228 | **0.195** | −0.030 [−0.059, −0.004] |
| Recovery success / decision accuracy | 93.2% / 92.8% | 93.2% / 92.8% | no difference |
| Setup cost / median planning time | $0.0023 / 20.0 s | **$0.0020** / 18.3 s | −13% / same |

**Approach 3 by request type** (valid plan, fixed → schema):
- **Large gains:** hotel + dinner 43% → **100%**; hotel only 73% → **90%**; flight + hotel 93% → **100%**;
  flight + hotel + dinner 93% → 97%.
- **Ties:** flight only, dinner only, flight + dinner.
- **One weakness:** hotel-only recovery, where loss J is 0.242 for fixed against 0.410 for schema. The schema
  Planner often recomputed the hotel cost without splitting it and stalled. This is a model error, kept as is.

**What this shows:**
1. **Memory with a selective coordinator carries over** to new domains: 93-99.9% recovery success and 92-95% decision
   accuracy.
2. **Fixed teams work well for one request shape each.** One generic fixed schema handles unusual mixes poorly.
3. **The Schema Agent lets a single system serve every request shape.** It matches the dedicated trip team's validity
   (94.3% vs 94.0%) and end-to-end success (88.7% vs 89.3%) for $0.0001 per request.

**What learning added:**
- **The learned coordinator** trailed the pre-declared rule in passes 3-4.
- **Decision-aware replay selection** tied or lost against cost-weighted random in pass 4. It beat plain random only
  by buying cheaper labels, which matches pass 3.

**Scale.**
- **Passes 4-5:** 1,268 histories, 2,601 change points, 13,829 replays, 80,894 LLM calls.
- **Tests:** 129 offline tests pass.
- **Recorded spend for the whole project:** about **$66.56**.

**Full details:**
- [experiments/pass4/README.md](experiments/pass4/README.md) and [REPORT.md](experiments/pass4/REPORT.md)
- [experiments/pass5/README.md](experiments/pass5/README.md) and [REPORT.md](experiments/pass5/REPORT.md)
- [report/report_extended.pdf](report/report_extended.pdf)

**To rerun:** `python -m recover.multi.run` (pass 4) and `python -m recover.multi.general_run` (pass 5), with
`PYTHONPATH=$PWD`.

## Every test we ran

Every experiment and check in the project, grouped by the three approaches above, plus the offline code tests.
- **Sealed:** the test split was scored once, after the code was frozen.
- **Intervals:** 95% bootstrap intervals.
- **J:** recovery loss, failure plus a cost penalty. Lower is better.

### 1. Flights only (passes 1-3)

One flight per traveler, two travelers, on TravelPlanner flight data.

| Test | Size | What it checked | Result | Where |
|---|---|---|---|---|
| **First pass** (2026-10-24) | 80 train + 80 held-out tasks, 5 seeds | Does decision-aware replay selection beat random? Does the learned coordinator beat the baselines? | Primary only partly supported. Learned flat J 0.316 tied the full-history LLM (0.321). The held-out tasks were seen before changes were made, so they are burned. | `experiments/results_first_pass.*` |
| First-pass ablations | 17-41 cases each | Summarized context, role-scoped context, a single agent, and `gpt-4o` in place of `gpt-4o-mini` | Summarized context lost 12 points of success on retrieve [−19, −5]. The single agent made a valid first plan on 83% of 24 histories, against 100% for the team. `gpt-4o` cost about 14x more. Not rerun. | `experiments/figures/fig10_ablations.png` |
| **Second pass, sealed** (2026-11-04) | 69 unseen tasks, 251 change points, 20 seeds | The same questions, with a written plan, a fixed encoder and two-way intervals | Primary supported: −0.0163 [−0.0200, −0.0124], later found confounded (see the next row). Learned flat J 0.207 against 0.453 for the existing team, at 57% lower recovery cost. | [Final results](#final-results) |
| Live app on free-form prompts (2026-11-04) | 30 prompts written by us, 48 change points | Does the full pipeline work on wording unlike our templates? | 29/30 prompts understood, 27/30 valid first plans, 48/48 updates read. J 0.177 against 0.434 for the existing team. The lead over the full-history LLM is not clear: −0.037 [−0.117, +0.059]. | [Live comparison](#live-comparison) |
| Post-seal review (2026-11-06) | Reanalysis of pass 2, no new LLM runs | Does the sealed acquisition gain hold up? | Confounded: decision-aware bought 2.8x random's labels, and uncertainty sampling captured 84% of the gain. A five-predicate rule matched the learned controller on all 251 change points. | [Summary after review](#class-project-summary-after-review-2026-11-06) |
| Corrected acquisition on a stand-in team (Ayush) | Scripted team in place of every LLM role, 10 seeds, no API calls | Does the equal-cost acquisition method run end to end, with its controls? | It runs. These are development curves, not evidence about LLM agents. | `experiments/acquisition/standin_dev_results.json` |
| Hard-cases headroom check | 480 simulated cases, no API calls | On paper, can learning beat a hand-written rule on harder cases (hedged wording, changed requirements, three-traveler links, no valid plan left), with `clarify` and `escalate` actions? | No: learned J 0.186 against 0.160 for the hand rule. The outcomes are simulated, so this is not evidence, and no real run followed. | `experiments/hard_cases_headroom.json`, `experiments/PLAN_hard_cases.md` |
| Midterm reruns (Sriya, 2026-11-10) | Live app and harness, a few trips | Firm vs flexible deadline, one trip end to end through the harness, caching, refusals, cancellations, must-fly-together, three travelers | The firm trip rebooks and the flexible trip continues at $0. All six extra live-app behaviours were as documented. Three travelers worked on the retest, so it now stands at 1 success and 1 failure. | `midterm.md` |
| Third-pass capped pilot | $1.63 | Is there enough headroom for learning to beat the rule? | NO-GO: +0.029 [+0.016, +0.046] against a required lower bound of 0.05. The team ran the third pass anyway. | `experiments/pilot/` |
| **Third pass, sealed** (2026-11-16) | 150 + 150 unseen tasks on new database routes, 538 change points | Decision-aware vs random at equal acquisition cost | Primary not supported: −0.0010 [−0.0108, +0.0088]. The pre-declared dependency rule was the best deployable system: J 0.212 against 0.403 for the existing team (−0.192 [−0.223, −0.163]). Learned flat was +0.080 J worse than the rule. | [Third pass](#third-pass-held-out-test), `experiments/heldout/results/` |
| Third-pass ablations | 28-69 cases each | Summarized context, role-scoped context, a single agent | None conclusive. Summarized context matched the full context at 52-59% of the tokens. | [Ablations](#ablations-fidelity-and-integrity) |

### 2. Flights plus other parts (pass 4)

The same agents, memory, replay and protocol, in two new domains: restaurants only, and flight + hotel + restaurant
trips. Each domain was frozen before its test split was run. Spend: $20.97.

| Test | Size | What it checked | Result | Where |
|---|---|---|---|---|
| Capped pilot | 6 train histories per domain, $0.35 | Does the setup work before paying for training? | Found 3 problems, all fixed before training: changes that left no valid plan, encoder slips and ambiguous relayed messages. The pilot data was discarded. | `data/pass4/pilot_*.out` |
| **Restaurants only (dinner)** | 60 train + 60 test cities; scored on 59 test tasks, 327 changes | Does memory with the rule coordinator carry over to restaurants? | Rule on memory: 99.9% success, J 0.171 against 0.428 for the existing team (−0.273 [−0.330, −0.222]). Learned coordinator J 0.205. Full-history LLM decision accuracy 39.1%. | `experiments/pass4/REPORT.md` |
| **Flight + hotel + restaurant (trip)** | 100 train + 100 test routes; scored on 99 test tasks, 497 changes | The same, when one part's change can break a limit on the whole trip | Rule on memory: 95.1% success, J 0.149 against 0.419 for the existing team (−0.277 [−0.309, −0.245]). Learned coordinator J 0.218; it got 0-20% of cancellations right. | `experiments/pass4/REPORT.md` |
| Replay-selection simulation (exploratory) | Train banks, 10 seeds, CPU only | Decision-aware selection against random, cost-weighted random and uncertainty sampling at equal spend | It beat random only by buying cheap labels. Against cost-weighted random it tied for dinner (−0.002 [−0.007, +0.004]) and lost for trips (+0.015 [+0.011, +0.019]). | `experiments/pass4/REPORT.md` |

Incidents during pass 4 are recorded in [experiments/pass4/README.md](experiments/pass4/README.md):
- **Dinner tool bug:** dinner training was rerun, and the aborted run cost about $1.07.
- **Duplicate ledger rows:** these were duplicate records, not extra API calls.

### 3. Schema Agent (pass 5)

**What the Schema Agent is.** It reads each request before planning and writes the booking schema:
- which parts are wanted (flight, hotel, dinner);
- each traveler's requirement fields;
- the number of nights.

The team's prompts, tools and memory are then generated from that schema. It is one `gpt-4o-mini` call in JSON mode
with a fixed prompt. It is not trained or fine-tuned (see
[What is trained and what is not](#what-is-trained-and-what-is-not)).

Pass 5 was **not frozen or pre-registered,** so treat it as a paired comparison, not a sealed test. Spend: $9.97.

| Test | Size | What it checked | Result | Where |
|---|---|---|---|---|
| Pilots, both systems | 14 requests per round, 3 rounds | Do the harness and prompts treat both systems fairly? | Found 3 harness and prompt bugs, fixed for both systems before the full run. The fixed team copied an example parts list, the tools accepted only exact part names, and the plan parser read only one traveler. | `experiments/pass5/pilot_*.log` |
| Schema v1 run (superseded) | 210 requests | First full run of the Schema Agent system | `check_booking` crashed on a table the request did not need, which caused all 6 v1 flight + dinner failures. All 210 requests were rerun after the fix. | `experiments/pass5/REPORT_v1_tool_crash.md` |
| **Fixed schema vs Schema Agent v2** | 210 requests per system (7 request types × 30) on unseen routes; 293 and 332 change points | Does reading the request first give more valid plans, for any mix of flight, hotel and dinner? | Valid first plans 82.4% → **94.3%** (+11.9 points [+6.7, +17.6]). End-to-end success 77.4% → 88.7% (+11.3 [+6.2, +17.1]). Missed parts 14.8% → 4.3%. Recovery J 0.228 → 0.195 (−0.030 [−0.059, −0.004]). The Schema Agent named exactly the right parts 98.1% of the time. | `experiments/pass5/REPORT.md` |
| By request type | 30 requests per type | Where the gain comes from | Large gains for hotel + dinner (43% → 100% valid), hotel only (73% → 90%) and flight + hotel (93% → 100%). Ties for flight only, dinner only and flight + dinner. One weakness: hotel-only recovery J 0.410 against 0.242. | `experiments/pass5/REPORT.md` |

### 4. SEM offline feasibility (2026-12-13)

**Setup.**
- **Method:** SEM, a program generator with in-program abstention.
- **Domains:**
  - an open-requirement travel generator over the full TravelPlanner tables: 925 routes, 14 requirement kinds (3 held
    out, plus 1 over a catalog attribute new to the final side), multi-user, multi-session, relayed, revised and
    hedged statements;
  - NATURAL PLAN calendar as a control.
- **Spend:** $0; nothing trained.
- **Code:** `recover/sem/`. **Outputs:** `experiments/sem/` (start with `findings.txt`).
- **How to run:** `GETTING_STARTED.md` section 14.

| Test | Size | What it checked | Result | Where |
|---|---|---|---|---|
| Certification simulation | 200 reps per setting, clustered errors | Can P(broken \| VALID) and P(VALID \| broken) be certified per conversation at 1/3/5%? | 1% infeasible. At 5% the primary (pooled betting) test needs ~400-800 conversations at true risk delta/2. Validity holds (worst null certification rate ≤ alpha within Monte Carlo error). | `calibration_feasibility.*` |
| Simulated headroom grid | 140/60/267/300 conversations (train/dev/calib/final), 5 error settings, k=5 | Do deterministic or post-hoc controls already capture what learned abstention could? | Sensitivity map only. Counting compile cost over 20 events, the best certified deployable system is 4.0-8.4% above the gold program at out-of-set error ≤ 10%, and 22% at 20%. Simulated error rates are 20-40x below real ones. | `headroom_simulated.*` |
| Local-model pilot | Qwen2.5-Coder-3B-4bit via MLX, 60 conversations, k=3, 2 prompt variants plus extractions | The same question on real outputs | Errors are systematic: majority repeats 10/14 false approvals, prompted abstention catches 0/14. A correct program would be ~55% cheaper than always-retrieve, but no deployable system is detectably below always-retrieve. | `local_pilot_*.json` |
| Calendar through the same DSL | 1,000 NATURAL PLAN instances, 10,000 events | Does the DSL and executor carry over? | 1000/1000 parsed. A recompiled program agrees with the checker on 10,000/10,000 events; a stale one on 78.5%. | `calendar_parse.json` |
| Pre-declared rule | from the above | Run the ≤ $3 paid test? | **No**: (a) holds with a caveat (real false-approval rates exceed 5%), (b) not shown, (c) fails, (d) holds (full study ~$4.8). | `feasibility_summary.json` |

### 5. Generated task schema (pass 6)

Frozen and scored once on 2026-12-31.

**What changed from pass 5.** The pass-5 Schema Agent ticks boxes on a menu we wrote (3 parts, 4 fields). In pass 6:
- code summarizes every data table;
- Claude Opus 5.5 reads that summary once, never seeing a request, and writes a typed menu of parts, attributes and
  allowed comparisons;
- code checks the menu against the data;
- a reader call maps each request onto the menu.

Only the *task* schema is dynamic. The database tables are fixed. Nothing is trained or fine-tuned.

**Models.** Every system uses Claude Haiku 5.5, through a Claude subscription. Passes 1-5 used `gpt-4o-mini`, so do not
compare pass-6 numbers with theirs.

**Valid first plans, 251 unseen requests per system:**

| System | Known (84) | New limits (84) | New parts (83) |
|---|---|---|---|
| Pass-5 fixed team | 98.8% | 58.3% | 0% (no tools for these parts) |
| Pass-5 Schema Agent | 98.8% | 53.6% | 0% (same) |
| **Fixed+**, the strengthened fixed team | 98.8% | 96.4% | 91.6% (76/83) |
| **Generated schema + reader (ours)** | 100% | 95.2% | **100% (83/83)** |
| Generated schema, no reader | 98.8% | 97.6% | 98.8% |
| Hand-written schema + reader | 98.8% | 96.4% | 98.8% |
| Perfect reading (upper bound) | 100% | 100% | 100% |
| **Ours minus Fixed+ (points)** | +1.2 [0.0, +3.6] | −1.2 [−3.6, 0.0] | **+8.4 [+3.6, +14.5]** |

Brackets are 95% bootstrap intervals over routes. New parts is the primary comparison.

**What this shows:**
- **The gain is on new parts only.** It rests on 7 requests: 3 stalls, 2 double-booked hotels and 2 missing drives.
- **The generated menu matches our hand-written one** on new parts (+1.2 [0.0, +3.6]).
- **The reader did not measurably help.** The gain comes with the generated menu.
- **The pass-5 gain did not reappear.** With this newer model, the pass-5 fixed team and Schema Agent tie on known
  requests.
- **Recovery shows no advantage.** Success after the rule's first action was 350/355 for Fixed+ and 364/369 for ours.
  Always revising gave the same.

**Limits:**
- one dataset and one team model;
- attractions are only names, and drives have no price;
- the claim was narrowed to new parts after development and before the final run.

**Usage:** $31.92 at API list prices, on a flat-rate subscription, so not part of the $66.56 total.

**Where:**
- [Design, amendments and results](experiments/pass6/approach3_dynamic_schema.txt): sections 12-14 cover the runs
- `experiments/pass6/analysis_final_claude_final.json` and `recovery_final_claude_final.json`
- Code: `recover/dyn/`. Tests: `tests/test_dyn*.py` (84)

### Offline code tests

**181 tests pass**, with no API calls, in a few minutes (rechecked 2026-12-14). Pass 6 adds 84 more in
`tests/test_dyn*.py`, which passed on 2026-12-31; the full suite was not rerun that day.

```bash
export PYTHONPATH="$PWD"
.venv/bin/python -m pytest -q
```

| Area | Files | Tests |
|---|---|---|
| SEM: DSL, domain, calibration, systems (incl. property tests) | `test_sem_dsl.py`, `test_sem_domain.py`, `test_sem_calibrate.py`, `test_sem_systems.py` | 41 |
| Passes 4-5: multi-part domains and the Schema Agent | `test_multi.py`, `test_general.py` | 22 |
| Replay acquisition | `test_acquire.py` | 36 |
| Learning and controllers | `test_learning.py`, `test_learning_pipeline.py` | 20 |
| Harness, runtime and end-to-end pipeline | `test_harness.py`, `test_runtime.py`, `test_pipeline_e2e.py` | 14 |
| Protocol, held-out split and pilot | `test_protocol.py`, `test_heldout.py`, `test_pilot.py` | 14 |
| Live app, tasks and MCP | `test_app.py`, `test_tasks.py`, `test_mcp.py` | 12 |
| MetaAgent | `MetaAgent/tests/` | 11 |

## Class-project summary after review (2026-11-06)

A skeptical post-seal review (exploratory; nothing sealed was rerun or rescored) changes how the results should be read.
The paper draft (`report/report.tex`) is now framed as a **systems and measurement study**, not a new learning algorithm.

- **What holds.** A checkpoint-replay harness that measures every first recovery action from the same saved state.
  On the sealed split, choosing the action matters through **cost, not success**:
  - always re-validating had the highest success (97.2%);
  - a selective policy over structured memory matched the oracle's success within a point at about half the cost;
  - selective intervention beats always re-validating only when one failure is worth fewer than about 44 planning
    runs (λ > 0.023).
- **What does not hold as stated.** The sealed acquisition win (-0.016 vs random) is confounded:
  - decision-aware bought 2.8x random's labels at the 5% budget;
  - uncertainty sampling, which also divides by cost, captured 84% of the gain;
  - both cost-aware scorers used each node's *realized* (unrevealed) cost.
- **Learned controller vs a rule.** The learned controller equals a five-predicate rule. The compact "Mealy" controller
  is feature selection plus a tree, and compression cost 0.05 J.
- **Defects found and fixed in code, not re-measured.**
  - Agent-visible table paths named the hidden variant in passes 1-2.
  - LLM coordinators lacked the booked flights' rows.
  - Agents' code could import the evaluator.
- **Records.** Defects, new work and withdrawn claims are in `experiments/protocol_changes.json`. The numbers come from
  `experiments/review/pass2_reanalysis.py`, and `requirements-lock.txt` is the environment that passed 106/106 tests in
  a fresh copy.
- **Next decisive experiment.** The frozen third pass, `python -m recover.heldout`. **Ran on 2026-11-16, primary not
  supported;** see [Third pass: held-out test](#third-pass-held-out-test).

The table below is the original sealed summary, kept unchanged for the record.

## Results in brief

| Question | Answer |
|---|---|
| Does decision-aware acquisition beat random? (primary) | **Yes, modestly:** -0.016 [-0.020, -0.012] in J, mostly at small budgets |
| Does it beat uncertainty sampling? | **No clear difference:** -0.002 [-0.005, +0.002] |
| Does the learned controller beat practical baselines? | **Yes:** J 0.207 vs 0.286 for the full-history LLM and 0.453 for the existing team |
| Does the learned controller find anything a person could not write? | **No:** it matched a hand-written rule on all 251 final change points |
| Does the Mealy (FSM) controller beat the flat one? | **No:** J 0.261 vs 0.207 |
| Does the live app work on free-form prompts? | **Yes:** 29 of 30 prompts understood, 48 of 48 updates read correctly |

---

## Contents
- [Three approaches compared](#three-approaches-compared) (passes 2-5)
- [Every test we ran](#every-test-we-ran) (passes 1-5 and the offline tests)
- [Quick start](#quick-start)
- [Try it: live prompts](#try-it-live-prompts)
- [Reproducing the study](#reproducing-the-study)
- [Repository layout](#repository-layout)
- [How it works](#how-it-works)
- [What is trained and what is not](#what-is-trained-and-what-is-not)
- [What we did](#what-we-did)
- [Third pass: held-out test](#third-pass-held-out-test)
- [Final results](#final-results) (second pass)
- [Live comparison](#live-comparison)
- [First pass vs second pass](#first-pass-vs-second-pass)
- [Assumptions](#assumptions)
- [Limitations](#limitations)
- [Things to be done](#things-to-be-done)
- [Important information](#important-information)
- [Troubleshooting](#troubleshooting)

---

## Quick start

New here? **[GETTING_STARTED.md](GETTING_STARTED.md)** walks through setup, Docker, the database, the code and the rules
for rerunning experiments. It was tested on a clean copy of the repo.

Requirements: Python 3.10+, Docker Desktop running, and an OpenAI API key for real runs.

```bash
./setup.sh                                  # environment, .env, PostgreSQL, data, offline tests; no API cost
# add OPENAI_API_KEY to .env
export PYTHONPATH="$PWD"                    # recover is not installed into .venv (agents' code must not import it)
.venv/bin/python -m recover.app chat        # type a trip, then a change
```

If your `.venv` predates this change, run `.venv/bin/pip uninstall -y recover` once.

| `.env` key | Purpose |
|---|---|
| `OPENAI_API_KEY` | Required for real runs. |
| `METAAGENT_MODEL` | Worker, encoder and coordinator model. Tested with `gpt-4o-mini`. |
| `RECOVER_DB_URL` | PostgreSQL URL. Omit to use SQLite in `data/`. |
| `RECOVER_BUDGET_USD` | Hard cap on recorded spend. Calls are refused once it is reached. |
| `OPENAI_BASE_URL` | Optional: any OpenAI-compatible endpoint. |

### Not included in a fresh clone

These are excluded from git on purpose. `./setup.sh` recreates everything needed to run the project, except your key.

| Item | What it is | How you get it |
|---|---|---|
| `.env` | Your API key and settings | `setup.sh` copies `.env.example`. **Add `OPENAI_API_KEY` yourself.** Never commit this file. |
| `.venv/` | Python environment | `setup.sh` |
| `data/travelplanner/` | TravelPlanner downloads | `setup.sh` |
| `data/ledger.jsonl` | Spend record, per clone | Created by the first API call; the spending cap counts from here |
| `data/flight_tables/` | Flight tables for your trips | Created as you use the app or run stages |
| `data/pass2/`, `data/results/` | Our working files | Not needed to run the app. Final results are copied to `experiments/`. |
| PostgreSQL databases | Stored in a Docker volume, not in the repo | `setup.sh` creates them **empty** |
| `MetaAgent/workspace/`, `tools/extensions/` | MetaAgent runtime logs | Created when MetaAgent runs |
| `__pycache__/`, `.pytest_cache/`, `*.egg-info/` | Python build files | Created automatically |

The trained controller (`experiments/controller.pkl`), results and figures **are** in git, so the live app works straight
after setup. The study's replay data is not: to browse it, get a database dump from whoever ran it, as shown in
[GETTING_STARTED.md](GETTING_STARTED.md#9-sharing-the-data).

## Try it: live prompts

Type a trip in plain English. The system reads the route and each traveler's limits, stores the original message and
structured memory in PostgreSQL, and has the MetaAgent team book real TravelPlanner flights. Then type a change: the
trained controller chooses continue, retrieve or revise, and the decision is stored.

```bash
app() { .venv/bin/python -m recover.app "$@"; }   # a shortcut for this terminal
app routes --match Denver                # 282 routes have flight tables
app new 'Maya and Leo are flying from Denver to Atlanta. Maya: I can spend at most $400 and I absolutely must land by 16:00. Leo: Ideally under $300, but I could stretch to $600. Any arrival that day is fine, and I would like to be on the flight with Maya if possible.'
app update <project> 'Bad news, flight F3527451 was just cancelled by the airline.'
app flights <project>                    # the trip's flights, with who is booked
app show <project>                       # what PostgreSQL holds
app chat                                 # the same thing, interactively
```

That example, as tested: Leo's limit was read as the $600 fallback, "I'd like to" as a preference rather than a
requirement, and after the cancellation the controller chose `revise_validate` and the team rebooked both travelers.

- **Tested prompts:** [experiments/sample_prompts.md](experiments/sample_prompts.md) has eight, with their updates.
- **Updates it understands:** a cancellation, a delay with a new arrival time, a fee or new price, a traveler's new deadline.
- **What it refuses:** routes with no flight table, flights not in the table, and any other kind of update.
- **When no flight fits:** it says so with a `warning` rather than confirming a plan. Tested with a deadline that no
  flight within budget could meet.
- **A safety fix after the comparison:** the encoder could store a time as a budget's limit, which silently removed the
  budget. The app now repairs this (`repair_records`). The encoder used for the sealed study is unchanged.
- **The controller:** `experiments/controller.pkl` is the flat controller trained on the second-pass bank, so a fresh
  clone can run the app. Rebuilding it needs that bank: run `python -m recover.app export` with the bank in `recover2`.

## Reproducing the study

```bash
./experiments/run_pass2.sh train    # all train tasks, gates' inputs, tuning on the dev split; no final-split access
./experiments/run_pass2.sh freeze   # fingerprints code and settings; unlocks the final split
./experiments/run_pass2.sh final    # final-split runs plus the one-time sealed analysis
./experiments/autopilot.sh          # the checks and steps above, unattended; stops at the first failure
.venv/bin/python -m recover.figures experiments/results_second_pass.json experiments/results_first_pass.json experiments/figures
.venv/bin/python -m recover.app_eval --pairs 15     # live comparison (needs the live environment above)
```

Post-seal review and the next round:

```bash
.venv/bin/python experiments/review/pass2_reanalysis.py   # exploratory reanalysis of the sealed rows; free
.venv/bin/python -m recover.heldout plan                   # third pass: run counts and projected cost; free
.venv/bin/python -m recover.heldout audit                  # readiness; passed all 9 checks on 2026-11-16, before the sealed run
```

The full third-pass order is in [GETTING_STARTED.md, section 13](GETTING_STARTED.md#13-running-the-next-training-round-third-pass).
`experiments/run_pass3.sh` is superseded: it runs the pass-2 acquisition code, which ranks candidates by costs that
have not been revealed yet.

Expected for a fresh pass-2 run: about 1 hour of runs plus 1 hour of analysis, and about $7 with `gpt-4o-mini`. Stages are
resumable. **The seal is committed, so the final analysis refuses to rerun here;** a real rerun needs a new final split.

| Second-pass stage | Spend on the accepted run |
|---|---|
| Planning + encoding, both splits | about $0.60 |
| Train replays | about $2.50 |
| Final replays | about $2.30 |
| Existing-team baseline | about $0.60 |
| LLM coordinators | under $0.10 |
| Analysis, figures | free |

Total second-pass spend was about $12, because two gate failures forced train replays to be redone.

## Repository layout

```
MetaAgent/                 vendored SaFo-Lab/MetaAgent @597469f with our fixes (see MetaAgent/UPSTREAM.md)
recover/
  config.py                every study setting (model, H, lambda, budgets, seeds, ...)
  ledger.py                cost ledger + hard spending cap
  freeze.py                freeze and seal: locks the final split and allows one final analysis
  pipeline.py              CLI stages (passes 1-2)
  heldout.py               third-pass protocol: audit, plan, freeze, train, final, sealed analysis
  analysis.py              tuning, gates' inputs, sealed final analysis
  figures.py               all report figures (PNG, PDF, CSV)
  app.py, app_eval.py      live prompt app; comparison on fresh free-form prompts
  data/travelplanner.py    TravelPlanner -> flight tables; train, burned and final splits; dev routes
  tasks/                   hidden spec, scenario and change generator, oracle solver, checker
  runtime/                 checkpointable runner, recovery actions, team specs; harness.py = checkpoint-replay harness
  tools/flights.py         tools the agents call (show_flights, check_plan)
  memory/                  PostgreSQL store, encoder, compact predicates, MCP server
  learn/                   replay bank, tree ensemble, flat + Mealy controllers, acquisition (passes 1-2);
                           records.py, policy.py, train.py, acquire.py = harness records, controllers, corrected acquisition
  eval/                    lookup evaluation, bootstrap intervals, LLM coordinators
  dyn/                     pass 6: table profile, menu generator and validator, reader, teams, runs, analysis
tests/                     offline tests (scripted LLM, stand-in team, SQLite)
report/paper/              ACL-style paper: source, bibliography, figures and both PDFs
experiments/               plan, manifests, seal, results, figures, sample prompts, controller
  heldout/                 third-pass preregistration (DRAFT) and readiness audit
  all_results/             every test and result in one place, with individual runs as CSV files
  review/                  post-seal exploratory reanalysis; protocol_changes.json logs defects and withdrawn claims
data/                      (git-ignored) downloads, tables, ledger, working results
  sem/                     SEM offline feasibility: DSL + interpreter, open-requirement generator, checker, events,
                           solver, baselines, clustered calibration, cost model, local-model pilot, calendar
experiments/sem/           SEM results (findings.txt first), frozen baseline hashes, prior art, formulation
CLAUDE.md                  context Claude Code loads in this repo (direction, rules, commands)
setup.sh                   one-command setup; GETTING_STARTED.md is the guide for new people
```

## How it works

1. **Tasks.** Each TravelPlanner query ships its own flight options. We take the first outbound leg. Each task
   becomes a *pair* of two-traveler, two-session histories that differ in one statement: A's deadline mandatory vs
   flexible, A's budget strict vs stretchable, or B must vs prefers to fly with A (a control). A hidden spec, an
   oracle solver and a deterministic checker score plans. Workers never see them.
2. **Team.** A fixed MetaAgent FSM team: Search (code) -> Planner -> Verifier (code) -> submit. `CheckpointableMAS`
   runs the FSM as a loop, so every agent's messages and the next state can be saved and restored into a fresh team.
3. **Memory.** The encoder turns messages into typed records (subject, speaker, kind, value, strength, limit) that
   point back to the original statements. At a change, 22 observable yes/no predicates form the compact working state.
4. **Changes and actions.** Each history gets up to two changes: a probe of its distinguishing fact, then a
   cancellation of A's flight or a harmless update. The coordinator picks the *first* action:
   - `continue`: keep the plan, no LLM calls;
   - `retrieve_validate`: give all agents the hard limits from memory and the original statements, then re-check;
   - `revise_validate`: the same retrieval, then search, re-plan and verify.
   The fixed FSM then continues for at most H = 8 transitions, and a repeat search is refused.
5. **Replay bank.** Every action runs twice from every checkpoint and is scored by the hidden checker.
   Loss: `J = 1 - success + 0.25 * cost / median_planning_cost`. Lower is better.
6. **Learning.** A bootstrap ensemble of regression trees predicts J(predicates, action). *flat* uses all predicates;
   *flat_k* the 4 most important; *Mealy* keeps at most 4 and splits a state only if that lowers the shared-action penalty.
7. **Acquisition.** `passive`, `random`, `uncertainty` and `decision` buy labels from the training bank at equal cost,
   including selection overhead at $0.05 per CPU-hour, from the same seed labels, over 20 seeds.
8. **Evaluation.** A controller chooses only the first action, so its outcome is the recorded outcome of that action.
   Replicate 1 picks the oracle's action and replicate 2 is reported. Intervals resample tasks and seeds.

## What is trained and what is not

No LLM is trained or fine-tuned. "Training run" in this repo means running the fixed team on training tasks to
collect replay outcomes; it does not change any model weights.

| Component | Trained? |
|---|---|
| Decision trees that pick the recovery action (flat controller) | **Yes** |
| Mealy controller, which keeps at most 4 memory predicates | **Yes**, built from those trees' predictions |
| `gpt-4o-mini` workers (Search, Planner, Verifier) | No, fixed prompts |
| Event encoder | No, fixed prompt |
| Full-history and living-spec coordinators (baselines) | No, prompted only |

- **What the trees learn from:** replay results. Each row is the situation at a change (yes/no predicates), the
  action taken, and its outcome (success and cost). They predict each action's loss, and the coordinator picks the
  lowest. Training takes seconds on a CPU, and the trees never see final-split answers.
- **Fixing the team is not training.** Training tasks also show where agents break, and we fix prompts and the runner
  so the same fixed team behaves more reliably. Agents do not memorise flights or answers. The hidden checker is
  fixed, and the final tasks stay unseen until everything is frozen, so those fixes are tested on fresh tasks.

## What we did

**First pass (2026-10-24).** Set up and fixed MetaAgent (full list in `MetaAgent/UPSTREAM.md`), built the `recover`
package, and ran 80 + 80 tasks. The primary result was only partly supported, and we had seen the held-out results
before making changes. Results stay in `experiments/results_first_pass.*`.

**Second pass (2026-11-04).** The plan was written first, in [experiments/PLAN_second_pass.md](experiments/PLAN_second_pass.md).

| Item | What changed |
|---|---|
| Encoder | Found that unquoted ids (`[e7]`) broke the JSON and silently dropped whole sessions: about 145 of 320 histories had lost at least one. Added JSON mode, id repair, retries, explicit rules, and speaker/subject normalization. |
| Unfinished recoveries | Agents share one `REQUIREMENTS` line; H raised from 6 to 8; recovery actions now give all agents the hard limits from memory; a repeat search is refused; agents are told printed candidates already satisfy their limits. |
| Selection overhead | Charged to the acquisition budget at a declared CPU price, with a sensitivity run at 100x that price. |
| Statistics | 20 seeds, a dev split, and intervals that resample both tasks and seeds. |
| Clean evaluation | The 80 first-pass held-out tasks are burned. The 69 unused routes became the final split, locked by a code fingerprint and scored once. |
| Figures | 11 figures, each with a CSV of its numbers. |
| Live app | Plain-English intake, PostgreSQL storage, trained controller, tested sample prompts, comparison on fresh prompts. |

**Two gate failures, on training data only.** The gates stopped the run twice before the freeze. Thresholds were not changed:

1. Recoveries finished about 89% of the time against a 95% gate. In 122 of 130 failures, the team's own requirements
   line misread a limit while memory was right. Fix: the actions now hand over memory's limits.
2. Retrieve finished 93.9%. The model was re-comparing numbers by hand ("$210 exceeds $240") and searching again.
   Fix: the runner refuses a repeat search, and agents are told to trust the tool. Both fixes apply to every recovery
   run, including the existing team, because neither is a memory feature.

The final gates passed: valid plans 100%, retrieve finished 95.7%, revise 96.8%, encoder fields 97-100%, restored runs 100% valid.

## Third pass: held-out test

Sealed on 2026-11-16. **538 change points from 150 unseen tasks**, built from routes in the 3.8M-row TravelPlanner
sandbox flight database that no TravelPlanner query uses. 20 acquisition seeds, 5 learner seeds, `gpt-4o-mini`,
outcome = full-task success, lambda = 0.25. Run with `python -m recover.heldout` (section 13 of GETTING_STARTED.md).
Full numbers are in [experiments/heldout/results/](experiments/heldout/results/): `report.json`, `claims.csv`,
`systems.csv` and `acquisition_curves.csv`.

### What changed from the second pass

- **New data.** The tasks are 150 train routes and 150 final routes, split by route hash, one task per route. Train and
  final share no routes, and neither shares any with passes 1-2 or the TravelPlanner queries.
- **Corrected acquisition.** Every strategy spends the same dollars at each budget fraction. Cost-aware scorers use a
  predicted cost, not the realized one. This removes the pass-2 confound, where decision-aware bought 2.8x random's
  labels.
- **Defects fixed before the run.** Agent-visible table paths no longer name the variant, and the LLM coordinators now
  see the booked flights' rows. Agents' code can no longer import the evaluator. The last fix was made on 2026-11-16:
  `setup.sh` no longer installs `recover` into `.venv`, and the flight tables live outside `data/`.
- **Frozen first.** The readiness audit (`experiments/heldout/audit.json`) passed all 9 checks. The manifest then
  froze commit `e956d8f` and the preregistration before any train or final run. `seal.json` records the single
  analysis.

**Pre-run decisions** were kept the same as pass 2 wherever possible:
- the primary metric is J;
- the primary policy is the model's argmin;
- the primary contrast is random;
- the coordinator is `gpt-4o-mini`.

The task count and spending cap were set after a capped dev pilot (`experiments/pilot/`, $1.63). The pilot returned
**NO-GO** under its predeclared rule: cross-fit J headroom over the dependency rule was +0.029 [+0.016, +0.046],
against a required lower bound of 0.05. We ran the test anyway and declared beforehand that a null result was expected.

### Primary result: not supported

| Contrast (AUC of held-out J over budget fractions 5-75%) | Difference | 95% interval |
|---|---|---|
| **Decision-aware minus random, model argmin (primary)** | **-0.0010** | **[-0.0108, +0.0088]** |
| Decision-aware minus cost-weighted random, argmin | -0.0091 | [-0.0204, +0.0013] |
| Decision-aware minus uncertainty, argmin | -0.0132 | [-0.0223, -0.0048] |
| Decision-aware minus passive, argmin | -0.0344 | [-0.0440, -0.0252] |
| Decision-aware minus random, deployed policy | -0.0013 | [-0.0082, +0.0058] |
| Decision-aware minus cost-weighted random, deployed | -0.0004 | [-0.0111, +0.0097] |
| Decision-aware minus uncertainty, deployed | +0.0017 | [-0.0062, +0.0093] |
| Decision-aware minus passive, deployed | -0.0084 | [-0.0149, -0.0018] |

Intervals are two-way bootstraps over final tasks and acquisition seeds. Only the first row is confirmatory.

**At equal acquisition cost, decision-aware selection is no better than random.** This matches the pilot's prediction
and the pass-2 review, which found the sealed pass-2 gain confounded by label count and realized cost. How to read the rest:

- **It beats passive collection,** and uncertainty sampling under argmin, but not random or cost-weighted random. These
  rows are exploratory and uncorrected for multiplicity.
- **All strategies are close.** Mean argmin J stays between 0.218 and 0.348 at every budget. Passive is the worst at
  5-20% and the best at 50%.
- **Label counts now differ for honest reasons.** At the 5% budget ($0.21), the strategies bought these label counts:
  - decision-aware: 208
  - random: 148
  - passive: 194
  - uncertainty: 468
  - cost-weighted random: 488

  The last two favour cheap zero-token labels, and the extra labels did not help them.
- **Selection overhead is small:** $0.0077 of CPU in total for decision-aware, against a $3.09 spend at the 75% budget.

![Outcome vs acquisition cost](experiments/heldout/figures/outcome_vs_acquisition_cost.png)

### Systems on the final split

| System | J | Success | Cost per change | Unnecessary interventions |
|---|---|---|---|---|
| Cross-fit oracle (reference) | 0.192 | 96.7% | $0.00097 | 0% |
| **Dependency rule** | **0.212** | 96.7% | $0.00109 | 0.2% |
| Learned compact | 0.266 | 94.6% | $0.00130 | 6% |
| Living-spec LLM | 0.276 | 95.4% | $0.00141 | 14% |
| Full-history LLM | 0.279 | 92.8% | $0.00127 | 12% |
| Dependency rule (+retrieve) | 0.281 | 96.7% | $0.00152 | 0.2% |
| Learned flat, same predicates as compact | 0.289 | 96.9% | $0.00158 | 15% |
| Learned flat | 0.292 | 96.7% | $0.00159 | 7% |
| Learned flat, top 4 | 0.305 | 92.4% | $0.00140 | 10% |
| Always retrieve | 0.363 | 96.7% | $0.00202 | 54% |
| Always revise | 0.387 | 96.7% | $0.00217 | 54% |
| Existing team | 0.403 | 92.6% | $0.00202 | 54% |
| Always continue | 0.461 | 53.9% | $0 | 0% |

Learned rows are averaged over 5 training seeds. 54% of changes leave the plan valid, so any always-act system has
54% unnecessary interventions.

**The pre-declared dependency rule is the best deployable system.** It reaches the oracle's success at about the
oracle's cost. Paired differences in J, lower is better for the first system:

| Comparison | Difference | 95% interval |
|---|---|---|
| Dependency rule minus existing team | -0.192 | [-0.223, -0.163] |
| Dependency rule minus always retrieve | -0.151 | [-0.162, -0.139] |
| Dependency rule minus full-history LLM | -0.067 | [-0.081, -0.053] |
| Dependency rule minus living spec | -0.064 | [-0.075, -0.052] |
| Learned flat minus dependency rule | **+0.080** | [+0.066, +0.094] |
| Learned flat minus oracle | +0.100 | [+0.086, +0.115] |
| Best fixed action (always retrieve) minus oracle | +0.171 | [+0.158, +0.184] |
| Compact minus flat on the same predicates | -0.023 | [-0.050, 0.000] |
| Compact minus flat top 4 | -0.039 | [-0.056, -0.021] |

- **Learning lost to the rule.** In pass 2 the learned flat controller matched a rule written after the seal. Here the
  rule was declared in advance, and the learned controller is clearly worse (+0.080 J). The gap is all cost: success is
  equal (0.000 [-0.012, +0.013]), but the controller spends about $0.0005 more per change. It makes more unnecessary
  interventions (7% vs 0.2%) and its recoveries cost more. No acquisition strategy, at any budget, learned a policy
  whose average J was below the rule's 0.212.
- **The headroom is real but nobody captures it.** The oracle is 0.171 J better than the best fixed action, but most
  of that is already captured by the rule. The rule is only 0.020 J from the oracle.
- **The success gap with the LLM coordinators is real:** the rule leads the full-history LLM by +3.8 points
  [+2.1, +5.6] and the existing team by +4.1 [+2.0, +6.4]. The cost gap holds as in pass 2.
- **Compact controller:** it kept 4 predicates (`chg_delay`, `hits_plan`, `chg_fee`, `fee_over_limit`) and used 2.0
  memory slots on average. It beat flat top-4 and tied flat on the same predicates. Unlike in pass 2, where the Mealy
  controller lost to flat (0.261 vs 0.207), compact is not worse here.

![Deployment cost vs loss](experiments/heldout/figures/deployment_cost_vs_loss.png)

### Ablations, fidelity and integrity

All exploratory: one replicate, on a subset of final tasks.

| Ablation (success, variant minus full team/context) | n | Difference | 95% interval |
|---|---|---|---|
| Summarized context, retrieve | 69 | 0.000 | [-0.043, +0.042] |
| Summarized context, revise | 69 | 0.000 | [0.000, 0.000] |
| Role-scoped context, retrieve | 69 | -0.029 | [-0.071, 0.000] |
| Role-scoped context, revise | 69 | -0.015 | [-0.046, 0.000] |
| Single agent, retrieve | 28 | +0.036 | [0.000, +0.107] |
| Single agent, revise | 28 | -0.071 | [-0.182, 0.000] |

- **Ablations:** none is conclusive. Summarized context matched the full context at about 52-59% of the tokens. The
  single agent produced a valid initial plan on 83% of 24 histories, against 100% for the team.
- **Replay noise:** replicates disagree on success in 3.3-3.7% of cells, against 1.8% in the pilot. This is still
  small next to the differences between systems.
- **Failures:** across all recorded branches:
  - 248 continued after a change that broke the plan;
  - 149 stalled;
  - 3 hit the 8-transition horizon.
- **Integrity holds:** 0 wrong-user records, 0 identity violations, and 0 flagged calls among 12,275 scanned agent tool
  calls. This confirms that agent code could not reach the evaluator. It is a pattern scan, not a sandbox proof.
- **Not tested:** whether a recovered failure recurs later. Each checkpoint gets one change only.

### Cost

The recorded ledger total is **$14.00** for the whole third pass:

| Stage | Cost |
|---|---|
| Pilot | $1.63 |
| Train | $4.72 |
| Final | $7.02 |
| Ablations | $0.62 |

Replays account for $10.07 of the total. The ledger cap was $22 and the preregistered cap $27. The code's projection
from pass-2 unit costs was $26.26, but the run cost about half of that.

### Limitations specific to the third pass

- **Not a blind preregistration.** It was written after passes 1-2 and the pass-2 review were seen, and the pilot
  predicted the null result.
- **The primary contrast is random, kept the same as pass 2.** The review had recommended cost-weighted random, and
  that contrast is also not significant (-0.0091 [-0.0204, +0.0013]).
- **One replay bank,** one model family (`gpt-4o-mini`) and template-generated histories.
- **Shared cities.** Train and final routes share cities, though not routes.
- **Multiplicity.** Every row other than the primary contrast is exploratory and uncorrected.

## Final results

Sealed on 2026-11-04. **251 change points from 69 unseen tasks**, 20 seeds, `gpt-4o-mini`, outcome = full-task success.
Full numbers: [results_second_pass.log](experiments/results_second_pass.log). Figures are in `experiments/figures/` with CSVs.

### Primary result

| Contrast (flat controller, mean J over budgets below 100%) | Difference | 95% interval |
|---|---|---|
| **Decision-aware minus random (primary)** | **-0.0163** | **[-0.0200, -0.0124]** |
| Decision-aware minus passive | -0.0139 | [-0.0184, -0.0097] |
| Decision-aware minus uncertainty | -0.0016 | [-0.0049, +0.0015] |
| Primary, overhead at $5 per CPU-hour (100x) | -0.0131 | [-0.0169, -0.0089] |

The primary contrast is supported, because the whole interval is below zero. How to read it:

- **The gain is at small budgets.** It is -0.050 at 5% of the budget, -0.032 at 10% and -0.012 at 20%, and about zero
  from 50%. Above that, every strategy has enough data.
- **Uncertainty sampling does about as well,** at far less compute: 2 CPU seconds per seed vs 175.
- **It does not carry over to the Mealy controller:** +0.0000 [-0.0059, +0.0059] against random.

![Learning curves](experiments/figures/fig1_learning_curves.png)

![Acquisition effects](experiments/figures/fig2_acquisition_effects.png)

### Systems on the final split

| System | J | Success | Cost | Unnecessary interventions |
|---|---|---|---|---|
| Empirical oracle | 0.176 | 96.4% | 0.56 | 0% |
| **Learned flat** | **0.207** | 96.1% | 0.67 | 0% |
| Learned flat, 4 predicates | 0.259 | 96.0% | 0.88 | 32% |
| Learned Mealy | 0.261 | 96.0% | 0.88 | 26% |
| Full-history LLM | 0.286 | 93.6% | 0.89 | 50% |
| Living-spec LLM | 0.289 | 94.4% | 0.93 | 50% |
| Always retrieve | 0.326 | 97.2% | 1.19 | 100% |
| Always revise | 0.382 | 96.0% | 1.37 | 100% |
| Always continue | 0.418 | 58.2% | 0 | 0% |
| Existing team | 0.453 | 93.6% | 1.56 | 20% |

Cost is in median planning runs. Learned rows include encoding cost and LLM rows their decision calls; the oracle and
fixed rules have no decision cost.

Learned flat minus full-history is -0.079 [-0.096, -0.061], minus living spec -0.082 [-0.100, -0.064], and minus the
existing team -0.246 [-0.305, -0.191]. Always retrieve has the highest success, at nearly double the learned cost.

![Success vs cost](experiments/figures/fig3_tradeoff.png)

![Learned vs baselines](experiments/figures/fig4_learned_vs_baselines.png)

### What memory preserved

On probes of the fact that distinguishes each history pair, the learned flat controller intervened on 100% of broken
plans and 0% of still-valid ones. The full-history LLM did 78% and 34%. This is the project's core idea working:
the same event gets a different response depending on what was remembered.

![Paired decisions](experiments/figures/fig6_paired_decisions.png)

### The limit on that result

**The flat controller made exactly the same choice as a hand-written rule on all 251 final change points:** if the
change hits the plan and cancels it or passes a stored limit, revise; otherwise continue. Details are in
`experiments/posthoc_rule_baseline.json`, and the rule was written after seeing the results, so it is post-hoc.

So the learned controller rediscovered what our hand-designed predicates already encode. Its value here is that it found
the rule from replay outcomes without being given it. The main practical gain comes from accurate structured memory
plus a simple decision, not from a sophisticated learned policy. The same point explains why gold memory adds nothing
now: the encoder is accurate enough on template text that both give J = 0.207.

### Other findings

- **Action choice matters:** the oracle beats the best fixed action by 0.150 [0.134, 0.165]. The best action depends
  on the change (Figure 5), and `retrieve_validate` is rarely the single best choice (5 of 251).
- **Compact memory:** the Mealy controller kept 3 predicates and its online updates matched batch decisions 100% of the
  time, but flat with all predicates is clearly better here. The sequential FSM adds no value in this setting.
- **Remaining failures** are mostly stalls, plus a few plans missing a deadline. Recoveries finished 98.0% (retrieve)
  and 96.8% (revise) of the time.
- **Encoder on the final split:** 97-100% on every field, on template-generated text.
- **Fidelity:** 12 of 12 restored runs valid, but 75% gave the same plan as the original, so restored runs differ in
  detail. Replicates agree on success 98% of the time.

![Best action by change](experiments/figures/fig5_best_action.png)

![Success by change type](experiments/figures/fig7_success_by_change.png)

## Live comparison

Scored on routes the study never used, with free-form wording unlike our templates, against answers fixed when each
prompt was built. 30 histories from 15 task pairs gave 48 change points from 14 tasks (one task produced none).
See [experiments/app_eval.json](experiments/app_eval.json).

Pipeline: **29 of 30** prompts understood, **27 of 30** initial plans valid, **48 of 48** updates read correctly.

| System | Valid plan | Mean cost per change | J | Our J minus theirs [95%] |
|---|---|---|---|---|
| **Our system** | 93.8% | $0.00076 | **0.177** | |
| Full-history LLM | 91.7% | $0.00086 | 0.214 | -0.037 [-0.117, +0.059] |
| Always retrieve | 93.8% | $0.00173 | 0.325 | -0.148 [-0.208, -0.103] |
| Always continue | 68.8% | $0 | 0.313 | -0.136 [-0.251, -0.009] |
| Always revise | 91.7% | $0.00227 | 0.427 | -0.250 [-0.334, -0.189] |
| Existing team | 91.7% | $0.00232 | 0.434 | -0.257 [-0.355, -0.170] |

**Reading it:** our system matches the best success rate at about 44% of the cost of always retrieving and a third of
the existing team's. It is clearly better than the existing team and all three fixed rules. Its lead over the full-history
LLM is **not statistically clear** on this small sample. These prompts are authored diagnostics, so this shows the
pipeline works on new wording, not that it generalises.

![Live comparison](experiments/figures/fig11_live_comparison.png)

## First pass vs second pass

The two passes used different tasks and different systems, so these are descriptive, not a controlled comparison.

| Measure | First pass | Second pass |
|---|---|---|
| Tasks scored | 80 (already seen) | 69 (unseen, sealed) |
| Primary contrast | Partly supported, 5 seeds | Supported, 20 seeds, two-way intervals |
| Encoder: A's budget strength | 45% | 100% |
| Retrieve / revise success | 91.3% / 93.1% | 97.2% / 96.0% |
| Learned flat J | 0.316 | 0.207 |
| Full-history LLM J | 0.321 | 0.286 |
| Learned flat vs full-history | Tie | Learned better |

![Encoder accuracy](experiments/figures/fig8_encoder_accuracy.png)

![Recovery success](experiments/figures/fig9_recovery.png)

Context, single-agent and gpt-4o ablations were not rerun, so these remain first-pass results:

![Ablations](experiments/figures/fig10_ablations.png)

## Assumptions

Data and tasks
- Only the first outbound leg of each query; same-day flights; at least 4 options; overnight arrivals dropped. This is
  a *flight-planning adaptation derived from TravelPlanner*, not TravelPlanner results.
- Our own route-grouped splits, at most one task per route: 80 train (25% of routes form the dev split), 80 burned, 69 final.
- Flight tables are used as given; changes write new versions. The live app uses a route's stored date, not one you type.

Scenarios
- Template-generated messages, two travelers, two simulated sessions, histories differing in one statement.
- Only traveler A's attributes are probed; changes that leave no feasible plan are dropped.
- Change notices arrive in structured form in the study. The live app reads them from text.

Outcome, cost, actions
- Success = every hard constraint satisfied. Choosing the cheapest option is instructed but not scored. Not finishing
  within H = 8 transitions fails.
- Pre-declared rule: fewer than 5 existing-team pilot successes would switch the outcome. It had 9, so full success stands.
- Cost = USD from exact token counts at recalled list prices (gpt-4o-mini $0.15 / $0.60 per 1M in / out). lambda = 0.25.
- The coordinator chooses only the first action; the fixed team continues.
- CPU is priced at a declared $0.05 per hour. Zero-token labels cost 5% of a median replay.

Learning and evaluation
- A hand-designed library of 22 predicates is the candidate memory; memory budget 4 for the compact controllers.
- Tuned on dev: tree depth 6, leaf 1, Mealy gain 0.001. Grids were small and declared in `recover/analysis.py`.
- Acquisition is simulated over a precomputed bank. Bank cost is separate from simulated acquisition cost.

## Limitations

- **Generalisation:** one flight domain, template text in the sealed study, and authored prompts in the live test.
- **Predicates carry the knowledge.** A hand-written rule matches the learned controller, so this does not show learning
  beyond the features we designed.
- **Small effect:** the primary gain is 0.016 in J, concentrated at small budgets, and equal to uncertainty sampling.
- **Multi-session is simulated.** The team reads the sessions as one conversation; there are no real resumed sessions.
- **Multi-user is partial.** There is no identity or permission layer, no concurrency handling, and no event-driven service.
- **Compact memory drives decisions, not workers.** Workers keep full context, apart from the first-pass ablations.
- **MCP** works and is tested, but the study's agents do not call it.
- **Three actions** instead of the proposal's six; clarify, validate-only and escalate are not built.
- **The LLM coordinators use our improved actions,** so the comparison is about who chooses the action, not the whole system.
- **Fixes were developed on training data** over several iterations. The sealed split is the safeguard for that.
- **Multiplicity:** only the primary contrast was pre-declared; other intervals are not corrected.
- **Live app:** one change at a time from the original checkpoint context, no airline data, and no real booking.

## Things to be done

**SEM (from 2026-12-13; details in HANDOFF.md, "SEM: decisions pending"):**
- Decide the next step under the negative feasibility verdict. Options: a ≤ $0.5 descriptive measurement of a strong
  model's error structure (gpt-6-luna), a reframing, or another venue.
- If continuing: get more calibration clusters (several conversations per route, or more routes), a real external
  language source, and an actual trained generator, compared against B1-B10.
- Have a statistician check the linearized clustered Learn-then-Test construction (`recover/sem/calibrate.py`).


1. **Finish the final report.** `report/report.tex` was rewritten after the review as a measurement study.
   `report/report.pdf` is older and must be recompiled. Check it against the course format, and read the cited papers in full.
2. **Third pass: done (2026-11-16).** It is sealed in `experiments/heldout/`. Add its results to `report/report.tex`.
   Do not rerun the final split or edit `seal.json`.
3. **Hedged-phrase labels.** Each teammate fills in `experiments/hedge_labels_sheet.md` independently. See `PLAN_hard_cases.md`.
4. **Free-form evidence.** A sealed test on externally written messages (for example MemoryArena group travel).
5. **Harder decisions.** Add cases where the right action is not computable from one predicate, such as ambiguity needing `clarify`.
6. **Real sessions and users.** Actual resumes, identity and concurrency, if the project needs that scope.
7. **Mealy controller.** Improve splitting, or report it as a negative result.
8. **Related work.** The closest prior work, Jiang et al. 2026 (arXiv:2611.05814), and the value-of-information
   lineage are now in the report. Still compare against Gated-Memory Routing, Dependency-Guided Rollback Repair and
   Zero-Replay Debugging, reading the papers rather than relying on summaries.
9. **Handoff.** Share a database dump, because the replay data lives only in the Docker volume. See GETTING_STARTED.md.
10. **Passes 4-5: done (2026-11-26).** Add them to the final report; `report/report_extended.tex` already covers them.
    Their data is in Arya's databases `recover_dinner`, `recover_trip`, `recover_general_fixed` and
    `recover_general_schema_v2`.
11. **Schema Agent follow-ups.**
    - Fix the hotel-only recovery weakness, for example with a cost-split note in the Planner prompt, but only in a new
      pass.
    - Freeze and pre-register a confirmatory pass-5-style test.
    - Add an existing-team baseline to the mixed-request setting.
12. **Pass 6: done (2026-12-31).** Its final set is spent, so do not rerun or tune on it. A stronger follow-up needs a
    second dataset and richer new parts.

## Important information

- **Never commit `.env`** or paste API keys in chat. Rotate the course key, because it was shared in plain text.
- **The final split is spent.** `experiments/final_seal.json` records the one run. Do not tune on it, and do not report
  a rerun as confirmatory.
- **Budget:** `data/ledger.jsonl` is the source of truth. The cap is $23, and your credit limit is what matters.
- **Checkpoints are tied to the team spec.** Editing `flight_team.json` makes old snapshots refuse to restore.
- **Do not claim** a first multi-user memory system, learning beyond the predicates, a win over uncertainty sampling,
  that decision-awareness (rather than cheaper labels) drove the pass-2 acquisition gain, or official TravelPlanner
  scores.
- **Generality:** passes 4-5 show the memory approach carries over to restaurants and full trips, and the Schema Agent
  to mixed requests. All of these use the same TravelPlanner tables, generated conversations and one model family.
- **Agent code runs in a subprocess on your machine.** Its environment is scrubbed (no API keys; only `tools/flights.py`
  importable), but it is not a security sandbox.
- **The first pass** is at commit `b00e83b`. `experiments/run_all.sh` is retired.

## Troubleshooting

| Symptom | Fix |
|---|---|
| `CERTIFICATE_VERIFY_FAILED` on download | Already handled with `requests`; or run `Install Certificates.command` |
| `Cannot connect to the Docker daemon` | Start Docker Desktop, then `docker compose up -d` |
| `BudgetExceeded` | Spend reached `RECOVER_BUDGET_USD`; check `status` before raising it |
| `The final split is locked` | Run the `freeze` stage after tuning |
| `Code or settings changed since the freeze` | A tracked file or setting changed; revert it or freeze again before the final run |
| `It may only run once` | The final analysis is sealed; this is deliberate |
| `No trained controller yet` | Restore `experiments/controller.pkl` from git |
| `No flight table for ...` | Use a route from `python -m recover.app routes` |
| `Snapshot was taken with a different team specification` | The team JSON changed; rerun `initial` |
