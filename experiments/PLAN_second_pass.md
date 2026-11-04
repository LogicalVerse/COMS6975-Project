# Second-pass plan (written 2026-11-04, before any second-pass result exists)

Goal: replace the first pass's exploratory primary result with a clean one. Results of the first pass stay in
`results_first_pass.*`; the second pass uses its own database (`recover2`) and data folder (`data/pass2`).

## Items
1. **Encoder.** Cause found on train data: the model sometimes writes unquoted ids (`[e7]`), the JSON fails to parse
   and the whole session is silently dropped. Fix with JSON mode, id repair, a retry, and explicit strength rules.
2. **Unfinished recoveries.** Cause found on train traces (105 of 105 failures did not finish): agents re-derive limits
   independently and disagree, so plans bounce until the step limit. Fix: Search publishes one `REQUIREMENTS` block,
   Planner and Verifier use it verbatim. H raised from 6 to 8.
3. **Selection overhead.** CPU time is charged to the acquisition budget at a declared $0.05 per CPU-hour, with a
   sensitivity run at $5 per CPU-hour.
4. **Seeds, dev split, intervals.** 20 seeds; 25% of train tasks (by route) form a dev split used for hyperparameter
   selection; intervals resample both tasks and seeds.
5. **Clean evaluation.** The 80 first-pass held-out tasks are burned and never used again. The 69 unused held-out
   routes form the `final` split. Stages touching `final` refuse to run until a freeze manifest exists and matches the
   code, and the final analysis can only run once.
6. **Report in README.**

## Order (each step gates the next)
1. Implement everything offline; tests pass.
2. Validate encoder and team fixes on train tasks only.
3. Run all 80 train tasks; tune on dev; freeze (`manifest_freeze2.json`).
4. Run the `final` split and the sealed analysis exactly once.
5. Report results as they come out, including nulls.

## Pre-declared primary analysis
- Contrast: decision-aware minus random acquisition.
- Controller: flat. Memory: the frozen encoder.
- Estimand: mean held-out J over the budget fractions below 1.0 (at 1.0 all strategies hold the same labels).
- Interval: 95% two-way bootstrap over source tasks and acquisition seeds.
- Supported only if the whole interval is below zero. Everything else is secondary and not multiplicity-corrected.
- Outcome: full success, unless the existing team has fewer than 5 pilot successes.

## Budget
Spending cap raised from $15 to $20. Expected second-pass cost: $7-9, including validation runs.

## Out of scope
Context, single-agent and gpt-4o ablations are not rerun; those remain first-pass results.

## Figures (chosen before any final result exists)
All are static PNG + PDF in `experiments/figures/` with a CSV of the plotted numbers, built only from saved results, so
drawing or redrawing them costs nothing.

| # | Figure | Question it answers | Form |
|---|---|---|---|
| 1 | Learning curves | Does decision-aware acquisition learn faster? (primary) | Lines: J vs budget, 4 strategies, seed band; encoder and gold panels |
| 2 | Acquisition effects | How big is the effect, with uncertainty? | Forest: decision minus each strategy, by controller |
| 3 | Success vs cost | Which systems give the best trade-off? | Scatter with constant-J lines |
| 4 | Learned vs baselines | Does the learned controller beat practical systems? | Forest: J difference with 95% interval |
| 5 | Best action by change | Is there anything to learn? (headroom) | Stacked bars: oracle action mix per change type |
| 6 | Paired decisions | Does memory keep the distinction that matters? | Heatmap: share intervening when the plan is broken vs still valid |
| 7 | Success by change type | Where does each system fail? | Heatmap: systems x change types |
| 8 | Encoder accuracy | What did the encoder fix change? | Dumbbell: first vs second pass per field |
| 9 | Recovery success | What did the shared requirements fix change? | Paired bars: first vs second pass |
| 10 | First-pass ablations | Do context and team structure matter? | Forest, labelled first-pass |

Order: save the per-seed and per-context data the figures need (before the freeze), add `recover/figures.py`, test it
offline, then render after the final analysis and embed in the README. No extra API runs are needed.

## Automation
`experiments/autopilot.sh` runs the remaining steps unattended. It only unlocks the final split if every gate in
`experiments/check_gates.py` passes: 95% valid plans, no history without memory, 90% encoder strength accuracy, 90%
restore validity, 95% of recoveries finishing, and a positive oracle gap. Thresholds were set before seeing training results.

## Change after the first gate failure (training data only; the final split was untouched)
The first full training run failed the two "recoveries finish" gates (about 89%, needed 95%). Cause: in 122 of 130 failures the
team's own REQUIREMENTS line misread a limit (for example a stretchable budget as firm), while the memory records were 97-100%
accurate and unused by the actions. Fix: `retrieve_validate` and `revise_validate` now give every agent the hard limits from
memory, with any requirement update applied. The existing-team baseline gets no memory. Thresholds were not changed.

## Second change after a gate failure (training data only; the final split was untouched)
The next run passed revise (96.8%) but missed retrieve (93.9%). Cause: gpt-4o-mini re-compared numbers by hand ("$210 exceeds
$240", "03:29 misses 09:00") and asked for repeat searches of an unchanged table. Fixes, applied to every recovery run including
the existing-team baseline: the change notice says printed candidates already satisfy their limits and check_plan decides, and the
runner refuses a repeat search within a recovery. Thresholds were not changed. Spending cap raised from $20 to $23.
