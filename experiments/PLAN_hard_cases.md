# Hard-cases study (design written 2026-11-05, before any result from these cases)

## Why redesign
In the sealed second pass, the learned flat controller matched a simple hand-written rule on all 251 final change points.
Our predicates already computed "is this plan broken?", so nothing was left to learn. A new study must use cases where the best
first action cannot be read off one stored fact.

## Claims this study can test
1. **Learning beats the best hand-written rule** on J, on unseen tasks.
2. **Decision-aware acquisition beats uncertainty sampling** at small budgets.
Either can fail, and failure gets reported. The second-pass results stand regardless.

## Case families
| Family | What is hard | Who should cope |
|---|---|---|
| `hedged` | "I really should land by 09:00": firm or flexible is unclear from the text | Needs base rates per phrase, weighed against the cost of asking |
| `superseded` | A later message changes a requirement, sometimes from someone without authority to change it | Needs order-dependent memory, which gives the Mealy controller a fair test |
| `cascade` | Three travelers with must-fly links, so a change to one flight breaks someone else's limit | Needs group reasoning |
| `no_alternative` | After the change no valid plan exists, so rebooking only wastes money | A control that a rule should handle |

## New actions
- `clarify`: ask the affected traveler. A scripted user answers from the hidden spec, and the question has a declared interruption cost.
- `escalate`: stop and tell the user no valid plan exists. It counts as success only when none exists.

## Baselines
- A **hand-written rule, fixed before any outcome is seen.** Best written by a teammate who has not read the generator.
- Full-history and living-spec LLM coordinators, the existing team, always-X rules, and the oracle.

## The circularity risk
If we author how often a hedged phrase is firm, a learner that recovers those rates only proves we wrote them. Base rates must come
from outside: **each of us labels the phrases independently, before seeing the generator's values,** or we collect outside labels.
The rates in `recover/tasks/hard.py` are placeholders until then, and results using them must be labelled as such.

Worker reliability is the other learnable signal, and it is measured rather than authored.

## Protocol
Same as the second pass: tune on training data, gates set in advance, a freeze, and one sealed run on unseen routes. Database routes
are already split: about 1,000 training-side and 940 final-side. All new work uses training-side routes until the freeze.

## Stages
1. Free: generator, tests and a paper estimate of headroom. **Stop if a rule ties on paper.**
2. Small real pilot on training routes.
3. Full run, which needs new credit.

## Stage 1 result (2026-11-05): the gate did not pass, so no pilot was run
Simulated outcomes on 480 training-side cases (365 fit, 115 scored), lower J is better. No API calls. See `hard_cases_headroom.json`.

| Family | Hand rule | Learned | Best any observable policy could do |
|---|---|---|---|
| hedged | 0.213 | 0.243 | 0.146 |
| superseded | 0.127 | 0.211 | 0.117 |
| cascade | 0.188 | 0.171 | 0.171 |
| no_alternative | 0.125 | 0.125 | 0.125 |
| all | 0.160 | 0.186 | 0.138 |

- The rule beat the learner overall, and more training data did not close the gap (0.198 at 40 cases, 0.186 at 365).
- Almost all the remaining headroom is in `hedged`, the one family whose base rates are authored placeholders. The upper bound is
  optimistic, because it picks the best action per pattern on the scored cases themselves.
- Caveats: one author wrote both the rule and the generator, which favours the rule. Fixed 96% worker success removes any real worker
  variation, which disfavours the learner. `clarify` and `escalate` were simulated, not built.

What this shows: when requirements are observable and outcomes follow from them, code beats learning. Learning can only add value
where the answer is statistical. That means human ambiguity, using real labels, or measured worker reliability.
