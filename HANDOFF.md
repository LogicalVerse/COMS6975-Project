# Project handoff

For Ayush, Sriya and Arya. State of `main` at commit `41979dd`, checked on 2026-11-06 (status of items 2-3 and two known problems updated 2026-11-07; passes 4-5 and the three-approach comparison added 2026-11-26, on `main` at `b158651` plus uncommitted work; the list
of every test run added 2026-12-01, on `main` at `d9d447a`). The team decides
what to do with it and with the open items below.

For setup, see [GETTING_STARTED.md](GETTING_STARTED.md). For full results, see [README.md](README.md), `report/report.tex` and, for passes 4-5, `report/report_extended.pdf`.

## Start here: pass 6 and the paper (2026-12-31)

**Approach 3 is finished.** We ran the final test once, and the paper, README and this file now include it. Everything
is on branch `Arya/pass6-dynamic-schema` (PR #12), which is not merged.

### What we need from you

1. **Read the paper:** `report/paper/main_revised.tex`. Check your own paragraph in Individual Contributions, and the
   pass-6 text (Section 5.3 "Requests nobody planned for", Table 5, Appendix E.8).
2. **Update Overleaf:** copy in everything from `report/paper/` except `main_reviewed.tex` and the PDFs. Compile
   `main_revised.tex` for the course version. The main text ends on page 8 with about 4 spare lines.
   - `custom.bib` there is rebuilt: the 2026 entries were checked against arXiv. If Overleaf's own copy has extra
     entries, merge them instead of overwriting.
   - Two figures (F.12, F.13) are converted from PNG files. Keep Overleaf's PDF versions if it has them.
3. **Confirm the model change.** Pass 6 uses Claude Haiku 5.5 because the OpenAI project reached its spending limit.
   Arya recorded your agreement in the design file (section 13). Say so now if that is wrong.
4. **Decide on the ACL submission.** `main_acl_submission.tex` builds an anonymous version of the same text: no names, no
   contributions section, line numbers on. Nothing has been submitted. Before submitting:
   - agree on the authors, the venue and its deadline;
   - write the AI-assistance statement. It is commented out at the end of the Ethics Statement, and ACL asks for one;
   - fill in the Responsible NLP checklist.
5. **Review PR #12.**

### The result

Pass 5 used a menu of trip parts and limits that we wrote by hand. Pass 6 has Claude Opus 5.5 write that menu from the
data tables. We compared it with Fixed+, a fixed team given the same tools, a view of the raw data and the same tuning
budget. Valid first plans:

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

### What we can and cannot say

**Can say:**
- The generated schema handles kinds of requests nobody planned for better than Fixed+.
- It does as well there as the menu we wrote by hand.

**Cannot say:**
- That it is better everywhere. Known requests and new limits show no gain.
- That the per-request reader helps, or that recovery improves.
- That pass-6 numbers are better or worse than passes 1-5. The models differ.
- That the *database* schema is dynamic. Only the task schema is.
- That we "trained" anything. No model weights changed.

**Expect these questions:**
- *How solid is it?* Seven requests decide the main result, on one dataset with one team model.
- *Did you change the claim?* Yes. Development showed no gain on familiar requests, so we narrowed the main comparison
  to new parts before the final run. The original comparison (new limits and new parts together) gives +3.6 points
  [+0.6, +7.1].
- *Does pass 5 still hold?* With the newer model, the two pass-5 teams tie on known requests (98.8% each). The pass-5
  gain may depend on the model.

### What changed in the paper

- Pass 6 is in the abstract, introduction, method, results, discussion, limitations, decision log and spend table.
- To stay within 8 pages, the pass-4 policy table and the pass-5 bar chart moved to Appendix F. Some rows of the
  pass-5 table and two pass-4 paragraphs moved to Appendix E.
- `main_reviewed.tex` is the version Yunan Lu commented on. Leave it unchanged.

### Rules and locations

- **Do not rerun or tune on the final 251 requests.** They are spent.
- **Design, amendments and full results:** `experiments/pass6/approach3_dynamic_schema.txt`, sections 12-14.
- **All results in one place:** `experiments/all_results/`. Open `results.html` first. Individual runs for passes 1, 2,
  4, 5 and 6 are CSV files in `runs/`, and 48 published numbers recomputed from them all match.
- **Sriya:** pass 3's individual runs are only in your database. Please export them so that the folder is complete.
- **Saved team states** (checkpoints) are still only on Arya's laptop.
- **Usage:** $31.92 at list prices on Arya's Claude subscription. The project's recorded API total stays $66.56.
- **AWS Bedrock is parked.** Arya has an untested draft, not committed, on the local branch `Arya/pass6-bedrock-backend`.
  No AWS call was made.
- **Tests:** the 84 pass-6 tests passed on 2026-12-31. The full suite was not rerun that day.

## SEM direction (added 2026-12-13): shelved, kept as history

**Update 2026-12-14: Option B chosen (Ayush).**
- No fine-tuning; the ICML 2027 SEM paper is shelved.
- The course final report frames passes 1–5 as a memory-and-state layer (typed PostgreSQL memory, checkpointed state,
  Schema Agent), with SEM as future work.
- `report.md` (repo root) is the source pack for the ACL-style paper.
- Question 1 under "SEM: decisions pending" below is settled by this. The rest of this section is history.

**Decision.** On 2026-12-13 the team (Ayush) chose **SEM, Selective Executable Memory**, as the primary research
direction for an ICML 2027 method paper.
- A generator reads the conversation and the public tool catalog, and writes a typed DSL program: constraints,
  dependencies and abstention conditions.
- The program is compiled once. For each later event it answers VALID (0 LLM calls), BROKEN (repair) or ABSTAIN
  (re-validate).
- The claimed contribution is **training** the generator by execution reward to write abstention conditions, with
  conversation-level certified risk.
- Only offline feasibility work was authorized. Paid calls and training were not.

**Where it stands:**

| Item | Status |
|---|---|
| Revised hypothesis and math (risks, clustered certification, cost objective, three-way ensemble) | Done: `experiments/sem/formulation.txt` |
| Targeted prior art | Done: `experiments/sem/prior_art.txt`. SEED, PAJAMA, Snuba, "User as Code" and El-Yaniv-Wiener CSS already own most pieces. |
| Code: DSL and interpreter, generator, checker, events, solver, baselines B1-B10, calibration, cost model | Done: `recover/sem/`, 52 new tests (41 + 11 for dataset v2), 181 in total |
| Environment | Python 3.12 `.venv`; full database (3,827,360 / 5,047 / 9,551 rows, matching the repo) |
| Calibration feasibility (simulated) | 1% infeasible; 5% needs ~400-800 calibration conversations at true risk delta/2 |
| Simulated headroom (error model = sensitivity map) | Counting compile cost over 20 events, the best certified deployable system is 4.0-8.4% above the gold program (22% at the highest error rate); simulated errors are 20-40x rarer than real ones |
| Real local-model pilot (Qwen2.5-Coder-3B-4bit, 60 conversations) | Systematic errors. A correct program would be ~55% cheaper than always-retrieve; no deployable system is detectably below always-retrieve. |
| Calendar (NATURAL PLAN) through the same DSL | 1000/1000 parsed; recompiled programs agree with the checker on 10,000/10,000 events |
| Model choice | gpt-4o-mini shuts down 2027-01-14 (official). Replacement gpt-6-luna, $0.10/$0.50 per 1M tokens. |
| **Pre-declared rule: run the ≤ $3 paid test?** | **No.** (a) holds, with a caveat: real false-approval rates exceed 5%. (b) not shown. (c) fails on real outputs. (d) holds: ~$4.8 full study. |
| Spend | **$0**; the ledger is empty |

**What to say:**
- We built a certified-selective executable-memory pipeline and tested, before spending, whether learned abstention
  has room to help.
- Under modeled errors, simple ensembles leave little room.
- With a real small model, errors are systematic and no practical system beats always re-validating, although a
  correct program would save ~55%.

**What not to say:**
- That SEM works or beats baselines: it has not been trained.
- That the linearized clustered certification is a new statistical result: it is an elementary reduction applied as
  in Learn-then-Test.
- That the 5% guarantee is achievable at our scale.
- That the local pilot (20 conversations per split, 3B model) generalizes to strong models.
- That in-program abstention is new: SEED prompts it.

**SEM: decisions pending (team):**
1. **Continue, reframe or change venue?** The ICML readiness assessment is below.
2. **Optional ≤ $0.5 descriptive measurement.** Does gpt-6-luna make small random errors, where ensembles suffice,
   or systematic ones, where a generator-competence gap remains? The rule does not recommend it as a headroom test,
   so it needs an explicit decision and cap.
3. **If continuing:** more calibration clusters (several conversations per route, or relaxed route filters), an
   external language source, and a real trained generator, against B1-B10.

### ICML readiness (assessed 2026-12-13)

**Verdict: not at ICML main-track level.** An independent reviewer agent (one LLM read, not a human review) went
through the formulation, prior art, raw results and code before reading our conclusions. The ICML 2027 deadline was
not verified; "6 weeks" assumes the usual late-January date. Its scores:
- Soundness 1/4;
- Presentation 2/4;
- Contribution 1/4;
- **Overall 2/10 (strong reject)**;
- Confidence 4/5.

We agree with the verdict. Main reasons:
1. **No trained method yet.** H-SEM, the paper's only claim, has no evidence.
2. **The real pilot points against the premise.** No deployable system beats always-retrieve. The large gap to a
   correct program is about reading requirements correctly, not about abstention. Best-of-6 selection does not
   recover it, so rejection sampling at small K gives little training signal.
3. **The domain is templated.** 14 kinds with fixed phrasings, and hedges a regex can detect. The 27% of events that
   are requirement changes are abstained on by a hand-written rule. Gold programs are free, yet there is no
   SFT-on-gold baseline.
4. **Novelty is a combination.** SEED, PAJAMA, Snuba, "User as Code", RLEF/ReST-EM, TruthRL and hierarchical conformal
   prediction. The abstain grammar is a small mask a post-hoc classifier can also represent, so the Feng et al.
   objection is structurally hard to answer.
5. **No in-distribution held-out split.** Costs are assumed rather than measured, and no end-to-end replay was run.

**Minimum to become acceptable** (reviewer, endorsed):
- a trained generator, with at least 3 seeds, that closes a material share of the gold gap on an in-distribution
  held-out split with certified risk;
- ablations at matched compute: SFT on gold programs, the same generator without abstention plus a fairly certified
  post-hoc classifier (the H-SEM falsifier), binary-reward RL, and a template parser;
- at least 400-800 calibration conversations;
- an LLM-paraphrased test set;
- measured end-to-end replay.

Compute and money are not the limit:
- about 2.5 h per local iteration, counting generation only (LoRA speed at real sequence lengths was not measured);
- ~$4.8 for the full study.

The reviewer's estimates, which are one LLM reviewer's guesses:
- a positive in-distribution result in ~6 weeks: ~50%;
- one that beats SFT-on-gold and a post-hoc classifier, with a specific benefit from in-program abstention: 10-20%.

**Options for the team:**
- **(a) Continue toward ICML 2027 (high risk).** First step: the optional ≤ $0.5 gpt-6-luna measurement, then SFT on
  gold vs execution-reward training.
- **(b) Reframe as an empirical or negative-result paper** for TMLR or an ICML agents/reliability workshop: "for
  compile-once executable memory, the bottleneck is requirement reading, not abstention". This is publishable from
  current materials plus a paid pilot.
- **(c) A short statistics note** on certifying pooled vs conversation-averaged selective risk under clustering,
  including the path-ordering issue, for a distribution-free uncertainty workshop.
- **(d) Retarget a requirement-program RLVR method** with ternary rewards at ACL/EMNLP Findings, if (a)'s first
  training steps work.

**How to run it:** `GETTING_STARTED.md` section 14. Summary in `experiments/sem/findings.txt`.

**Housekeeping:**
- `.env.example` showed as deleted in one working tree on 2026-12-13; the cause is unknown. A fresh clone has it.
- `setup.sh` now also installs `recover`'s own dependencies (scipy, scikit-learn, pytest, hypothesis) and downloads
  the full database.

## Where things stand

| Area | Status |
|---|---|
| MetaAgent team, checkpoints, replay | Working |
| Memory in PostgreSQL, live prompt app | Working for two travelers; see known problems |
| Second-pass evaluation | Finished and sealed (69 tasks, 251 change points). The split is now exposed, so it cannot be rerun as a test. |
| Corrected acquisition method | Built by Ayush; run only on a scripted stand-in team, not on LLMs |
| Third pass | **Done and sealed 2026-11-16** (150+150 tasks, $14.00). Primary not supported: -0.0010 [-0.0108, +0.0088]. The dependency rule beat every learned and LLM coordinator. See README, "Third pass: held-out test". |
| Pass 4: restaurants; flight + hotel + restaurant | **Done 2026-11-25** (60+60 and 100+100 tasks, $20.97). The rule on memory beat the original team in both domains (J -0.273 and -0.277). See `experiments/pass4/`. |
| Pass 5: Schema Agent vs fixed schema | **Done 2026-11-26** (210 requests × 2 systems, 7 request types, $9.97). The Schema Agent raised valid initial plans from 82.4% to 94.3% (+11.9 points [+6.7, +17.6]). See `experiments/pass5/`. |
| Pass 6: generated task schema | **Done and scored once 2026-12-31** (251 requests × 7 systems). New parts 91.6% → 100% against Fixed+ (+8.4 [+3.6, +14.5]); no gain elsewhere. See "Start here". |
| Course paper | `report/paper/main_revised.tex`, updated with pass 6. Needs pasting into Overleaf. |
| Extended report | `report/report_extended.tex` and `.pdf`, 4 pages: the three approaches compared |
| Final report | Text rewritten in `report/report.tex`; `report/report.pdf` is out of date |
| Offline tests | All pass: **181** (170 in `tests/`, 11 in `MetaAgent/tests/`; 22 for passes 4-5, 52 for SEM), no API calls, rechecked 2026-12-14. Run with `PYTHONPATH=$PWD`, because `recover` is no longer installed into `.venv`. |

## Three approaches compared (added 2026-11-26)

| | 1. Flights only (passes 2-3) | 2. Fixed multi-part teams (pass 4) | 3. Schema Agent (pass 5) |
|---|---|---|---|
| Requests | flights | restaurants only; or flight + hotel + dinner | any mix of the three (7 types) |
| Valid initial plan | 99.3% (pass 2) | 99.2% ; 94.0% | **94.3%** (fixed schema 82.4%) |
| Recovery success (rule) | 96.7% | 99.9% ; 95.1% | 93.2% |
| Decision accuracy (rule) | (probes 100% / 0%) | 92.0% ; 94.6% | 92.8% |
| Recovery loss J (rule) | 0.212 | 0.171 ; 0.149 | 0.195 (fixed schema 0.228) |
| End-to-end success | not recomputed | 99.0% ; 89.3% | **88.7%** (fixed schema 77.4%) |
| Gain over the baseline | J -0.192 vs original team | J -0.273 ; -0.277 vs original team | +11.9 pts valid, +11.3 pts end-to-end vs fixed schema |

In pass 4, the first number is restaurants and the second is trips.

**On flight + hotel requests (pass 5),** the Schema Agent gets 100% valid plans against 93.3% for the fixed schema,
98.3% end-to-end against 87.5%, and recovery loss J 0.139 against 0.230.

**What to say in class:**
- "Memory plus a selective coordinator beats the original team in every domain we tried."
- "A Schema Agent that reads each request first lets one system handle any request mix, with 12 points more valid
  plans."

**What not to say:**
- That the learned coordinator or smart replay selection is why it works. The rule matches or beats the learned
  coordinator.
- That decision-aware selection is better: against a cost-weighted random control it ties or loses.

**Where to find everything.** Full tables are in `experiments/pass4/REPORT.md`, `experiments/pass5/REPORT.md` and
`report/report_extended.pdf`. Deviations are listed in each pass's README:
- the dinner tool bug and its rerun;
- the ledger thread race (duplicate rows, not extra spend);
- the pilot artifacts fixed for both systems;
- the schema-system tool crash and its full rerun.

## Every test we ran (added 2026-12-01)

Short version. Sizes, intervals and file locations are in the README section
[Every test we ran](README.md#every-test-we-ran). Lower J is better.

**1. Flights only (passes 1-3)**

| Test | Size | Result |
|---|---|---|
| First pass (2026-10-24) | 80 + 80 tasks | Primary partly supported; learned and full-history LLM tied. Held-out tasks burned. |
| First-pass ablations | 17-41 cases each | Summarized context lost 12 points on retrieve; single agent 83% valid first plans vs 100%; `gpt-4o` about 14x the cost. |
| Second pass, sealed (2026-11-04) | 69 tasks, 251 changes | Primary supported, later found confounded. J 0.207 vs 0.453 for the existing team. |
| Live app, free-form prompts | 30 prompts, 48 changes | 29/30 understood, 48/48 updates read. J 0.177 vs 0.434; lead over the full-history LLM not clear. |
| Post-seal review (2026-11-06) | Reanalysis only | Acquisition gain confounded; a five-predicate rule matched the learned controller on all 251 changes. |
| Stand-in acquisition (Ayush) | Scripted team, no API | The corrected method runs; not evidence about LLMs. |
| Hard-cases headroom | 480 simulated cases | On paper, learning did not beat the rule (0.186 vs 0.160). No real run followed. |
| Midterm reruns (Sriya, 2026-11-10) | Live app and harness | Firm trip rebooks, flexible continues; three travelers now 1 success, 1 failure. |
| Third-pass pilot | $1.63 | NO-GO (headroom +0.029, needed 0.05). Ran anyway. |
| Third pass, sealed (2026-11-16) | 150 + 150 tasks, 538 changes | Primary not supported (−0.0010 [−0.0108, +0.0088]). Rule J 0.212 vs 0.403; learned +0.080 worse than the rule. |
| Third-pass ablations | 28-69 cases each | None conclusive. |

**2. Flights plus other parts (pass 4, $20.97)**

| Test | Size | Result |
|---|---|---|
| Pilot | 6 histories per domain | 3 problems found and fixed before training. |
| Restaurants only | 59 test tasks, 327 changes | Rule J 0.171 vs 0.428 (−0.273 [−0.330, −0.222]), 99.9% success. |
| Flight + hotel + restaurant | 99 test tasks, 497 changes | Rule J 0.149 vs 0.419 (−0.277 [−0.309, −0.245]), 95.1% success. |
| Replay-selection simulation | CPU only | Tied (dinner) or lost (trip) against cost-weighted random. |

**3. Schema Agent (pass 5, $9.97, not frozen)**

The Schema Agent reads each request and writes the booking schema (parts, fields, nights) that the team, tools and
memory are built from. It is one prompted `gpt-4o-mini` call, not a trained model.

| Test | Size | Result |
|---|---|---|
| Pilots | 3 rounds of 14 requests | 3 harness and prompt bugs fixed for both systems. |
| Schema v1 run | 210 requests | Superseded by a tool crash; all 210 rerun. |
| Fixed schema vs Schema Agent v2 | 210 requests per system, 7 types | Valid plans 82.4% → 94.3% (+11.9 [+6.7, +17.6]); end-to-end 77.4% → 88.7%; recovery J 0.228 → 0.195. Weakness: hotel-only recovery. |

**Offline tests:** 181 pass, no API calls (`PYTHONPATH=$PWD .venv/bin/python -m pytest -q`).

## Midterm plan: show half the project

### Part 1: what is done
1. **The problem.** Two travelers share a flight. One must land by 18:00, the other can accept 21:00. The same delay breaks only one
   plan, and a summary can lose that difference.
2. **The system.** Fixed agent team, saved checkpoints, memory that keeps how firm each requirement is, and a small coordinator choosing
   `continue`, `retrieve_validate` or `revise_validate`.
3. **The baseline comparison** below.
4. **A live demo** of the same delay producing two different decisions.

### Part 2: what is left
5. **The honest finding so far:** memory drove the gain, and a simple rule matched the learned controller.
6. **The open question:** does decision-aware acquisition help once label count and cost are controlled? That is the third-pass test.
7. **Timeline:** the items under "Open items".

## Comparison with the baseline

**Baseline:** the existing team, meaning unmodified MetaAgent behaviour with no memory service and no coordinator. When something changes,
it receives the news and re-runs its normal workflow from Search.

**Our system:** the same fixed agents, plus structured memory and a trained coordinator that picks the first action.

**Sealed second pass,** 251 change points from 69 tasks, lower J is better:

| Measure | Existing team (baseline) | Our system | Change |
|---|---|---|---|
| Valid plan after the change | 93.6% | **96.1%** | +2.5 points |
| Recovery cost (planning runs per change) | 1.56 | **0.67** | **57% lower** |
| Loss J | 0.453 | **0.207** | **54% lower**, difference -0.246 [-0.305, -0.191] |

**Against stronger baselines:**

| System | Success | Cost | J | Our J minus theirs [95%] |
|---|---|---|---|---|
| **Our system** | 96.1% | 0.67 | **0.207** | |
| Empirical oracle (best possible, for reference) | 96.4% | 0.56 | 0.176 | |
| Full-history LLM coordinator | 93.6% | 0.89 | 0.286 | -0.079 [-0.096, -0.061] |
| Living-spec LLM coordinator | 94.4% | 0.93 | 0.289 | -0.082 [-0.100, -0.064] |
| Always retrieve and validate | 97.2% | 1.19 | 0.326 | -0.120 [-0.135, -0.103] |

**Where the improvement comes from:**
- **Less wasted work.** Most of the gain is cost. When a change cannot affect the plan, the system continues at no cost.
- **Better decisions on the key cases.** On probes of the distinguishing fact, it intervened on 100% of broken plans and 0% of still-valid
  ones. The full-history LLM did 78% and 34%.
- **Comparable reliability.** Always retrieving has higher success (97.2%), at nearly double our cost.

**Fresh free-form prompts** (48 changes from 14 tasks, written by us): our system had 93.8% success at $0.00076 per change, against 91.7%
at $0.00232 for the existing team. Its lead over the full-history LLM was **not statistically clear**: -0.037 [-0.117, +0.059].

**Third pass (sealed 2026-11-16),** 538 change points from 150 unseen tasks on new database routes. Lower J is better:

| Measure | Existing team (baseline) | Dependency rule | Learned flat |
|---|---|---|---|
| Valid plan after the change | 92.6% | **96.7%** (+4.1 points [+2.0, +6.4]) | 96.7% |
| Cost per change | $0.00202 | **$0.00109** (46% lower) | $0.00159 (21% lower) |
| Loss J | 0.403 | **0.212** (-0.192 [-0.223, -0.163]) | 0.292 (28% lower) |

Against the stronger baselines, the dependency rule's J minus theirs:

| System | Success | J | Rule's J minus theirs [95%] |
|---|---|---|---|
| Cross-fit oracle (reference) | 96.7% | 0.192 | |
| Full-history LLM coordinator | 92.8% | 0.279 | -0.067 [-0.081, -0.053] |
| Living-spec LLM coordinator | 95.4% | 0.276 | -0.064 [-0.075, -0.052] |
| Always retrieve and validate | 96.7% | 0.363 | -0.151 [-0.162, -0.139] |

- **Memory beats the baseline again on unseen data,** but here the winner is the simple pre-declared rule, not the
  learned controller. The learned flat controller is +0.080 [+0.066, +0.094] J worse than the rule.
- **Cost is in USD per change here,** not planning runs as in pass 2, so the two tables' cost rows are not directly
  comparable.
- **The 28% figure is a point estimate.** The sealed analysis has no interval for learned flat vs the existing team.

Useful figures: `experiments/figures/fig3_tradeoff.png`, `fig4_learned_vs_baselines.png`, `fig6_paired_decisions.png`,
`fig11_live_comparison.png`, and `experiments/review/fig_labels.png`.

### What to say carefully
The comparison above is real, but present it with these limits, because they will come up:

- **Do not credit the learning.** A five-predicate rule, written after the seal, matched the learned controller on all 251 points. The
  improvement comes from memory plus a selective decision.
- **Do not claim decision-aware acquisition is proven.** It passed the pre-registered test (-0.0163 [-0.0200, -0.0124]), but it bought 202
  labels against random's 73 at the 5% budget. Matched on labels, the -0.050 gain there falls to about -0.013. It also tied uncertainty sampling. The third pass,
  at equal cost, found no gain: -0.0010 [-0.0108, +0.0088].
- **Success differences are small.** The strong result is cost. If cost barely matters (lambda below 0.023), always re-validating wins.
- **The baseline was limited.** The existing team ran under recovery limits (8 transitions, one search), and 14 of its 16 failures were
  stalls. Its success is a lower bound. About 90% of its loss gap is cost in any case.
- **Known defects in the sealed run.** Agent-visible file paths named the hidden variant, and the LLM coordinators were not shown the
  booked flights' rows. Both are fixed in current code but not re-measured.
- **Scope.** One domain, template messages, two travelers, three actions, and simulated sessions.

## Demo script

Tested on `main`. Run each trip in its own `chat` session. Each trip costs about half a cent. Use **your own** API key.

```bash
.venv/bin/python -m recover.app chat
```

**Firm trip:**

```text
Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. I must land by 18:00, no exceptions. Diego: My limit is $710 and timing doesn't matter to me.
```

**Flexible trip:**

```text
Ravi and Diego are flying from Denver to Seattle. Ravi: Don't book me anything above $360. Try for 18:00. Anything up to 21:00 still works for me. Diego: My limit is $710 and timing doesn't matter to me.
```

**Same update for both,** using the flight Ravi is on:

```text
Flight <Ravi's flight> is delayed and will now arrive at 20:40.
```

Expected: the firm trip gives `revise_validate` and rebooks Ravi; the flexible trip gives `continue` at $0.

Before presenting:
- Check that `requirements` shows Diego's limit as `23:59` or `null`. A `00:00` limit is now dropped automatically (see known problems).
- Check that Ravi's flight lands before 20:40, so that the update really is a delay.
- Run it once beforehand. LLM output varies, and the flights booked can differ.

## Open items

### Before anything is submitted
These are not done. The team can decide who takes each one.

1. **Rebuild `report/report.pdf`** from Ayush's `report.tex`. The committed PDF is still the older draft.
   ```bash
   cd report && latexmk -pdf report.tex && latexmk -c
   ```
2. **Done 2026-11-07.** ~~Correct the replay cost line and the ledger total~~ in `report/report.tex`, line 83.
   - "about $0.0048 and 12 calls per replay": accepted replays averaged **$0.00216 and 5.6 LLM turns**. The higher cost figure seems to
     include reruns from failed attempts, so either correct it or say that it includes them.
   - "$21.43 in total": the ledger was at **$21.62** on 2026-11-06, plus about $1 of early tests that were never logged.
3. **Done 2026-11-07.** ~~Fix the guide's delay example~~ in `GETTING_STARTED.md`, lines 124, 129 and 130. Change 19:30 to **20:40**. In testing, Ravi's flexible
   flight landed at 20:05, so "delayed to 19:30" moved it earlier.

### Decisions for the third pass
**Done 2026-11-16.** All values were set as in pass 2: J, argmin, random, `gpt-4o-mini`. The pilot gave NO-GO, and
we ran anyway. The run used 150+150 tasks with a $27 preregistered cap and `RECOVER_BUDGET_USD=22`. The audit passed
after a setup fix: `setup.sh` no longer installs `recover` into `.venv`, so run `export PYTHONPATH="$PWD"` before
commands. The original list is kept below for the record.

| Decision | Options |
|---|---|
| `primary_metric` | `J` or `success` |
| `primary_policy` | `deployed` or `argmin` |
| `primary_contrast` | `cost_random` (recommended) or `random` |
| `spending_cap_usd` | Total for train, final and ablations |
| `coordinator_model` | Confirm `gpt-4o-mini` or name a stronger model |
| `go_decision` | The provisional verdict is NO-GO for learned acquisition; confirm whether to run anyway |
| `sample_size_justification` | Confirm from the capped pilot |

Use `recover.heldout`, as section 13 of the guide explains. `experiments/run_pass3.sh` is kept only as a record.

### Passes 4-5 follow-ups (2026-11-26)
- **Add to the final report.** `report/report_extended.tex` has the text and tables.
- **Hotel-only recovery weakness of the Schema Agent.** If it is fixed (for example with a cost-split note), test it in
  a new pass. Do not rescore pass 5.
- **A frozen, pre-registered version of pass 5,** plus an existing-team baseline for mixed requests.
- **Data location.** The data is in Arya's Docker volume: databases `recover_dinner`, `recover_trip`,
  `recover_general_fixed` and `recover_general_schema_v2`. Ledgers are in `data/pass4/` and `data/pass5/`.
- **Deck generator.** It is `presentation/build_deck.js` (pptxgenjs); the deck itself is `presentation/mid_review.pptx`.

### Other
- **Slack feedback on the proposal:** 8.5/10, "see the response on Slack". Not reviewed yet.
- **Hedged-phrase labels:** each person fills in `experiments/hedge_labels_sheet.md` separately, without opening `recover/tasks/hard.py`.
- **Replay data:** the raw data is only in Arya's Docker volume. Share a dump if anyone needs it (guide, section 9).
- **API key:** rotate the course key, because it was pasted in a chat. `.env` is not in git.
- **Budget:** about $2.40 of the course key's $25 is left. The third pass ran on Sriya's key and cost $14.00. Passes 4-5 ran on a new key and cost $30.94 (pass 4 $20.97, pass 5 $9.97). Recorded project total: about $66.56.
- **Replay data:** the third-pass replay data is only in Sriya's Docker volume.

## Known problems

| Problem | Effect | Seen |
|---|---|---|
| **Three travelers failed** | A cancellation did not finish. It warned, but still showed the cancelled flight as the plan. | 1 of 2 tries (the 2026-11-10 retest in `midterm.md`, section 14f, worked); three travelers are essentially untested |
| **Plans are valid, not cheapest** | $1,061 when $732 was possible, and $505 vs $332. Agents are told to pick the cheapest, but nothing scores it. | 3 of the trips checked |
| **"Timing doesn't matter" misread as `00:00`** | Made a good plan look invalid. **Fixed 2026-11-07:** the live app drops a `00:00` arrival limit (`repair_records`); the study encoder is unchanged. | About 1 in 30 trips |
| **Reanalysis rewrote a tracked file** | **Fixed 2026-11-07:** `fig_labels.pdf` is now written without a timestamp, so reruns leave git clean. | Was every run |

Live-demo results were checked by hand on `main`. All other numbers here come from `experiments/results_second_pass.json`,
`experiments/app_eval.json` and Ayush's `experiments/review/pass2_reanalysis.json`.
