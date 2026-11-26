# Pass 5: coordinator only (fixed schema) vs Schema Agent + coordinator

Same 210 requests for both systems: 7 request types x 30, each on an unseen route from the TravelPlanner database, with 2 travelers and up to 2 changes. The recovery coordinator is the same pre-declared rule in both. Every change point was replayed with every first action (retrieve and revise twice each).

## Overall

| Metric | Coordinator only (fixed schema) | Schema Agent + coordinator |
|---|---|---|
| Requests | 210 | 210 |
| Initial plan valid (task success) | 82.4% | 93.8% |
| Booked exactly the requested parts (scope) | 82.9% | 93.8% |
| Over-booked (booked something not asked for) | 2.4% | 0.9% |
| Under-booked (missed a requested part) | 14.8% | 5.2% |
| Constraint satisfaction | 90.7% | 96.5% |
| End-to-end success (valid plan, then recovered) | 77.4% | 88.7% |
| Setup cost per request (schema + memory + plan) | $0.00230 | $0.00200 |
| of which Schema Agent | $0.00000 | $0.00010 |
| Planning time per request | 95.1s | 20.7s |
| Planning tokens per request | 12786 | 10757 |
| Change points scored | 293 | 331 |
| Recovery success (rule coordinator) | 93.2% | 93.8% |
| Decision accuracy (rule coordinator) | 92.8% | 92.8% |
| Intervention accuracy (rule coordinator) | 99.3% | 99.1% |
| Recovery loss J (rule coordinator) | 0.229 | 0.190 |
| Recovery cost per change (rule coordinator) | $0.00100 | $0.00080 |
| Recovery J: always retrieve / always revise | 0.401 / 0.493 | 0.346 / 0.403 |
| Recovery J: oracle (reference) | 0.193 | 0.170 |
| Memory: requirement found / firmness right | 100.0% / 98.6% | 100.0% / 97.6% |
| Schema Agent: parts exactly right | n/a | 98.6% |
| LLM spend (ledger) | $3.65 | $3.33 |

## By request type

| Request type | Valid plan: fixed / schema | Scope exact: fixed / schema | Over-booked: fixed / schema | End-to-end: fixed / schema | Recovery J (rule): fixed / schema | Decision acc.: fixed / schema | Setup $: fixed / schema |
|---|---|---|---|---|---|---|---|
| Flight only | 86.7% / 93.3% | 86.7% / 93.3% | 3.3% / 6.7% | 81.7% / 91.7% | 0.206 / 0.137 | 93.3% / 97.8% | $0.0023 / $0.0017 |
| Hotel only | 73.3% / 93.3% | 73.3% / 93.3% | 3.3% / 0.0% | 66.7% / 75.0% | 0.243 / 0.398 | 85.2% / 70.3% | $0.0020 / $0.0017 |
| Dinner only | 90.0% / 90.0% | 90.0% / 90.0% | 0.0% / 0.0% | 84.2% / 85.0% | 0.240 / 0.182 | 94.4% / 92.6% | $0.0023 / $0.0021 |
| Flight + hotel | 93.3% / 100.0% | 93.3% / 100.0% | 3.3% / 0.0% | 87.5% / 97.5% | 0.230 / 0.151 | 90.9% / 98.0% | $0.0021 / $0.0019 |
| Flight + dinner | 96.7% / 80.0% | 100.0% / 80.0% | 0.0% / 0.0% | 93.3% / 77.5% | 0.286 / 0.226 | 96.1% / 97.7% | $0.0024 / $0.0022 |
| Hotel + dinner | 43.3% / 100.0% | 43.3% / 100.0% | 6.7% / 0.0% | 36.7% / 95.0% | 0.332 / 0.187 | 81.8% / 89.6% | $0.0021 / $0.0019 |
| Flight + hotel + dinner | 93.3% / 100.0% | 93.3% / 100.0% | 0.0% / 0.0% | 91.7% / 99.2% | 0.123 / 0.110 | 98.0% / 98.2% | $0.0026 / $0.0022 |

## Paired differences (Schema Agent minus fixed; 95% bootstrap interval over requests)

- schema - fixed: valid: +0.114 [+0.052, +0.176] (n=210)
- schema - fixed: overbooked: -0.014 [-0.038, +0.009] (n=210)
- schema - fixed: underbooked: -0.095 [-0.152, -0.043] (n=210)
- schema - fixed: scope_exact: +0.110 [+0.048, +0.171] (n=210)
- schema - fixed: end_to_end: +0.113 [+0.053, +0.173] (n=210)
- schema - fixed: setup_usd: -0.000 [-0.000, -0.000] (n=210)
- schema - fixed: seconds: -74.444 [-172.119, -0.722] (n=210)
- schema - fixed: recovery J (rule coordinator): -0.044 [-0.076, -0.015] (n=152)
- schema - fixed: recovery success (rule coordinator): +0.013 [-0.015, +0.043] (n=152)
- schema - fixed: recovery usd (rule coordinator): -0.000 [-0.000, -0.000] (n=152)
- schema - fixed: recovery decision_correct (rule coordinator): +0.013 [-0.020, +0.046] (n=152)
- schema - fixed: recovery intervention_correct (rule coordinator): -0.003 [-0.016, +0.007] (n=152)

Integrity: flagged agent tool calls fixed 0 of 2765, schema 0 of 2953. Infrastructure errors: fixed none, schema none.
