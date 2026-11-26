# Pass 4 results: dinner and trip domains

Decision accuracy: the chosen first action is a best action for that change (lowest mean loss over the banked replicates). Intervention accuracy: the system acts exactly when the change broke the plan. Task success: the final plan meets every hidden hard requirement. Loss J = failure + 0.25 x cost relative to a median planning run (lower is better).

## Restaurants only (dinner)

- Training: 60 tasks, 332 change points, 1660 replay outcomes. Test (held out): 59 tasks, 327 change points.
- Initial plans valid: train 119/120, test 117/118. Share of test changes that broke the plan: 48.0%.
- Memory encoder on test histories: requirement found 100.0%, firmness right 100.0%, value right 100.0%.

| System | Decision accuracy | Intervention accuracy | Task success | Cost per change | Loss J |
|---|---|---|---|---|---|
| Oracle (reference, not deployable) | 96.0% | 100.0% | 99.7% | $0.00100 | 0.165 |
| Dependency rule on memory | 92.0% | 100.0% | 99.9% | $0.00100 | 0.171 |
| Learned coordinator (trained on replays) | 88.7% | 94.5% | 94.3% | $0.00090 | 0.205 |
| Full-history LLM coordinator | 39.1% | 69.7% | 98.8% | $0.00160 | 0.279 |
| Always retrieve and validate | 8.0% | 48.0% | 98.8% | $0.00180 | 0.314 |
| Always revise and validate | 40.1% | 48.0% | 99.9% | $0.00210 | 0.360 |
| Existing team (MetaAgent, no memory) | n/a | 48.0% | 93.9% | $0.00220 | 0.428 |
| Always continue | 52.0% | 52.0% | 52.0% | $0.00000 | 0.480 |

Paired differences (first minus second; 95% interval, bootstrap over test tasks):

| Comparison | Loss J | Task success | Decision accuracy |
|---|---|---|---|
| dependency_rule - existing_team | -0.273 [-0.330, -0.222] | +0.071 [+0.033, +0.116] | n/a |
| learned_flat - existing_team | -0.240 [-0.303, -0.188] | +0.020 [-0.024, +0.072] | n/a |
| learned_flat - dependency_rule | +0.032 [+0.020, +0.044] | -0.051 [-0.071, -0.031] | -0.031 [-0.048, -0.017] |
| dependency_rule - always_retrieve_validate | -0.150 [-0.182, -0.128] | +0.015 [-0.001, +0.041] | +0.850 [+0.785, +0.907] |
| learned_flat - oracle_cross_fit | +0.038 [+0.026, +0.050] | -0.049 [-0.068, -0.031] | -0.069 [-0.102, -0.038] |
| dependency_rule - oracle_cross_fit | +0.006 [+0.002, +0.009] | +0.001 [+0.000, +0.004] | -0.038 [-0.073, -0.007] |
| dependency_rule - full_history_llm | -0.117 [-0.151, -0.093] | +0.015 [-0.001, +0.041] | +0.549 [+0.480, +0.619] |
| learned_flat - full_history_llm | -0.085 [-0.122, -0.055] | -0.035 [-0.064, -0.003] | +0.518 [+0.452, +0.588] |

Decision accuracy by change type (rule / learned / oracle):

- closed (n=65): 90.8% / 90.8% / 95.4%
- cuisine (n=38): 81.6% / 52.6% / 92.1%
- price (n=132): 93.9% / 93.9% / 97.7%
- rating (n=92): 94.6% / 94.6% / 95.7%

Which replays to buy (simulated on the train bank at equal spend; held-out loss J averaged over budgets 5%, 10%, 20%, 35%, 50%, 75% of $2.58; 10 seeds):

| Strategy | Mean held-out J |
|---|---|
| passive | 0.4309 |
| random | 0.2218 |
| cost_random | 0.2081 |
| uncertainty | 0.2207 |
| decision_aware | 0.2066 |

- decision_aware - random: -0.015 [-0.025, -0.004]
- decision_aware - cost_random: -0.002 [-0.007, +0.004]
- decision_aware - uncertainty: -0.014 [-0.021, -0.007]
- decision_aware - passive: -0.224 [-0.247, -0.199]

Learned coordinator reads: aff_avoid_must, aff_budget_strict, aff_rating_mandatory, any_dessert, any_outdoor, any_quiet, any_window, any_wine, chg_closed, cuisine_hits_must, hits_two, plan_shared, price_over_limit, rating_below_limit, relayed_statement.
Integrity: 0 flagged of 6149 agent tool calls.
Spend (this domain's ledger): $7.61.

## Flight + hotel + restaurant (trip)

- Training: 98 tasks, 489 change points, 2445 replay outcomes. Test (held out): 99 tasks, 497 change points.
- Initial plans valid: train 187/200, test 188/200. Share of test changes that broke the plan: 31.2%.
- Memory encoder on test histories: requirement found 99.4%, firmness right 98.8%, value right 98.7%.

| System | Decision accuracy | Intervention accuracy | Task success | Cost per change | Loss J |
|---|---|---|---|---|---|
| Oracle (reference, not deployable) | 98.6% | 98.8% | 97.2% | $0.00090 | 0.129 |
| Dependency rule on memory | 94.6% | 100.0% | 95.1% | $0.00090 | 0.149 |
| Learned coordinator (trained on replays) | 82.9% | 87.5% | 84.5% | $0.00060 | 0.218 |
| Full-history LLM coordinator | 36.2% | 57.6% | 93.9% | $0.00190 | 0.269 |
| Always retrieve and validate | 4.8% | 31.2% | 97.4% | $0.00230 | 0.279 |
| Always revise and validate | 25.8% | 31.2% | 88.4% | $0.00300 | 0.445 |
| Existing team (MetaAgent, no memory) | n/a | 31.2% | 91.8% | $0.00310 | 0.419 |
| Always continue | 69.4% | 68.8% | 68.8% | $0.00000 | 0.312 |

Paired differences (first minus second; 95% interval, bootstrap over test tasks):

| Comparison | Loss J | Task success | Decision accuracy |
|---|---|---|---|
| dependency_rule - existing_team | -0.277 [-0.309, -0.245] | +0.040 [+0.011, +0.068] | n/a |
| learned_flat - existing_team | -0.211 [-0.251, -0.171] | -0.061 [-0.101, -0.021] | n/a |
| learned_flat - dependency_rule | +0.066 [+0.049, +0.084] | -0.101 [-0.129, -0.076] | -0.112 [-0.141, -0.086] |
| dependency_rule - always_retrieve_validate | -0.131 [-0.147, -0.114] | -0.021 [-0.040, -0.004] | +0.903 [+0.860, +0.939] |
| learned_flat - oracle_cross_fit | +0.084 [+0.065, +0.104] | -0.120 [-0.148, -0.093] | -0.148 [-0.178, -0.121] |
| dependency_rule - oracle_cross_fit | +0.018 [+0.006, +0.030] | -0.018 [-0.034, -0.004] | -0.036 [-0.054, -0.018] |
| dependency_rule - full_history_llm | -0.123 [-0.144, -0.104] | +0.016 [-0.002, +0.035] | +0.583 [+0.527, +0.640] |
| learned_flat - full_history_llm | -0.057 [-0.085, -0.031] | -0.085 [-0.117, -0.054] | +0.471 [+0.413, +0.530] |

Decision accuracy by change type (rule / learned / oracle):

- dinner_closed (n=30): 93.3% / 93.3% / 96.7%
- dinner_cuisine (n=46): 93.5% / 47.8% / 97.8%
- dinner_price (n=66): 100.0% / 100.0% / 100.0%
- flight_cancel (n=13): 92.3% / 0.0% / 100.0%
- flight_delay (n=161): 95.0% / 93.7% / 98.8%
- flight_fee (n=27): 92.6% / 91.9% / 100.0%
- hotel_cancel (n=20): 100.0% / 20.0% / 100.0%
- hotel_price (n=102): 96.1% / 95.3% / 99.0%
- hotel_rule (n=32): 78.1% / 59.4% / 93.8%

Which replays to buy (simulated on the train bank at equal spend; held-out loss J averaged over budgets 5%, 10%, 20%, 35%, 50%, 75% of $5.21; 10 seeds):

| Strategy | Mean held-out J |
|---|---|
| passive | 0.3058 |
| random | 0.2273 |
| cost_random | 0.1998 |
| uncertainty | 0.2326 |
| decision_aware | 0.2148 |

- decision_aware - random: -0.013 [-0.017, -0.007]
- decision_aware - cost_random: +0.015 [+0.011, +0.019]
- decision_aware - uncertainty: -0.018 [-0.032, -0.006]
- decision_aware - passive: -0.091 [-0.098, -0.085]

Learned coordinator reads: aff_avoid_must, aff_budget_strict, aff_deadline_mandatory, aff_pet_must, any_breakfast, any_parking, any_quiet, any_view, chg_dinner_closed, chg_dinner_price, chg_flight_cancel, chg_flight_fee, chg_hotel_cancel, chg_hotel_price, chg_hotel_rule, cuisine_hits_must, delay_after_limit, delay_after_pref, hits_shared, relayed_statement, rule_hits_pet, rule_hits_pet_must, total_over_budget, total_over_limit.
Integrity: 0 flagged of 8664 agent tool calls.
Spend (this domain's ledger): $13.36.
