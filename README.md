# Learning What to Remember and When to Intervene in Multi-Agent Systems

COMS6975 (Agentic Capability and Reliability, Fall 2026) — Ayush Verma, Arya Shidore, Sriya Rallabandi.

**Research question:** at equal acquisition cost, can targeted (decision-aware) replay learn compact memory and
recovery policies more efficiently than passive collection, random replay, or uncertainty sampling?

**Status (2026-11-06):** the second pass is complete and its final analysis is sealed (2026-11-04). A post-seal
review (below) found that its primary acquisition result is confounded. The code now includes a checkpoint-replay
harness, corrected acquisition and a third-pass protocol, but the third pass has not run. Recorded spend: **$21.43**
at the seal and $21.62 by 2026-11-06 after live-demo checks (about $1 of early setup tests was not recorded).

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
- **Next decisive experiment.** The frozen third pass, `python -m recover.heldout` (projected about $26). It compares
  corrected decision-aware acquisition against cost-weighted random on fresh held-out routes, and is blocked on the
  decisions in `experiments/heldout/preregistration.json`.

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
- [Quick start](#quick-start)
- [Try it: live prompts](#try-it-live-prompts)
- [Reproducing the study](#reproducing-the-study)
- [Repository layout](#repository-layout)
- [How it works](#how-it-works)
- [What is trained and what is not](#what-is-trained-and-what-is-not)
- [What we did](#what-we-did)
- [Final results](#final-results)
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
.venv/bin/python -m recover.app chat        # type a trip, then a change
```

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
.venv/bin/python -m recover.heldout audit                  # readiness; currently NOT READY (team decisions pending)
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
tests/                     offline tests (scripted LLM, stand-in team, SQLite)
experiments/               plan, manifests, seal, results, figures, sample prompts, controller
  heldout/                 third-pass preregistration (DRAFT) and readiness audit
  review/                  post-seal exploratory reanalysis; protocol_changes.json logs defects and withdrawn claims
data/                      (git-ignored) downloads, tables, ledger, working results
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

1. **Finish the final report.** `report/report.tex` was rewritten after the review as a measurement study.
   `report/report.pdf` is older and must be recompiled. Check it against the course format, and read the cited papers in full.
2. **Next training round.** Ayush will run the third pass on new routes from the 3.8M-row database with
   `recover.heldout`; see section 13 of GETTING_STARTED.md. It needs the PENDING decisions in
   `experiments/heldout/preregistration.json`, a spending cap and a new key.
3. **Hedged-phrase labels.** Each teammate fills in `experiments/hedge_labels_sheet.md` independently. See `PLAN_hard_cases.md`.
4. **Free-form evidence.** A sealed test on externally written messages (for example MemoryArena group travel).
5. **Harder decisions.** Add cases where the right action is not computable from one predicate, such as ambiguity needing `clarify`.
6. **Real sessions and users.** Actual resumes, identity and concurrency, if the project needs that scope.
7. **Mealy controller.** Improve splitting, or report it as a negative result.
8. **Related work.** The closest prior work, Jiang et al. 2026 (arXiv:2611.05814), and the value-of-information
   lineage are now in the report. Still compare against Gated-Memory Routing, Dependency-Guided Rollback Repair and
   Zero-Replay Debugging, reading the papers rather than relying on summaries.
9. **Handoff.** Share a database dump, because the replay data lives only in the Docker volume. See GETTING_STARTED.md.

## Important information

- **Never commit `.env`** or paste API keys in chat. Rotate the course key, because it was shared in plain text.
- **The final split is spent.** `experiments/final_seal.json` records the one run. Do not tune on it, and do not report
  a rerun as confirmatory.
- **Budget:** `data/ledger.jsonl` is the source of truth. The cap is $23, and your credit limit is what matters.
- **Checkpoints are tied to the team spec.** Editing `flight_team.json` makes old snapshots refuse to restore.
- **Do not claim** a first multi-user memory system, learning beyond the predicates, a win over uncertainty sampling,
  that decision-awareness (rather than cheaper labels) drove the pass-2 acquisition gain, official TravelPlanner
  scores, or generality beyond this flight setting.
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
