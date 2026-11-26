# Pass 5: coordinator only (fixed schema) vs Schema Agent + coordinator

Same 210 requests for both systems: 7 request types x 30, each on an unseen route from the TravelPlanner database, with 2 travelers and up to 2 changes. The recovery coordinator is the same pre-declared rule in both. Every change point was replayed with every first action (retrieve and revise twice each).

## Overall

| Metric | Coordinator only (fixed schema) | Schema Agent + coordinator |
|---|---|---|
| Requests | 210 | 210 |
| Initial plan valid (task success) | 82.4% | 94.3% |
| Booked exactly the requested parts (scope) | 82.9% | 94.8% |
| Over-booked (booked something not asked for) | 2.4% | 0.9% |
| Under-booked (missed a requested part) | 14.8% | 4.3% |
| Constraint satisfaction | 90.7% | 97.4% |
| End-to-end success (valid plan, then recovered) | 77.4% | 88.7% |
| Setup cost per request (schema + memory + plan) | $0.00230 | $0.00200 |
| of which Schema Agent | $0.00000 | $0.00010 |
| Planning time per request | 95.1s | 19.2s |
| Planning tokens per request | 12786 | 10794 |
| Change points scored | 293 | 332 |
| Recovery success (rule coordinator) | 93.2% | 93.2% |
| Decision accuracy (rule coordinator) | 92.8% | 92.8% |
| Intervention accuracy (rule coordinator) | 99.3% | 99.1% |
| Recovery loss J (rule coordinator) | 0.228 | 0.195 |
| Recovery cost per change (rule coordinator) | $0.00100 | $0.00080 |
| Recovery J: always retrieve / always revise | 0.400 / 0.492 | 0.333 / 0.407 |
| Recovery J: oracle (reference) | 0.193 | 0.159 |
| Memory: requirement found / firmness right | 100.0% / 98.6% | 100.0% / 97.6% |
| Schema Agent: parts exactly right | n/a | 98.1% |
| LLM spend (ledger) | $3.65 | $2.99 |

## By request type

| Request type | Valid plan: fixed / schema | Scope exact: fixed / schema | Over-booked: fixed / schema | End-to-end: fixed / schema | Recovery J (rule): fixed / schema | Decision acc.: fixed / schema | Setup $: fixed / schema |
|---|---|---|---|---|---|---|---|
| Flight only | 86.7% / 86.7% | 86.7% / 86.7% | 3.3% / 6.7% | 81.7% / 85.8% | 0.205 / 0.116 | 93.3% / 97.7% | $0.0023 / $0.0018 |
| Hotel only | 73.3% / 90.0% | 73.3% / 90.0% | 3.3% / 0.0% | 66.7% / 70.8% | 0.242 / 0.410 | 85.2% / 68.6% | $0.0020 / $0.0017 |
| Dinner only | 90.0% / 90.0% | 90.0% / 90.0% | 0.0% / 0.0% | 84.2% / 84.2% | 0.240 / 0.190 | 94.4% / 92.6% | $0.0023 / $0.0019 |
| Flight + hotel | 93.3% / 100.0% | 93.3% / 100.0% | 3.3% / 0.0% | 87.5% / 98.3% | 0.230 / 0.139 | 90.9% / 95.9% | $0.0021 / $0.0019 |
| Flight + dinner | 96.7% / 96.7% | 100.0% / 100.0% | 0.0% / 0.0% | 93.3% / 92.5% | 0.286 / 0.250 | 96.1% / 96.1% | $0.0024 / $0.0021 |
| Hotel + dinner | 43.3% / 100.0% | 43.3% / 100.0% | 6.7% / 0.0% | 36.7% / 93.3% | 0.332 / 0.210 | 81.8% / 91.7% | $0.0021 / $0.0020 |
| Flight + hotel + dinner | 93.3% / 96.7% | 93.3% / 96.7% | 0.0% / 0.0% | 91.7% / 95.8% | 0.122 / 0.105 | 98.0% / 100.0% | $0.0026 / $0.0024 |

## Paired differences (Schema Agent minus fixed; 95% bootstrap interval over requests)

- schema - fixed: valid: +0.119 [+0.067, +0.176] (n=210)
- schema - fixed: overbooked: -0.014 [-0.038, +0.009] (n=210)
- schema - fixed: underbooked: -0.105 [-0.157, -0.057] (n=210)
- schema - fixed: scope_exact: +0.119 [+0.067, +0.176] (n=210)
- schema - fixed: end_to_end: +0.113 [+0.062, +0.171] (n=210)
- schema - fixed: setup_usd: -0.000 [-0.000, -0.000] (n=210)
- schema - fixed: seconds: -75.940 [-173.606, -2.057] (n=210)
- schema - fixed: recovery J (rule coordinator): -0.030 [-0.059, -0.004] (n=154)
- schema - fixed: recovery success (rule coordinator): -0.002 [-0.026, +0.026] (n=154)
- schema - fixed: recovery usd (rule coordinator): -0.000 [-0.000, -0.000] (n=154)
- schema - fixed: recovery decision_correct (rule coordinator): +0.000 [-0.026, +0.029] (n=154)
- schema - fixed: recovery intervention_correct (rule coordinator): -0.003 [-0.010, +0.000] (n=154)

Integrity: flagged agent tool calls fixed 0 of 2765, schema 0 of 2940. Infrastructure errors: fixed none, schema none.
