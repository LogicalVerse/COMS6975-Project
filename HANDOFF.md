# Project handoff

For Ayush, Sriya and Arya. State of `main` at commit `41979dd`, checked on 2026-11-06 (status of items 2-3 and two known problems updated 2026-11-07). The team decides
what to do with it and with the open items below.

For setup, see [GETTING_STARTED.md](GETTING_STARTED.md). For full results, see [README.md](README.md) and `report/report.tex`.

## Where things stand

| Area | Status |
|---|---|
| MetaAgent team, checkpoints, replay | Working |
| Memory in PostgreSQL, live prompt app | Working for two travelers; see known problems |
| Second-pass evaluation | Finished and sealed (69 tasks, 251 change points). The split is now exposed, so it cannot be rerun as a test. |
| Corrected acquisition method | Built by Ayush; run only on a scripted stand-in team, not on LLMs |
| Third pass | **Done and sealed 2026-11-16** (150+150 tasks, $14.00). Primary not supported: -0.0010 [-0.0108, +0.0088]. The dependency rule beat every learned and LLM coordinator. See README, "Third pass: held-out test". |
| Final report | Text rewritten in `report/report.tex`; `report/report.pdf` is out of date |
| Offline tests | All pass (107 after the 2026-11-07 fixes), no API calls |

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

### Other
- **Slack feedback on the proposal:** 8.5/10, "see the response on Slack". Not reviewed yet.
- **Hedged-phrase labels:** each person fills in `experiments/hedge_labels_sheet.md` separately, without opening `recover/tasks/hard.py`.
- **Replay data:** the raw data is only in Arya's Docker volume. Share a dump if anyone needs it (guide, section 9).
- **API key:** rotate the course key, because it was pasted in a chat. `.env` is not in git.
- **Budget:** about $2.40 of the course key's $25 is left. The third pass ran on Sriya's key and cost $14.00.
- **Replay data:** the third-pass replay data is only in Sriya's Docker volume.

## Known problems

| Problem | Effect | Seen |
|---|---|---|
| **Three travelers failed** | A cancellation did not finish. It warned, but still showed the cancelled flight as the plan. | 1 of 1 tries; three travelers are essentially untested |
| **Plans are valid, not cheapest** | $1,061 when $732 was possible, and $505 vs $332. Agents are told to pick the cheapest, but nothing scores it. | 3 of the trips checked |
| **"Timing doesn't matter" misread as `00:00`** | Made a good plan look invalid. **Fixed 2026-11-07:** the live app drops a `00:00` arrival limit (`repair_records`); the study encoder is unchanged. | About 1 in 30 trips |
| **Reanalysis rewrote a tracked file** | **Fixed 2026-11-07:** `fig_labels.pdf` is now written without a timestamp, so reruns leave git clean. | Was every run |

Live-demo results were checked by hand on `main`. All other numbers here come from `experiments/results_second_pass.json`,
`experiments/app_eval.json` and Ayush's `experiments/review/pass2_reanalysis.json`.
