# Final project report: source pack for the ACL-style paper

**COMS 6975, Agentic Capability and Reliability, Fall 2026**
Ayush Verma (av3334), Arya Shidore (as7870), Sriya Rallabandi (sr4326)

This file holds everything needed to write the final report as an ACL-style research paper in LaTeX:
- the story;
- the architecture, both what was built and the full vision;
- every result with its interval;
- the literature;
- the appendices.

Every number comes from the repository: `report/final_report.tex`, `experiments/**/results*.json`,
`experiments/sem/feasibility_summary.json` and `experiments/sem/findings.txt`. Part 0 is the brief for whoever (human
or LLM) writes the LaTeX.

---

> **Update, 2026-12-31.** This source pack covers passes 1-5 only. The paper has since been written and includes pass 6,
> the generated task schema. For current text and numbers, use `report/paper/main_revised.tex` and
> `experiments/pass6/approach3_dynamic_schema.txt`, section 14.

## Part 0. Writer's brief (read first)

### 0.1 Format
- **Template:** the ACL LaTeX template (`acl.sty` from github.com/acl-org/acl-style-files), two columns, non-anonymous
  (`\usepackage[final]{acl}`). Authors are the three names and UNIs above.
- **Length:** at most **8 pages of main content**. References, the Limitations section, the Ethics statement and the
  appendices do not count. ACL requires a section titled **Limitations** after the Conclusion.
- **Required sections, in this order:**
  1. Abstract.
  2. Introduction, holding the Motivation and the Contributions.
  3. Related Work (literature review).
  4. System Architecture.
  5. Methodology (evaluation method).
  6. Results.
  7. Discussion and Vision.
  8. Conclusion.
  9. Limitations.
  10. Ethics statement.
  11. References.
  12. Appendices, including an **Architecture appendix**.
- **Figures:**
  - Redraw the two Mermaid diagrams in §4 and §9 as TikZ, or as one clean figure each.
  - Existing plots are listed in Appendix F with their repository paths. Use them, don't invent new plots.

### 0.1b Files given to the writer together with this one
- `report/final_report.tex`. It holds the 35-row decision log, the commit record, the detailed contribution table and
  ready-made TikZ figures (architecture, counterfactual replay, Part 3). Copy them from there.
- The figure files listed in Appendix F.

### 0.2 Hard rules (do not break these)
1. **No new numbers.**
   - Use only numbers in this file, and copy them exactly with their 95% intervals.
   - Never round an interval so that it changes whether it includes zero.
   - If a number is needed and missing, leave `[TODO]`.
2. **No invented citations.** Cite only the references in §12, with the details given there. The extra references
   listed for the vision section (§12.2) must be checked by the team before submission.
3. **Built versus proposed:** keep them apart.
   - Sections 4–8 describe what was **built and measured**.
   - The **vision** (§9, dynamic executable memory schemas) is labelled as proposed or future work and never mixed into
     the results.
4. **Keep the negative result.** The learning hypothesis was not supported. That is a strength of the paper, not
   something to hide. The midterm was graded highly partly because it was this honest.
5. **"Dynamic schema" means the task schema,** not the database schema.
   - The Schema Agent decides the schema of each *task*: which parts, which fields per traveler, how many nights.
   - The PostgreSQL tables are fixed and generic by design (§4.4). Never write that the system creates or alters
     database tables at run time.
6. **Name the model and the domain** whenever claiming a gain: `gpt-4o-mini`, TravelPlanner sandbox data. Do not claim
   generality to "any multi-agent system". Write that the layer is *designed* to be domain-general and was *evaluated*
   in travel planning.
7. **Tone:** plain, specific, evidence-first. Avoid "novel", "groundbreaking" and "state of the art". Write "lowers
   recovery loss by 0.246 [−0.305, −0.191]", not "dramatically improves".

### 0.3 What made the midterm strong: our reading (keep doing all of it)

We have no grader comments; this is our analysis of the paper. The graded midterm (`Learning What to Remember and When to Intervene in Multi-Agent Systems (1).pdf`, 6 pages plus
references) did these things. In the copy shared with us, the title, "Methodology", "Example walkthrough", the
cost-accounting table caption, "Our limited API budget" and "Tests needed for a stronger paper" are highlighted.

1. **One sharp research question, in bold.** "At equal acquisition cost, can selectively replaying past executions
   learn compact memory and recovery policies more efficiently than passive collection, random replay, or uncertainty
   sampling?"
2. **Separating demonstrated from hypothesized claims.** "The demonstrated contribution is replay reuse and a measured
   recovery-efficiency trade-off. The intended acquisition and memory-refinement contributions remain hypotheses to
   test."
3. **Related work with a stated distinction** for every line of prior work ("Our intended distinction is …").
4. **A system figure** that separates runtime from offline learning, with an honest caption ("describes the pipeline,
   not a claim that every current safeguard was present in the sealed run").
5. **A formal objective, fixed in advance:** J = 1 − U + λC/c₀ with λ = 0.25 fixed before the pilot.
6. **A concrete worked example:** Ravi's "must land by 18:00" vs "prefer 18:00, but up to 21:00 works".
7. **Rigorous protocol:**
   - disjoint route splits in a table;
   - a sealed final split;
   - a pre-declared primary contrast;
   - paired bootstrap intervals;
   - an empirical oracle with a stated bias ("a noisy comparator, not a true optimum").
8. **A mechanism check:** probes where memory should flip the decision (37/37 broken plans flagged vs 0/53 still-valid
   ones).
9. **Explicit cost accounting:** what cost includes and excludes, stated in the table caption.
10. **Self-critique:** "Challenges and Corrective Work" named confounds (label count, realized cost), fairness and
    isolation gaps, and coverage limits.
11. **Concrete next steps:** dated milestones and a list of "tests needed for a stronger paper".
12. **Reproducibility:** test counts, seal hashes and re-computation from stored rows.

**The final paper must close the loop.** The midterm ended with:

> "A corrected acquisition advantage would support a method paper; a null result would motivate a narrower systems
> and measurement contribution."

The corrected test came back null. So the final paper is that systems contribution: a memory-and-state layer for
multi-agent teams, measured carefully, plus a forward-looking vision. Section 10 has a table of what the midterm
promised and what happened. Include it, for example as a short paragraph plus an appendix table.

---

## Part 1. Paper content

### 1. Title and abstract

**Title** (keeps the midterm title for continuity, with a new subtitle):
*Learning What to Remember and When to Intervene in Multi-Agent Systems: Persistent Memory, Checkpointed State and a
Dynamic Schema Agent for Reliable Agent Teams*

**Draft abstract:**

> When a booking changes mid-task, a multi-agent team must choose between keeping its plan, re-checking it, or
> planning again. The right choice depends on what the users said earlier, sometimes in another session or through
> another traveler.
>
> We build a memory-and-state layer for a fixed MetaAgent team (Search, Planner, Verifier on `gpt-4o-mini`). The layer
> has four parts:
> - a **Schema Agent** that reads each request and decides the task schema the team is built from;
> - an encoder that writes **typed requirement memory** (who, what, firm or flexible, source messages) to PostgreSQL;
> - **checkpoints** that save the whole team state, memory, schema and plan;
> - a coordinator that decides the first recovery action from yes/no facts computed over memory.
>
> A checkpoint-replay harness runs every first action from the same saved state and scores it with a hidden checker,
> so every system is compared on identical change points.
>
> We evaluate on unseen TravelPlanner sandbox data in three parts: flights only (two sealed tests), restaurants and
> full flight + hotel + restaurant trips, and any mix of the three.
> - **Against the original MetaAgent team,** recovery loss falls by 0.19–0.28 in every part (for example 0.212 vs.
>   0.403 on 538 sealed flight changes), with 2.5–7.1 points more success at 46–71% lower recovery cost.
> - **Against an LLM coordinator that reads the full history,** decision accuracy on multi-part trips is 92–95% vs.
>   36–39%.
> - **The Schema Agent** raises valid initial plans from 82.4% to 94.3% (+11.9 points [+6.7, +17.6]) over 210
>   requests of seven types.
>
> Our original learning hypothesis was not supported. Under a pre-registered, cost-corrected test, choosing which
> replays to buy did not beat random selection, and a pre-declared rule over memory matched or beat the learned
> controller. The gains come from structured, persistent memory and a simple decision over it. We close with a vision,
> and an offline feasibility study, for executable memory schemas that decide which agents need to wake up.

### 2. Motivation (Introduction)

**The problem.** Reliable collaboration requires agents to keep commitments across messages and to recognize when an
update invalidates earlier work. "Plan validated" does not record *why* the plan was valid. The same delay may break one
traveler's mandatory deadline and be fine for another.

**The worked example** (from the final report). Two travelers share a flight. Ana must land by 09:00; Ben would only
prefer to. If the airline delays the flight to 09:25, only Ana's plan is broken. The team can know that only if it
remembers that her deadline was firm.

A team that receives the change can keep the plan, re-check it, or search and plan again:
- keeping a broken plan fails the user;
- re-planning after every change wastes money and can introduce new errors.

**Why existing approaches fall short:**
- **Full history:** the coordinator must find the relevant fact again every time, and in our tests it often fails to
  (§7).
- **Summaries:** they can drop whether a deadline was a requirement or a preference. In pass 1, summarized context cost
  12 points on retrieve [−19, −5].
- **Re-planning after every change:** this is what the original MetaAgent team does, and it pays on harmless changes.

**Our five motivations, held through the semester:**
1. Dynamic identification of task-specific memory schemas.
2. Structured persistent memory in PostgreSQL.
3. Efficient information sharing across agents.
4. Reducing unnecessary LLM calls and interventions.
5. Faster and more reliable multi-agent coordination.

**Research questions:**
- **RQ1 (memory):** does typed, persistent memory of each user's requirements, with how firm each one is, let a team
  decide correctly when to intervene after a change?
- **RQ2 (state):** can saved team state be used to measure every recovery action fairly from the same point
  (counterfactual replay)?
- **RQ3 (schema):** does deciding the task schema per request, then building the team and its memory from that schema,
  beat one generic team?
- **RQ4 (learning, the midterm question):** at equal acquisition cost, does decision-aware replay selection learn a
  better coordinator than passive, random or uncertainty-based collection?

### 3. Contributions
1. **A memory-and-state layer for multi-agent teams:**
   - typed requirement memory, with firm/flexible flags and source-message links, persisted in PostgreSQL;
   - checkpoints of the full team state;
   - a dynamic task schema that configures the team and its memory per request.

   It is designed to be domain-general. It was evaluated in travel planning.
2. **A checkpoint-replay harness.** It resumes a fixed team from a verified saved state, applies one change in an
   isolated branch, and scores *every* first action with a hidden checker. The harness is covered by 129 offline tests.
3. **Memory-grounded recovery that beats every deployable benchmark** in all three parts, on unseen data. It matches or
   exceeds their success at about half their recovery cost, and its advantage over a full-history LLM grows as requests
   get more complex.
4. **A Schema Agent** that lets one system serve all seven request shapes: +11.9 points of valid plans over a generic
   fixed-schema team. On full-trip requests it beats the team hand-built for them.
5. **A careful, pre-registered negative result on learning.** Decision-aware acquisition was no better than random at
   equal cost, and the learned controller reproduced a simple rule.
6. **A vision for executable memory schemas, with an offline feasibility study.**
   - A correct executable schema would cost about 55% less than always re-checking the plan.
   - In a 20-conversation pilot, small local models could not yet write such schemas reliably.

   This defines the next research step (§9).

---

### 4. System architecture (built and measured)

#### 4.1 Overview diagram (redraw as a figure)

```mermaid
flowchart LR
  U["Users' sessions<br/>(traveler A and B, some relayed)"] --> SA["Schema Agent<br/>one JSON call:<br/>components, fields, nights"]
  SA -->|"builds prompts,<br/>locks tools,<br/>sets memory kinds"| TEAM["MetaAgent team (gpt-4o-mini)<br/>Search → Planner → Verifier"]
  U --> ENC["Event encoder<br/>LLM JSON mode +<br/>normalization rules"]
  SA --> ENC
  ENC --> MEM[("PostgreSQL<br/>typed memory records")]
  TEAM -->|"after a valid plan"| CK[("PostgreSQL checkpoint<br/>team state + memory +<br/>schema + plan + hashes")]
  CHG["Change event<br/>cancel, delay, price,<br/>rating, hotel rule"] --> FACTS["Yes/no facts<br/>22 flights, 23 dinner,<br/>29 trips/mixed"]
  MEM --> FACTS
  CK --> FACTS
  FACTS --> COORD["Coordinator<br/>pre-declared rule<br/>(learned trees compared)"]
  COORD -->|"continue / retrieve+validate /<br/>revise+validate"| TEAM
  MEM -.->|"hard limits +<br/>source statements"| TEAM
  TEAM --> CHK["Hidden checker + oracle<br/>(agents cannot import it)"]
  CHK --> BANK[("Replay bank / outcomes")]
```

Caption idea:
- LLM calls, code and stored data are shown in different colours.
- The coordinator is the decision we study.
- The checker is hidden from agents.
- The Schema Agent exists only in Part 3; in Parts 1–2 the schema is fixed per domain.

#### 4.2 The team and tools
- **Team:** a fixed three-agent MetaAgent finite-state machine (Search, Planner, Verifier) runs `gpt-4o-mini` at
  temperature 0.2.
- **Tools:** agents write code that calls two tools in a sandbox. One lists options under given limits
  (`show_options`); the other checks a proposed booking (`check_booking`). Both run over TravelPlanner tables.
- **Why an explicit loop:** the state machine runs as an explicit loop, so every agent's messages, the next state and
  the transition count can be saved and restored into a fresh team. This is what makes state management possible.

#### 4.3 Memory management
- **Encoder:** an LLM (temperature 0, JSON mode) turns each session's messages into typed records. Each record holds:
  - subject and speaker;
  - kind, value and strength (firm or flexible);
  - fallback limit;
  - ids of the source messages.
- **Normalization:** deterministic rules repair common slips, for example a flexible limit swapped with the preferred
  value.
- **Encoder accuracy:** 97–100% on every field from pass 2 on. A pass-2 JSON-mode and id-repair fix recovered sessions
  that had been silently lost in about 145 of 320 histories.
- **Scope:** records are keyed by project (scenario), user and session. Records from different encoder versions
  coexist, distinguished by a status field.
- **Yes/no facts at a change:** computed from the records, the booked plan, the pre-change table and the structured
  change notice.
  - Counts: 22 facts for flights, 23 for restaurants, 29 for trips and mixed requests.
  - Examples: "the change hits a booked item"; "the new delay passes a limit memory marks as firm".
- **Information sharing across agents:**
  - On `retrieve_validate` and `revise_validate`, every agent receives the hard limits from memory and the original
    source statements.
  - Memory is also exposed through an MCP server (`recover/memory/mcp_server.py`) with six tools: `list_projects`,
    `get_memory`, `get_evidence`, `get_plan`, `get_working_state` and `append_event`.
  - In the measured runs, memory reached agents through the recovery prompt.

#### 4.4 State management and the PostgreSQL persistence layer

**Checkpoints:**
- **When and what:** a checkpoint is taken after a valid initial plan. It holds:
  - every agent's messages;
  - the FSM state;
  - the memory version;
  - the table hashes;
  - prompts, model settings and code hashes.
- **Content-addressed:** the checkpoint id is a hash of its content (in the harness from pass 3 on, and in passes
  4–5). The memory version stored in it is a hash of the memory records.
- **Refuses stale resumes:** a branch refuses to resume if any recorded component changed.
- **Isolated:** each change is applied in an isolated branch.
- **Cached:** outcomes are cached by checkpoint, change, action and replicate, so repeating a command costs nothing.
- **In pass 5** the checkpoint also stores the Schema Agent's schema, so the whole configured team can be restored.

**The tables.** There are 11 fixed tables, defined in `recover/memory/store.py`. Different passes use different subsets:

| Table | Holds | Used by |
|---|---|---|
| `scenarios` | Task, split, pair id, task data (JSON) | All passes |
| `events` | Every user message: session, speaker, text | All passes |
| `memory_records` | Typed requirement records: subject, speaker, kind, value, strength, limit, source ids, version, status | All passes |
| `changes` | The change applied at a checkpoint | All passes |
| `decisions` | Each system's chosen action, cost and rationale per change | Passes 1–4, live app |
| `runs` | Initial plans: plan, validity, cost, tokens, FSM path, snapshots | Passes 1–2, live app |
| `replay_results` | Outcome of each action and replicate: success, plan change, cost, trace | Passes 1–2, live app |
| `working_states` | The yes/no facts computed for a change | Passes 1–2, live app |
| `run_events` | Append-only evidence log per run | Harness (`recover/runtime/harness.py`, pass 3) |
| `checkpoints` | Full saved state (JSON), content-addressed | Harness (pass 3), passes 4–5 |
| `outcomes` | Latest attempt per run or branch key; earlier attempts stay in `run_events` | Harness (pass 3), passes 4–5 |

**Design choice: fixed tables, dynamic task schema.** The task schema changes per request; the database schema does
not. Typed records (kind/value) and JSON state columns let a new request shape, or a new domain, be stored without any
database migration. The LLM never writes SQL or table definitions, so a bad model output cannot break or corrupt the
store. Say this explicitly in the paper. It turns a possible reviewer objection ("is the schema really dynamic?") into
a stated design decision.

#### 4.5 Dynamic task schema: the Schema Agent (Part 3)
- **The call:** one JSON-mode LLM call reads the conversation and returns
  `{components ⊆ {flight, hotel, dinner}, fields per traveler ⊆ {latest_arrival, max_total, needs_pet_friendly, avoid},
  nights}`. If the output can't be parsed, it falls back to the full schema.
- **What the schema drives:**
  - the team's prompts;
  - the tools, locked to the requested parts;
  - the requirements line;
  - which kinds of requirement the encoder extracts.
- **Cost:** $0.0001 per request.
- **Accuracy:** it named exactly the right parts in 98.1% of requests.
- **Current scope:** the menu is fixed (3 parts, 4 fields) and the prompt is travel-specific. Opening the menu to any
  typed constraint is the vision in §9.

#### 4.6 Recovery actions and the coordinator
- **Actions.** The coordinator picks only the first action:
  - `continue` keeps the plan with no LLM call;
  - `retrieve_validate` hands every agent the hard limits and source statements, then re-enters at the Verifier;
  - `revise_validate` does the same but re-enters at Search.

  The fixed team then runs for at most H = 8 transitions, and a repeat search is refused.
- **The dependency rule:** revise when the change hits a booked item **and** either cancels it, passes a firm limit in
  memory, or meets a gap in memory; otherwise continue.
  - *Provenance:* in pass 2 a five-fact rule was found after the seal to reproduce the learned controller's choices on
    all 251 change points.
  - From pass 3 on, the rule was declared before any test outcome and was the deployable coordinator.
- **The learned controller:** a bootstrap ensemble of ten regression trees predicts J from the facts and the action
  and takes the argmin. A compact variant keeps at most four facts.
- **No LLM is trained or fine-tuned.**

---

### 5. Methodology (evaluation)

#### 5.1 Counterfactual replay
1. Save a checkpoint after a valid initial plan.
2. Apply one change in an isolated branch. Change types:
   - a probe of the pair's distinguishing fact;
   - a cancellation;
   - a harmless update;
   - a random price rise or delay.
3. Run **every** first action from that same state. `continue` runs once; each LLM action runs twice.
4. The fixed team continues for at most 8 transitions.
5. The hidden checker scores success U and cost C.
6. Any controller is then scored by the outcome of the action it picks.
7. **The oracle** picks on replicate 1 and is scored on replicate 2. It is a reference, not deployable.
8. Replicates agreed on success 96–98% of the time.

#### 5.2 Loss and metrics
- **Loss:** J(c, a) = 1 − U + λ·C/c₀.
  - U is full-task success under the hidden checker.
  - C is the recovery cost in USD, from exact token counts.
  - c₀ is the median initial planning cost.
  - **λ = 0.25 was fixed before any pilot.** Lower J is better; success and cost are always reported separately too.
- **Decision accuracy:** the share of changes where a system's action has the lowest mean J.
- **Intervention accuracy:** the share where a system acts exactly when the change broke the plan.
- **End-to-end success:** a valid initial plan followed by a successful recovery.
- **Intervals:** 95% paired bootstraps over test tasks, and over acquisition seeds where relevant.

#### 5.3 Histories (data generation)
- **Paired histories:** each task becomes a pair of two-traveler, two-session histories that differ in one statement
  (for example a firm vs. flexible deadline). The same change should then be handled differently in the two
  histories.
- **Wording:** messages come from templates and are sometimes relayed by the other traveler.
- **Real data:** every flight, hotel and restaurant row is real TravelPlanner sandbox data.
- **Filtering:** changes that leave no valid plan are dropped.

#### 5.4 Benchmarks (all on the same replayed change points)
- **Original MetaAgent team:** no memory. On a change it receives only the change notice and re-runs from Search
  under the same limits.
- **Full-history LLM coordinator** (`gpt-4o-mini`): reads every message plus the plan and the change. In pass 3 it
  also sees the booked rows.
- **Living-spec LLM coordinator:** reads a running requirements summary (Part 1 only).
- **Fixed policies:** always continue, always retrieve, always revise.
- **Cross-fit oracle:** a reference only.
- **Part 3 benchmark:** a **fixed-schema generic team with the same coordinator**, which isolates request
  understanding.

#### 5.5 Data and protocol per part

| Part | Data (TravelPlanner sandbox) | Unseen test set | Our system | Protocol |
|---|---|---|---|---|
| 1. Flights only (passes 1–3) | Query flight options (passes 1–2); 3.8M-row flight database, on routes no query uses (pass 3) | P2: 69 tasks, 251 changes. P3: 150 tasks, 538 changes | Memory + learned trees (P2); memory + pre-declared rule (P3) | P2 sealed; P3 pre-registered, audited, frozen, sealed |
| 2. Restaurants; flight + hotel + restaurant (pass 4) | Restaurants (9,551 rows), accommodations (5,047), flight database; 582 earlier routes excluded | Dinner: 59 tasks, 327 changes. Trip: 99 tasks, 497 changes | Memory + pre-declared rule (learned trees also scored) | Frozen per domain before its test run |
| 3. Schema Agent (pass 5) | All three tables; 210 requests on unused routes, 7 types × 30 | 210 requests per system; 293 / 332 changes | Schema Agent + the same rule | Paired, same requests; not frozen |

**Pass-2 splits** (from the midterm; routes disjoint across splits):

| Split | Tasks | Changes |
|---|---|---|
| Training pool | 59 | 206 |
| Development | 21 | 73 |
| Exploratory pass 1 | 80 | 289 |
| Sealed final, pass 2 | 69 | 251 |

#### 5.6 Safeguards
- **Hidden checker:** the checker and oracle sit outside what agents can import. Agents' code runs with only the tool
  modules and no credentials.
- **Integrity scans:** 0 of 12,275 tool calls flagged in pass 3, 0 of 14,813 in pass 4 and 0 of 5,705 in pass 5.
- **Splits:** grouped by route or city, one task per route. Pass-1 held-out tasks were seen, so they are treated as
  burned.
- **Sealing and freezing:**
  - Passes 2 and 3 were scored once after a code freeze.
  - Pass 3 also had a pre-registration, a 9-check readiness audit and a capped pilot.
  - Pass 4 hashed its code, rule and learner per domain before any test outcome.
- **Spending:** every LLM call is written to a ledger with a hard spending cap.

---

### 6. Results

#### 6.1 Part 1: flights only (sealed tests)

| System | P2 J (251) | P2 success | P3 J (538) | P3 success |
|---|---|---|---|---|
| Oracle (reference) | 0.176 | 96.4% | 0.192 | 96.7% |
| **Ours: memory + coordinator** | **0.207** | 96.1% | **0.212** | 96.7% |
| Learned trees (P3) | — | — | 0.292 | 96.7% |
| Full-history LLM | 0.286 | 93.6% | 0.279 | 92.8% |
| Living-spec LLM | 0.289 | 94.4% | 0.276 | 95.4% |
| Always retrieve | 0.326 | 97.2% | 0.363 | 96.7% |
| Always revise | 0.382 | 96.0% | 0.387 | 96.7% |
| Always continue | 0.418 | 58.2% | 0.461 | 53.9% |
| Original MetaAgent team | 0.453 | 93.6% | 0.403 | 92.6% |

In pass 2 "ours" is the learned controller, which matched a five-fact rule on all 251 points; in pass 3 it is the
pre-declared rule. Recovery cost per change in pass 3: ours $0.00109, original team $0.00202, full-history $0.00127.

**Against each benchmark:**
- **Original team:**
  - Our system lowers J by −0.246 [−0.305, −0.191] in pass 2 and −0.192 [−0.223, −0.163] in pass 3.
  - Success rises by 4.1 points [+2.0, +6.4] in pass 3.
  - The original team re-plans on every change: in pass 3, 54% of its interventions were on still-valid plans,
    against 0.2% for ours.
  - Its recovery cost 1.56 median planning runs per change in pass 2, against 0.67 for ours (57% lower).
- **Full-history LLM:**
  - J: −0.079 [−0.096, −0.061] (pass 2) and −0.067 [−0.081, −0.053] (pass 3), with 3.8 points [+2.1, +5.6] more success
    in pass 3.
  - *Mechanism check (probes of each pair's distinguishing fact, pass 2):* it intervened on 78% of broken plans and 34%
    of still-valid ones, against 100% and 0% for ours (37/37 and 0/53). Reading everything is not the same as using the
    right fact.
- **Always retrieve:**
  - It had the top success in pass 2 (97.2%), at nearly double our cost.
  - Selective intervention wins whenever one failure is worth fewer than about 44 median planning runs (λ > 0.023).
- **Oracle:** ours is within 0.020 J of it in pass 3, while the best fixed action is 0.171 behind it.

#### 6.2 Part 2: flights, hotels and restaurants (pass 4)

**Setup:**
- **Restaurants:** one restaurant per traveler in one city, with A's budget per person, a minimum rating and a cuisine
  to avoid (an allergy or only a dislike). 60 + 60 cities.
- **Trips:** a flight each, a shared hotel for two nights and a group dinner, on 100 + 100 routes that exclude all 582
  earlier routes. A has an arrival deadline, a *total* trip budget, a cuisine to avoid, and sometimes a dog.
- **Cross-part limits:** a change to one part can break a limit on the whole trip; a hotel price rise can push A over
  the total budget.

| System | Rest. dec. | Rest. succ. | Rest. J | Trip dec. | Trip succ. | Trip J |
|---|---|---|---|---|---|---|
| Oracle (reference) | 96.0 | 99.7 | 0.165 | 98.6 | 97.2 | 0.129 |
| **Ours: memory + rule** | **92.0** | **99.9** | **0.171** | **94.6** | 95.1 | **0.149** |
| Learned trees | 88.7 | 94.3 | 0.205 | 82.9 | 84.5 | 0.218 |
| Full-history LLM | 39.1 | 98.8 | 0.279 | 36.2 | 93.9 | 0.269 |
| Always retrieve | 8.0 | 98.8 | 0.314 | 4.8 | 97.4 | 0.279 |
| Always revise | 40.1 | 99.9 | 0.360 | 25.8 | 88.4 | 0.445 |
| Always continue | 52.0 | 52.0 | 0.480 | 69.4 | 68.8 | 0.312 |
| Original team | n/a | 93.9 | 0.428 | n/a | 91.8 | 0.419 |

Restaurants: 327 changes; trips: 497. "Dec." is decision accuracy (%), "succ." task success (%). Ours acts exactly when
the plan broke in 100% of changes in both domains.

**Against each benchmark:**
- **Original team:**
  - J: −0.273 [−0.330, −0.222] for restaurants and −0.277 [−0.309, −0.245] for trips.
  - Success is 7.1 [+3.3, +11.6] and 4.0 [+1.1, +6.8] points higher.
  - Recovery cost per change is $0.0010 vs. $0.0022 (restaurants) and $0.0009 vs. $0.0031 (trips).
- **Full-history LLM:**
  - J: −0.117 [−0.151, −0.093] and −0.123 [−0.144, −0.104].
  - Its decision accuracy fell to 39% and 36%: with more parts and requirements, picking out the one fact that matters
    got harder. Our facts already isolate it, so our decision accuracy stayed at 92–95%.
- **Always retrieve:** it keeps success high but acts on every change (52% and 69% were harmless), so it costs about
  twice as much.
- **Oracle:** ours is 0.006 and 0.018 J behind it.

**Where learning fell short:**
- The learned trees were close to the rule on frequent change types and weak on rare ones:
  - cuisine changes: 53% and 48% correct;
  - trip flight cancellations: 0% (13 cases);
  - hotel cancellations: 20% (20 cases).
- The rule got these 82–100% right.

#### 6.3 Part 3: the Schema Agent (pass 5)

**Setup:**
- **Requests:** 210, 30 of each of seven types: flight, hotel, dinner, flight + hotel, flight + dinner, hotel + dinner,
  and all three. Each is on a different unused database route.
- **Pairing:** both systems got the same requests.
- **Checker:** it passes a plan only if every requested part is booked and valid, every hard limit holds, and nothing
  unrequested is booked.
- **Pilots:** three rounds (14 requests each) found three harness artifacts, fixed for both systems before the full
  run:
  - the fixed team copied an example parts list;
  - the tools accepted only exact part names;
  - the plan parser read one traveler per line.
- **Rerun:** after a tool crash in the first full Schema Agent run, all 210 requests were rerun, not just the failures.

| Metric | Fixed schema | **Schema Agent** | Difference |
|---|---|---|---|
| Valid initial plan | 82.4% | **94.3%** | +11.9 [+6.7, +17.6] |
| Missed a requested part | 14.8% | **4.3%** | −10.5 [−15.7, −5.7] |
| Booked an unrequested part | 2.4% | 0.9% | −1.4 [−3.8, +0.9] |
| Constraint satisfaction | 90.7% | 97.4% | |
| End-to-end success | 77.4% | **88.7%** | +11.3 [+6.2, +17.1] |
| Recovery J (same rule) | 0.228 | **0.195** | −0.030 [−0.059, −0.004] |
| Recovery success | 93.2% | 93.2% | −0.2 [−2.6, +2.6] |
| Decision accuracy | 92.8% | 92.8% | 0.0 [−2.6, +2.9] |
| Setup cost per request | $0.0023 | $0.0020 | −13% |
| Tokens per request | 12,786 | 10,794 | |
| Median planning time | 20.0 s | 18.3 s | |
| Mean planning time | 95.1 s | 19.2 s | (the fixed team had long stalls) |

**What drives the gain:**
- **Scope.** The generic team missed a requested part in 14.8% of requests, most often when a hotel was wanted without
  a flight: 50% of hotel + dinner and 23% of hotel-only requests.
  - Hotel + dinner went from 43% to 100% valid.
  - Hotel only went from 73% to 90%.
- **Cost.** A team that sees only the requested parts spends fewer tokens and avoids long stalls.
- **Recovery.** Recovery success and decision accuracy are unchanged, as expected with the same coordinator.
- **Weakness:** hotel-only recovery (J 0.410 vs. 0.242). The specialized Planner often recomputed the hotel cost without
  splitting it between travelers, then stalled. This is a model error and was left as is.
- **Memory quality:** memory found 100% of requirements in both systems, with firmness right in 98.6% (fixed) and 97.6%
  (Schema Agent).

#### 6.4 Our system minus each benchmark, in every part (ΔJ, negative favours ours)

| Benchmark | Why it loses to ours | P2 (251) | P3 (538) | Restaurants (327) | Trips (497) | Any request (332) |
|---|---|---|---|---|---|---|
| Original team | No memory: re-plans after every change, paying on harmless ones | −0.246 [−0.305, −0.191] | −0.192 [−0.223, −0.163] | −0.273 [−0.330, −0.222] | −0.277 [−0.309, −0.245] | not run |
| Δ success (points) | | +2.5 | +4.1 [+2.0, +6.4] | +7.1 [+3.3, +11.6] | +4.0 [+1.1, +6.8] | |
| Full-history LLM | Has every message but often misses the deciding fact | −0.079 [−0.096, −0.061] | −0.067 [−0.081, −0.053] | −0.117 [−0.151, −0.093] | −0.123 [−0.144, −0.104] | not run |
| Living-spec LLM | Reads a running summary; same problem | −0.082 [−0.100, −0.064] | −0.064 [−0.075, −0.052] | — | — | — |
| Always retrieve | Re-checks every change: safe, about 2× the cost | −0.119 | −0.151 [−0.162, −0.139] | −0.150 [−0.182, −0.128] | −0.131 [−0.147, −0.114] | −0.138 |
| Always continue | Free, but leaves broken plans broken | −0.211 | −0.249 | −0.309 | −0.163 | −0.215 |
| Fixed-schema team | Infers the wanted parts while planning; misses parts | — | — | — | — | valid +11.9 pts [+6.7, +17.6]; J −0.030 [−0.059, −0.004] |
| Oracle (ours minus oracle) | Reference only, not deployable | +0.031 | +0.020 | +0.006 [+0.002, +0.009] | +0.018 [+0.006, +0.030] | +0.036 |

Entries without an interval are differences of reported means. In Part 3 "ours" is the Schema Agent system, and the
always-act and oracle rows are within that system.

#### 6.5 The three approaches side by side

| Metric (our system) | 1. Flights only | 2. Restaurants ; full trips | 3. Schema Agent: all 7 types ; flight + hotel only |
|---|---|---|---|
| Unseen test (tasks / changes) | 150 / 538 (P3); 69 / 251 (P2) | 59 / 327 ; 99 / 497 | 210 / 332 ; 30 / 49 |
| Valid initial plan | 99.3% (P2) | 99.2% ; 94.0% | 94.3% ; 100% |
| Recovery success | 96.7% (P3); 96.1% (P2) | 99.9% ; 95.1% | 93.2% ; 98.0% |
| Decision accuracy | probes 100% / 0% (P2) | 92.0% ; 94.6% | 92.8% ; 95.9% |
| Unneeded interventions | 0.2% (P3) | 0% ; 0% | 0.9% ; 2.0% |
| Recovery loss J | 0.212 (P3); 0.207 (P2) | 0.171 ; 0.149 | 0.195 ; 0.139 |
| Recovery cost per change | $0.0011 | $0.0010 ; $0.0009 | $0.0008 ; $0.0008 |
| End-to-end success | 95.4% (P2) | 99.0% ; 89.3% | 88.7% ; 98.3% |
| Request shapes served by one system | 1 | 1 per team (2 teams) | 7 |
| LLM spend | $35.62 (passes 1–3) | $7.61 ; $13.36 | $9.97 |

**On the same request shapes** (%; "Rec." = recovery, E2E = end-to-end). Tasks differ between passes, so rows from
different passes are descriptive:

| Shape | System | Valid | Rec. succ. | Rec. J | E2E |
|---|---|---|---|---|---|
| Flight | 1: flight team (P2) | **99.3** | 96.1 | 0.207 | **95.4** |
| Flight | 3: Schema Agent | 86.7 | **98.8** | **0.116** | 85.8 |
| Flight | Fixed schema | 86.7 | 93.3 | 0.205 | 81.7 |
| Dinner | 2: dinner team | **99.2** | **99.9** | **0.171** | **99.0** |
| Dinner | 3: Schema Agent | 90.0 | 93.5 | 0.190 | 84.2 |
| Dinner | Fixed schema | 90.0 | 93.5 | 0.240 | 84.2 |
| F + H + D | 2: trip team | 94.0 | 95.1 | 0.149 | 89.3 |
| F + H + D | 3: Schema Agent | **96.7** | **99.0** | **0.105** | **95.8** |
| F + H + D | Fixed schema | 93.3 | 98.0 | 0.122 | 91.7 |
| H, F+H, F+D, H+D (average) | 3: Schema Agent | **96.7** | — | — | **88.7** |
| H, F+H, F+D, H+D (average) | Fixed schema | 76.7 | — | — | 71.1 |

**Reading:**
- **A dedicated team** is best when every request has one known shape: 99.3% valid flight plans, and 99.0% end-to-end
  for the dinner team.
- **The Schema Agent** is best when shapes vary:
  - on full trips it beats the dedicated trip team on all four measures;
  - on the four shapes no dedicated team covers, it beats the fixed schema by 20 points of valid plans.
- **The single-part gap is not the Schema Agent's doing.** On single-part flight and dinner requests both pass-5
  systems are below the dedicated teams (87–90% vs. 99%). Because the two pass-5 systems tie there, the gap reflects
  the different pass-5 requests and generic tools.

#### 6.6 The learning question (RQ4): a pre-registered negative result
- **Pass 2, as pre-registered:** decision-aware acquisition beat random by −0.0163 [−0.0200, −0.0124] in J.
- **Post-seal review (led by Ayush):** the result was confounded.
  - Decision-aware bought 2.8× random's labels at the 5% budget, because zero-cost "continue" labels were cheap.
  - Uncertainty sampling, which divides by the same cost, captured 84% of the gain.
  - Both scorers used each label's realized cost before it was revealed.
- **Pass 3 fixed all three issues:** equal dollars per budget, predicted costs, and a cost-weighted random control.
  - A capped pilot ($1.63) predicted no headroom: NO-GO, +0.029 [+0.016, +0.046] against a required lower bound of
    0.05.
  - The test ran anyway, with a null result declared as expected.
  - Primary contrast: −0.0010 [−0.0108, +0.0088]. Against cost-weighted random: −0.0091 [−0.0204, +0.0013]. **Not
    supported.**
- **The learned trees** were 0.080 worse in J than the rule, all through cost: they intervened unnecessarily 7% of the
  time against 0.2%.
- **Pass 4 simulation:** decision-aware beat random only by buying cheap labels. Against cost-weighted random it tied
  for restaurants (−0.002 [−0.007, +0.004]) and lost for trips (+0.015 [+0.011, +0.019]).
- **Interpretation:** the learned controller rediscovered the rule from replay outcomes alone (pass 2), which justified
  pre-declaring the rule. Learning on top of good memory added nothing in our setting.

#### 6.7 Other tests
- **Live app on free-form prompts** (30 written by us, on unused routes; 48 changes):
  - it understood 29, made 27 valid first plans and read all 48 updates;
  - J was 0.177 vs. 0.434 for the original team;
  - its lead over the full-history LLM (−0.037 [−0.117, +0.059]) is not significant.
- **Hard-case simulation** (480 cases): no headroom for learning (learned 0.186 vs. rule 0.160), so no paid run
  followed.
- **Pass-3 ablations** (none conclusive; Appendix E.4): summarized worker context matched full context at 52–59% of the
  tokens.
- **Pass-1 ablations:**
  - a single agent made valid first plans on 83% of histories, against 100% for the team;
  - `gpt-4o` raised retrieve success by 18 points [0, +37] on only 17 cases, at more than ten times the cost.

---

### 7. Discussion: why it works
- **The same three pieces did the work in every part:**
  - typed, persistent memory with a firm/flexible flag;
  - yes/no facts computed over it;
  - a simple pre-declared rule.
- **Why each benchmark loses:**
  - The original team cannot tell a harmless change from a harmful one, so it re-plans after every change.
  - The full-history LLM has the information but not in a usable form. On multi-part requests its decision accuracy
    was only 36–39%.
  - Always-act policies ignore the information altogether.
- **Why ours wins:** it computes "does this change hit a booked part, and does it pass a limit the user marked firm?"
  directly from memory. So it acts exactly when needed (100% intervention accuracy in Part 2) and stays within
  0.006–0.036 J of the oracle.
- **State management is what makes the comparison fair.** Because the full team state is saved, every system is scored
  on the same change points. Because outcomes are cached, re-analysis is free.
- **The dynamic task schema is what makes the layer general within the domain:**
  - one system serves seven request shapes;
  - prompts and tools are scoped to the request (fewer tokens, no long stalls).
- **Lesson for practitioners:** invest in accurate structured memory and a simple, inspectable decision over it before
  learning a policy.

---

### 8. Conclusion (draft)

Across flights, restaurants, full trips and any mix of the three, a multi-agent team recovered from changes better
when it remembered *what each user required and how firmly*, saved its state, and decided from that memory when to
intervene.
- **Against the original MetaAgent team,** recovery loss fell by 0.19–0.28 at about half the cost.
- **Against a full-history LLM coordinator,** decision accuracy rose from under 40% to over 90% as requests grew more
  complex.
- **The Schema Agent** let one system serve every request shape, with 11.9 more points of valid plans than a fixed
  schema.
- **The learning hypothesis** did not survive a corrected, pre-registered test.

The next step is to make the schema itself executable, so that the team can tell which agents need to wake up after a
change (§9).

---

### 9. Vision: dynamic executable memory schemas (PROPOSED; not built into the measured system)

**Label this whole section as future work or vision in the paper.** It describes where the research goes next and what
an offline study found.

#### 9.1 The idea

Today the Schema Agent picks from a fixed menu, and a hand-written rule decides the action. The vision is a schema
generator that reads the conversation and the public tool catalog and writes an **executable typed program** with five
parts:
- the requirements;
- constraints over catalog attributes;
- dependencies (which constraint touches which plan part, and so which agent);
- abstention conditions (when the program should not trust itself);
- a versioned record in PostgreSQL.

On each event the program runs with **zero LLM calls** and returns one of three verdicts:

| Verdict | Meaning | Action |
|---|---|---|
| **VALID** | The plan still holds | Keep it; no agent runs |
| **BROKEN** | A constraint fails | Use the dependency graph to wake **only** the agents that own the broken constraint (for example only the hotel agent when the hotel price changes) |
| **ABSTAIN** | The program can't decide safely | The Verifier re-checks |

This targets the five motivations directly:
- the schema is identified dynamically, from the request;
- memory is persistent and versioned;
- information is shared by dependency, not by broadcast;
- LLM calls are skipped when the program can decide;
- coordination is selective per agent.

```mermaid
flowchart LR
  H["Conversation +<br/>public tool catalog"] --> G["Schema generator f_θ<br/>typed requirements,<br/>constraints, dependencies,<br/>abstain conditions"]
  G --> P[("PostgreSQL<br/>versioned schema / program store")]
  EV["Event stream<br/>(changes over time)"] --> X["Execute program<br/>(restricted DSL, no LLM)"]
  P --> X
  X -->|"VALID: 0 LLM calls"| K["Keep plan"]
  X -->|"BROKEN: affected subset"| A["Wake only the owning agents<br/>(flight / hotel / dinner)"]
  X -->|"ABSTAIN"| V["Verifier re-checks"]
  A --> U["Incremental memory /<br/>schema update"]
  V --> U
  U --> P
```

#### 9.2 What we built and found offline ($0 API spend; code in `recover/sem/`, outputs in `experiments/sem/`)
- **Built:**
  - a restricted, typed JSON DSL with an allowlisted three-valued (Kleene) interpreter. Model output is never run as
    Python;
  - an independent checker and oracle;
  - an event sampler;
  - baseline systems;
  - a clustered risk-certification procedure;
  - a cost model;
  - a second domain (calendar scheduling). Its parser parsed 1,000 of 1,000 NATURAL PLAN calendar tasks.
- **Pilot:** a local model (Qwen2.5-Coder-3B, 4-bit, via MLX on a MacBook Air M4) wrote programs for 20 conversations
  per split, with 400 events per split and 3 samples per conversation.
- **Findings:**
  - **The vision is worth it if the schema is right.** A correct (gold) executable program costs about 55% less than
    always re-checking the plan, and the interval excludes zero.
  - **Small local models are not yet good enough.** No system built on the local model's programs was significantly
    cheaper than always re-checking. Their false-approval rates were mostly above the 5% target (raw range 0–11.4%).
  - **The gap is generator competence, not abstention.** The headroom for *learned* abstention was "not shown" (not
    "gone"): the pilot intervals were too wide.
  - **Certifying a 5% risk is expensive in data:** up to 800 calibration conversations, against 267 available
    calibration routes.
  - **Cost:** a full study would cost about $4.8 in API calls at current replacement-model prices.
- **Prepared for the next step, but not run:**
  - a larger dataset with out-of-distribution splits and the calendar domain;
  - a local LoRA fine-tuning and evaluation pipeline for the schema generator on the M4. The measured throughput
    projects about 20–22 hours for one seed of all five planned runs.

  These are infrastructure, not results.

#### 9.3 Roadmap
1. Train the schema generator by execution reward on simulated future events.
2. Evaluate it closed-loop inside the real team, with per-agent activation.
3. Add the calendar domain as a second, non-travel test.
4. Report certified false-approval risk at the conversation level.

---

### 10. What the midterm promised and what happened (include as a short paragraph plus a table)

| Midterm commitment | Outcome |
|---|---|
| Compare acquisition at equal total cost, with uncertainty sampling | **Done (pass 3).** Equal dollars per budget, predicted costs, uncertainty and cost-weighted random controls. Primary −0.0010 [−0.0108, +0.0088]: not supported |
| Compare the learned policy with the five-predicate rule, full history and a living spec, under matched evidence | **Done (pass 3).** The full-history LLM also saw the booked rows. Rule 0.212 vs. learned 0.292, full-history 0.279, living-spec 0.276 |
| Isolate representation from control (same memory, different policies, fixed memory budget) | **Partly done.** Rule vs. learned trees vs. compact (≤4 facts) on the same memory and facts in passes 2–4 |
| Matched single-agent and worker-context conditions | **Done, but inconclusive (pass 3 ablations, n = 28–69).** Summarized context matched full at 52–59% of the tokens; the single-agent and role-scoped differences have intervals that touch zero (Appendix E.4) |
| A small closed-loop sequence of changes | **Not done.** One change per checkpoint; stated as a limitation and the first item of future work |
| Independently written revisions | **Not done.** The 30 free-form live-app prompts were written by the team |
| Resolve protocol decisions; fix isolation | **Done.** Evaluator separation (Sriya), held-out protocol and audit (Ayush), pre-registration |
| Capped development pilot; freeze the protocol | **Done.** $1.63 pilot (NO-GO, reported); freeze manifest |
| Run the untouched final split once | **Done.** Pass 3 sealed on 150 + 150 unused database routes |
| Final report and reproducibility artifacts | **Done, with one gap.** 129 offline tests; passes 2, 4 and 5 recomputable from stored result files and the report figures from stored results. Pass 3's raw per-change data is in Sriya's database, not in the repository |
| Export the missing sealed per-seed arrays (pass 2) | **Not recorded** in the repository as done |
| Development-tuned budget-sensitivity check for the original team | **Not recorded** in the repository as done; the original team keeps the same limits as every other system |
| *Beyond the midterm plan* | Two new domains (pass 4), the Schema Agent (pass 5), and the executable-schema feasibility study (§9) |

---

### 11. Limitations (ACL-required section) and Ethics

**Limitations:**
- **Synthetic scope.**
  - Histories are generated from templates, with two travelers and simulated sessions; only the live app used
    free-form wording.
  - One model family (`gpt-4o-mini`).
  - Three actions; clarify and escalate were not built, and changes were filtered to keep a valid plan.
- **The facts carry the knowledge.** A rule over hand-designed facts matches or beats learning, so the paper shows no
  learning beyond those facts. The Schema Agent's menu is fixed and travel-specific.
- **Protocol strength varies.**
  - Passes 2–3 are sealed and pass 4 is frozen.
  - Pass 5 is paired but not pre-registered.
  - Pass 3's pre-registration followed passes 1–2.
  - Cross-part comparisons are descriptive, and exploratory intervals are not corrected for multiplicity.
- **Not measured:**
  - whether a recovered failure recurs later (one change per checkpoint);
  - real multi-user identity;
  - concurrency;
  - storage efficiency of the memory itself.
- **Model availability.** `gpt-4o-mini` is scheduled to shut down on 2027-01-14, so exact reproduction of new runs will
  need a replacement model.

**Ethics statement:**
- **Data:** public sandbox data (TravelPlanner) and synthetic conversations; no personal data.
- **Safety:** agents ran in a sandbox without credentials, and the evaluator was hidden from them.
- **Spending:** all API spending was capped and logged ($66.56 in total).
- **Use of AI tools:** the team must decide the disclosure. A draft is commented out at the end of
  `report/final_report.tex`; check the course policy.

---

### 12. Literature review and references

#### 12.1 References used in the measured work (cite these; details are exact)

| Key | Reference | How we relate |
|---|---|---|
| zhang2025 | Y. Zhang, X. Liu, C. Xiao. *MetaAgent: Automatically Constructing Multi-Agent Systems Based on Finite State Machines.* ICML 2025 (arXiv:2507.22606). | Supplies our team. The Schema Agent shares its idea of generating a team from a specification, but does it per request at run time |
| xie2024 | J. Xie, K. Zhang, J. Chen, T. Zhu, R. Lou, Y. Tian, Y. Xiao, Y. Su. *TravelPlanner: A Benchmark for Real-World Planning with Language Agents.* ICML 2024. | Supplies queries and the flight, accommodation and restaurant tables. Our numbers are not leaderboard scores, because TravelPlanner does not test recovery after changes |
| jiang2026 | S. Jiang, K. Pahwa, Y. Zhang, Y. Zhang, W. Xia, S. Soatto. *Learning When Human Decisions Matter: Executor-Relative Consultation Value for LLM Agents.* arXiv:2611.05814, 2026. | Closest work. They estimate consultation value by offline rollouts and distill it into a cheap predictor; our learned controller follows the same recipe for the first recovery action |
| kapoor2007 | A. Kapoor, E. Horvitz, S. Basu. *Selective Supervision: Guiding Supervised Learning with Decision-Theoretic Active Learning.* IJCAI 2007. | Decision-aware acquisition trades a label's expected value against its cost |
| frazier2008 | P. I. Frazier, W. B. Powell, S. Dayanik. *A Knowledge-Gradient Policy for Sequential Information Collection.* SIAM J. Control Optim. 47(5):2410–2439, 2008. | Our one-step lookahead is a knowledge-gradient policy |
| frazier2010 | P. I. Frazier, W. B. Powell. *Paradoxes in Learning and the Marginal Value of Information.* Decision Analysis 7(4):378–403, 2010. | A single measurement's value can be zero until several are taken, which we observed with tree models |
| rajib2026 | R. H. Rajib, M. Zheng, Q. Lou. *Learning What to Retain: Gated-Memory Routing for Efficient Collaboration in Multi-Agent LLM Systems.* arXiv:2609.00237, 2026. | Learns write/retrieve/halt decisions; we keep typed records and decide the recovery action |
| wang2026 | Y. Wang, C. Yu, J. Zhang, Y. Duan, M. Zheng, Z. Wu, K. Shi, T. Cai. *From Faulty Memories to Corrected Actions: Dependency-Guided Rollback Repair for Memory-Augmented Agents.* arXiv:2608.10502, 2026. | Repairs faulty memories by dependency-guided rollback; related to our dependency vision (§9) |
| liao2026 | W. Liao, Z. Wang, J. Zhang, J. Jin, Y. Xu, Z. Dou. *StateGuard: Analytical-State Management with Validity-Aware Intervention for Long-Horizon Data Agents.* arXiv:2609.34134, 2026. | Validity-aware state management for data agents; closest on state management |
| ma2025 | M. Ma, J. Zhang, F. Yang, Y. Kang, Q. Lin, S. Rajmohan, D. Zhang. *DoVer: Intervention-Driven Auto Debugging for LLM Multi-Agent Systems.* arXiv:2512.06749, 2025. | Debugs multi-agent traces by intervention; we decide the first recovery action at run time |
| cha2026 | H. Cha, D. Weon, D. H. Kang. *Knowledge-Based Zero-Replay Debugging of Multi-Agent LLM Traces.* arXiv:2606.14805, 2026. | Predicts where a limited replay budget should go; we replay every action for evaluation |
| li2026 | Y. Li, H. Wang, X. Chen, Y. Cao, X. Tang. *Counterfactual Rollout Replay: Forkable Environments as Free Process Rewards for Software Engineering Agents.* arXiv:2609.33875, 2026. | Forkable replay as process rewards; our checkpoint replay is the same mechanism, used for fair evaluation |
| abel2016 | D. Abel, D. Hershkowitz, M. Littman. *Near Optimal Behavior via Approximate State Abstraction.* ICML 2016. | Our compact controller borrows its shared-action penalty |

**Note on MetaAgent's venue:** the final report says ICML 2025, while the midterm lists it as a preprint
(arXiv:2507.22606). Check before citing.

The midterm also cited Chen et al. 2026, *The Trace Is the State: Exact Credit Assignment for LLM Agent Teams*
(arXiv:2603.06859), and Luo et al. 2026, *Beyond Memory: Harnessing Long-Horizon Agents with Explicit Belief States*
(arXiv:2610.01415). Both are relevant to state and memory, and can be cited as they appear in the midterm's reference
list.

**Note on author order for cha2026:** the midterm lists "Dong Ho Kang, Hyeonjeong Cha, and Daein Weon", while the final
report lists "H. Cha, D. Weon, D. H. Kang". **Check arXiv:2606.14805 and use the correct order.**

**Structure for the Related Work section:**
1. Multi-agent team construction: MetaAgent.
2. Memory and state for agents: gated memory, StateGuard, belief states, rollback repair.
3. Replay and intervention: DoVer, zero-replay debugging, counterfactual rollout replay, trace-as-state credit.
4. Learning the value of an action, and active acquisition: Jiang et al., Kapoor et al., Frazier et al.
5. Executable memory and abstention, for the vision only (§12.2).

#### 12.2 Extra references for the vision section only (TEAM MUST VERIFY BEFORE CITING)

Taken from our prior-art notes (`experiments/sem/prior_art.txt`). Cite by title and arXiv id, and check authors on
arXiv:
- **SEED** (arXiv:2310.00749): LLM-as-compiler. Generated code is prompted to abstain on uncertain cases and fall back
  to the LLM. This is the closest to in-program abstention.
- **User as Code: Executable Memory for Personalized Agents** (arXiv:2606.16707): turns a conversation into typed
  structures plus executable constraint functions. It is the closest setting to our vision, with no abstention, cost
  objective or training.
- **Validated Intent Compilation** (arXiv:2604.07264): a prompted compiler into a typed DSL with a validator.
- **EVAPORATE** (arXiv:2304.09433) and **ALCHEmist** (arXiv:2407.11004): many LLM-written functions, aggregated by weak
  supervision.
- **Mstar** (arXiv:2604.11811, NeurIPS 2026): offline per-task evolution of an executable memory harness.
- **NOMOS** (arXiv:2610.11030): a natural-language guardrail compiler.
- **El-Yaniv & Wiener 2010** (JMLR): selective classification, the "consistent selective strategy".

---

## Part 2. Appendices (for the paper's appendix)

### Appendix A. Architecture details
- **The PostgreSQL tables:** the table in §4.4 (11 tables, `recover/memory/store.py`).
- **Checkpoint contents in pass 5** (`recover/multi/general_run.py`):
  - format and arm;
  - the scenario;
  - the plan and the tables used;
  - the memory records;
  - the team snapshot (`mas.snapshot()`);
  - the schema and components;
  - initial-run metrics (validity, satisfaction, over- and under-booking, cost, tokens, FSM path, seconds, stalls);
  - schema and encoder cost;
  - the team hash and config hash.

  The checkpoint id is a hash of this content.
- **Harness** (`recover/runtime/`):
  - explicit project, user and session ids;
  - checkpoints that record prompts, model settings, memory version and code hashes;
  - a branch refuses to resume if any of these changed;
  - MetaAgent's code executor is sandboxed so agent code cannot import the evaluator.
- **Code map:**
  - passes 1–3: `recover/{runtime,memory,learn,eval,tasks,tools,data}` and `recover/heldout.py`;
  - passes 4–5: `recover/multi/*`;
  - executable-schema study: `recover/sem/`;
  - tests: `tests/`.
- **Memory over MCP:** `recover/memory/mcp_server.py` exposes six tools (§4.3).
- **Diagrams:** §4.1 (built) and §9.1 (vision). Redraw both; the vision figure must be captioned "proposed".

### Appendix B. Every test we ran (intervals are 95% bootstraps)

| Test | Size | What it checked | Result |
|---|---|---|---|
| **Part 1: flights only** | | | |
| First pass (24 Oct) | 80 train + 80 held-out tasks, 5 seeds | Does decision-aware selection beat random? Does the learned coordinator beat baselines? | Partly supported. Learned J 0.316 tied the full-history LLM at 0.321. Held-out tasks were seen before changes, so they are burned |
| First-pass ablations | 17–41 cases each | Summarized and role-scoped context, single agent, `gpt-4o` | Summarized context: −12 points on retrieve [−19, −5]. Single agent: 83% valid first plans vs. 100%. `gpt-4o`: +18 points on retrieve [0, +37] (n=17) at more than ten times the cost |
| **Second pass, sealed** (4 Nov) | 69 unseen tasks, 251 changes, 20 seeds | Same questions, with a written plan, fixed encoder and two-way intervals | Primary −0.0163 [−0.0200, −0.0124] (later found confounded). Ours J 0.207 vs. original team 0.453 (−0.246), full-history 0.286. Probes 100%/0% vs. 78%/34% |
| Live app (4 Nov) | 30 free-form prompts, 48 changes | Does the pipeline work on new wording? | 29/30 understood, 27/30 valid, 48/48 updates read. J 0.177 vs. 0.434; vs. full-history −0.037 [−0.117, +0.059] |
| Post-seal review (6 Nov) | Reanalysis, no new runs | Does the acquisition gain hold up? | Confounded: 2.8× random's labels, and uncertainty captured 84%. A five-fact rule matched the learned controller on 251/251 |
| Corrected acquisition, stand-in | Scripted team, 10 seeds, no API | Does the equal-cost method run end to end with controls? | Runs; development curves only, not evidence about LLM agents |
| Hard-cases headroom | 480 simulated cases | Can learning beat a rule on harder cases? | No: learned 0.186 vs. rule 0.160. Simulated, so no paid run followed |
| Midterm reruns (10 Nov) | Live app and harness, a few trips | Firm vs. flexible end to end, caching, refusals, cancellations, three travelers | The firm trip rebooks; the flexible one continues at $0. Three travelers: 1 success, 1 failure |
| Pass-3 capped pilot | $1.63 | Enough headroom for learning to beat the rule? | NO-GO: +0.029 [+0.016, +0.046] vs. a required lower bound of 0.05. Ran anyway with a declared null |
| **Third pass, sealed** (16 Nov) | 150 + 150 database routes, 538 changes | Decision-aware vs. random at equal cost | Not supported: −0.0010 [−0.0108, +0.0088]. Rule J 0.212 vs. original team 0.403 (−0.192) and full-history 0.279 (−0.067); learned +0.080 vs. rule |
| Pass-3 ablations | 28–69 cases each | Summarized and role-scoped context, single agent | None conclusive. Summarized context matched full at 52–59% of the tokens |
| **Part 2: flights, hotels and restaurants** | | | |
| Capped pilot | 6 histories per domain, $0.35 | Does the setup work before paying for training? | Found 3 problems (infeasible changes, encoder slips, ambiguous relays); fixed, data discarded |
| **Restaurants** | 60 + 60 cities; 59 tasks, 327 changes | Does memory with the rule carry over? | Rule 99.9% success, J 0.171 vs. 0.428 (−0.273). Decision accuracy 92.0% vs. LLM 39.1% |
| **Full trips** | 100 + 100 routes; 99 tasks, 497 changes | Same, when one part's change can break a whole-trip limit | Rule 95.1% success, J 0.149 vs. 0.419 (−0.277). Learned 0–20% on cancellations |
| Replay-selection simulation | Train banks, 10 seeds, CPU | Decision-aware vs. random, cost-weighted random, uncertainty | Beat random only by buying cheap labels. Against cost-weighted random: tied (restaurants), lost (trips) |
| **Part 3: Schema Agent** | | | |
| Pilots, both systems | 14 requests per round, 3 rounds | Are the harness and prompts fair to both systems? | 3 artifacts found and fixed for both (example list, part names, parser) |
| Schema v1 (superseded) | 210 requests | First full Schema Agent run | A tool crashed on an unneeded table; all 210 rerun after the fix |
| **Fixed vs. Schema Agent** | 210 requests per system; 293 / 332 changes | Does reading the request first help, for any mix? | Valid 82.4%→94.3% (+11.9 [+6.7, +17.6]); end-to-end 77.4%→88.7%; recovery J 0.228→0.195 |
| By request type | 30 per type | Where does the gain come from? | Hotel + dinner 43%→100%, hotel 73%→90%, flight + hotel 93%→100%; three ties; hotel-only recovery weaker |
| **Offline code tests** | about 2 minutes, no API calls | Multi-part domains and Schema Agent (22), acquisition (36), learning (20), harness/runtime/end-to-end (14), protocol/held-out/pilot (14), live app/tasks/MCP (12), MetaAgent (11) | 129 pass |
| **Executable-schema study** (13–14 Dec) | Offline, $0 | DSL, interpreter, checker, calibration, baselines, dataset builder | 52 further tests in `tests/test_sem_*.py`. The whole suite, 181 tests, passed on 14 Dec |

### Appendix C. Decision log (35 decisions; copy the table in `report/final_report.tex`, Appendix "Decision Log")

The most consequential decisions:
1. **Fixed MetaAgent team, no LLM training, first action only.** This isolates the intervention decision, and any
   controller can then be scored from the replay bank.
2. **`gpt-4o-mini` for every role, for cost.** `gpt-4o` gave an uncertain +18 points [0, +37] (n=17) at more than ten
   times the cost.
3. **Three actions, and changes with no valid plan dropped.** Clarify and escalate would need a user simulator.
4. **Checkpoint after a valid plan, and replay every action twice** for LLM actions. The oracle chooses on replicate 1
   and is scored on replicate 2.
5. **Loss J with λ = 0.25 fixed before any pilot.** Break-even with always-retrieve is at λ = 0.023.
6. **Typed records with a firm/flexible flag and source ids in PostgreSQL, not summaries.** Summaries erased the
   deciding fact in pass 1 (−12 points on retrieve).
7. **Paired histories that differ in one statement.** This gave the probes: 100%/0% vs. 78%/34%.
8. **Hand-designed yes/no facts** (22/23/29) as the decision state.
9. **Hidden checker outside the agents' sandbox.** 0 flagged tool calls in passes 3–5.
10. **Seal, pre-register and freeze, then report the null result.** Pass 3 ran despite a NO-GO pilot, with the null
    declared in advance.
11. **Adopt the pre-declared rule** once learning matched it (pass 2) and then lost to it by 0.080 (pass 3).
12. **The same coordinator, tools, model and requests in both arms of Part 3,** which isolates request understanding.
13. **Every harness fix applied to all systems.** All 210 requests were rerun after a crash, not only the failures.
14. **Hard spending caps per ledger.** API keys only in an untracked `.env`.

### Appendix D. Spend, scale and reproduction

| Stage | Recorded spend | Notes |
|---|---|---|
| Passes 1–2 (incl. live-demo checks) | $21.62 | About $1 of early setup tests was not recorded |
| Pass 3 | $14.00 | Pilot $1.63, train $4.72, final $7.02, ablations $0.62 |
| Pass 4 | $20.97 | Restaurants $7.61 (incl. about $1.07 aborted run), trips $13.36 |
| Pass 5 | $9.97 | Fixed arm $3.65, Schema Agent v2 $2.99, the rest pilots and the superseded v1 run |
| **Total** | **$66.56** | |
| Executable-schema study (Dec 13–14) | $0 | Offline only; local model on a laptop |

Passes 4–5 alone ran 1,268 histories, 2,601 change points, 13,829 replays and 80,894 LLM calls.

**Reproduction.** Set up with `setup.sh`: Docker PostgreSQL and a Python 3.12 virtual environment. `recover` is
deliberately not installed into `.venv`, so agent code cannot import the checker. Run everything with
`PYTHONPATH=$PWD`.
- **Tests:** `.venv/bin/python -m pytest -q`.
- **Pass 2 reanalysis:** `python experiments/review/pass2_reanalysis.py`.
- **Pass 3:** `python -m recover.heldout` (audit, freeze, train, final, analyze).
- **Pass 4:** `python -m recover.multi.run {build,bank,freeze,analyze} --domain {dinner,trip}`, then
  `python -m recover.multi.report`.
- **Pass 5:** `python -m recover.multi.general_run {build,bank,analyze}`, then `python -m recover.multi.general_report`.
- **Report figures:** `.venv/bin/python report/figs/make_figures.py` (reads stored results; no API calls).
- **Executable-schema study:** `python -m recover.sem.feasibility {calibration,headroom,costs,summary}`.

**Results files:**
- `experiments/results_second_pass.log`;
- `experiments/heldout/results/`;
- `experiments/pass4/{dinner,trip}/results.json`;
- `experiments/pass5/results.json`;
- `experiments/sem/feasibility_summary.json`.

### Appendix E. Detailed result tables

**E.1 Pass 2 acquisition (sealed; later found confounded)**

| Contrast (flat controller) | Difference in J |
|---|---|
| Decision-aware − random (primary) | −0.0163 [−0.0200, −0.0124] |
| Decision-aware − passive | −0.0139 [−0.0184, −0.0097] |
| Decision-aware − uncertainty | −0.0016 [−0.0049, +0.0015] |
| Primary, overhead at 100× price | −0.0131 [−0.0169, −0.0089] |
| Mealy: decision-aware − random | +0.0000 [−0.0059, +0.0059] |

**E.2 Pass 3 acquisition (pre-registered, sealed)**

| Decision-aware minus | Difference in J |
|---|---|
| random, argmin (**primary**) | −0.0010 [−0.0108, +0.0088] |
| cost-weighted random, argmin | −0.0091 [−0.0204, +0.0013] |
| uncertainty, argmin | −0.0132 [−0.0223, −0.0048] |
| passive, argmin | −0.0344 [−0.0440, −0.0252] |
| random, deployed | −0.0013 [−0.0082, +0.0058] |
| cost-weighted random, deployed | −0.0004 [−0.0111, +0.0097] |
| uncertainty, deployed | +0.0017 [−0.0062, +0.0093] |
| passive, deployed | −0.0084 [−0.0149, −0.0018] |

**E.3 Pass 3: every system on the final split (538 changes)**

| System | J | Success | Cost/change | Unneeded |
|---|---|---|---|---|
| Cross-fit oracle | 0.192 | 96.7% | $0.00097 | 0% |
| **Dependency rule (ours)** | **0.212** | 96.7% | $0.00109 | 0.2% |
| Learned compact | 0.266 | 94.6% | $0.00130 | 6% |
| Living-spec LLM | 0.276 | 95.4% | $0.00141 | 14% |
| Full-history LLM | 0.279 | 92.8% | $0.00127 | 12% |
| Rule, retrieve when firing | 0.281 | 96.7% | $0.00152 | 0.2% |
| Learned flat, compact's facts | 0.289 | 96.9% | $0.00158 | 15% |
| Learned flat | 0.292 | 96.7% | $0.00159 | 7% |
| Learned flat, top 4 | 0.305 | 92.4% | $0.00140 | 10% |
| Always retrieve | 0.363 | 96.7% | $0.00202 | 54% |
| Always revise | 0.387 | 96.7% | $0.00217 | 54% |
| Original team | 0.403 | 92.6% | $0.00202 | 54% |
| Always continue | 0.461 | 53.9% | $0 | 0% |

**E.4 Pass 3 ablations (success, variant minus full)**

| Ablation | n | Difference |
|---|---|---|
| Summarized, retrieve | 69 | 0.000 [−0.043, +0.042] |
| Summarized, revise | 69 | 0.000 [0.000, 0.000] |
| Role-scoped, retrieve | 69 | −0.029 [−0.071, 0.000] |
| Role-scoped, revise | 69 | −0.015 [−0.046, 0.000] |
| Single agent, retrieve | 28 | +0.036 [0.000, +0.107] |
| Single agent, revise | 28 | −0.071 [−0.182, 0.000] |

**E.5 Live app on free-form prompts (48 changes)**

| System | Valid | J | Ours minus |
|---|---|---|---|
| **Ours** | 93.8% | **0.177** | |
| Full-history LLM | 91.7% | 0.214 | −0.037 [−0.117, +0.059] |
| Always retrieve | 93.8% | 0.325 | −0.148 [−0.208, −0.103] |
| Always continue | 68.8% | 0.313 | −0.136 [−0.251, −0.009] |
| Always revise | 91.7% | 0.427 | −0.250 [−0.334, −0.189] |
| Original team | 91.7% | 0.434 | −0.257 [−0.355, −0.170] |

**E.6 Pass 4 decision accuracy by change type** (rule / learned / oracle, %)

| Domain | Change | n | Rule / learned / oracle |
|---|---|---|---|
| Restaurants | Closed | 65 | 90.8 / 90.8 / 95.4 |
| Restaurants | Cuisine | 38 | 81.6 / 52.6 / 92.1 |
| Restaurants | Price | 132 | 93.9 / 93.9 / 97.7 |
| Restaurants | Rating | 92 | 94.6 / 94.6 / 95.7 |
| Trips | Dinner closed | 30 | 93.3 / 93.3 / 96.7 |
| Trips | Dinner cuisine | 46 | 93.5 / 47.8 / 97.8 |
| Trips | Dinner price | 66 | 100 / 100 / 100 |
| Trips | Flight cancel | 13 | 92.3 / 0.0 / 100 |
| Trips | Flight delay | 161 | 95.0 / 93.7 / 98.8 |
| Trips | Flight fee | 27 | 92.6 / 91.9 / 100 |
| Trips | Hotel cancel | 20 | 100 / 20.0 / 100 |
| Trips | Hotel price | 102 | 96.1 / 95.3 / 99.0 |
| Trips | Hotel pet rule | 32 | 78.1 / 59.4 / 93.8 |

**E.7 Pass 5 by request type** (fixed / Schema Agent; 30 requests each)

| Type | Valid | Missed part | End-to-end | Rec. success | Rec. J |
|---|---|---|---|---|---|
| F | 86.7 / 86.7 | 10.0 / 6.7 | 81.7 / 85.8 | 93.3 / 98.8 | 0.205 / 0.116 |
| H | 73.3 / 90.0 | 23.3 / 10.0 | 66.7 / 70.8 | 88.9 / 70.0 | 0.242 / 0.410 |
| D | 90.0 / 90.0 | 10.0 / 10.0 | 84.2 / 84.2 | 93.5 / 93.5 | 0.240 / 0.190 |
| F+H | 93.3 / 100 | 3.3 / 0.0 | 87.5 / 98.3 | 92.0 / 98.0 | 0.230 / 0.139 |
| F+D | 96.7 / 96.7 | 0.0 / 0.0 | 93.3 / 92.5 | 96.1 / 95.1 | 0.286 / 0.250 |
| H+D | 43.3 / 100 | 50.0 / 0.0 | 36.7 / 93.3 | 81.8 / 91.7 | 0.332 / 0.210 |
| F+H+D | 93.3 / 96.7 | 6.7 / 3.3 | 91.7 / 95.8 | 98.0 / 99.0 | 0.122 / 0.105 |
| All | 82.4 / 94.3 | 14.8 / 4.3 | 77.4 / 88.7 | 93.2 / 93.2 | 0.228 / 0.195 |

Within each system, recovery J for always retrieve / always revise / oracle was 0.400 / 0.492 / 0.193 (fixed) and
0.333 / 0.407 / 0.159 (Schema Agent).

### Appendix F. Figure inventory (existing files; use these, do not invent plots)

| File | Shows | Suggested use |
|---|---|---|
| `report/figs/fig_benchmarks.pdf` | Recovery J on every test with an original-team baseline (two sealed flight tests, restaurant and trip splits); ours vs. benchmarks, oracle as a dash | **Main results figure** |
| `report/figs/fig_pass4_accuracy.pdf` | Pass 4 decision and intervention accuracy per system | Results, Part 2 |
| `report/figs/fig_pass4_acquisition.pdf` | Pass 4 acquisition at equal spend: held-out J vs. budget, 10 seeds | Learning result |
| `report/figs/fig_pass5_types.pdf` | Pass 5 valid initial plans by request type | Results, Part 3 |
| `experiments/figures/fig6_paired_decisions.pdf` | Pass 2 probes: intervention share by whether the plan was still valid | **Mechanism figure** |
| `experiments/figures/fig1_learning_curves.pdf` | Pass 2 learning curves vs. acquisition budget | Appendix |
| `experiments/figures/fig2_acquisition_effects.pdf` | Pass 2 acquisition contrasts | Appendix |
| `experiments/review/fig_labels.pdf` | Labels bought per budget, which revealed the confound | Appendix |
| `experiments/figures/fig3_tradeoff.pdf` | Pass 2 success vs. recovery cost, with equal-J lines | Appendix |
| `experiments/figures/fig4_learned_vs_baselines.pdf` | Learned flat/Mealy minus each baseline | Appendix |
| `experiments/figures/fig5_best_action.pdf` | The best first action depends on the change type | Appendix or Discussion |
| `experiments/figures/fig7_success_by_change.pdf` | Success by change type and system | Appendix |
| `experiments/figures/fig8_encoder_accuracy.pdf` | Encoder accuracy before/after the JSON-mode fix | Appendix (memory quality) |
| `experiments/figures/fig9_recovery.pdf` | Recovery success of the LLM actions, pass 1 vs. 2 | Appendix |
| `experiments/figures/fig10_ablations.pdf` | Pass 1 ablations | Appendix |
| `experiments/figures/fig11_live_comparison.pdf` | Live app: valid plan after change and recovery cost | Appendix |
| `experiments/heldout/figures/outcome_vs_acquisition_cost.png` | Pass 3 held-out J vs. acquisition cost | Appendix |
| `experiments/heldout/figures/deployment_cost_vs_loss.png` | Pass 3 J vs. deployment cost; the rule sits next to the oracle | Appendix or Results |

The final report's TikZ figures (architecture, counterfactual replay, Part 3 comparison) are in
`report/final_report.tex` and can be reused directly.

### Appendix G. Division of labor and contributions

Sources: the commit history, pull requests #1–#9, `HANDOFF.md`, `midterm.md` and `README.md`. Copy the detailed table
and commit record from `report/final_report.tex` (Appendix A, "Division of Labor and Contributions"), and add the last
row below.

| Area | Ayush Verma | Arya Shidore | Sriya Rallabandi |
|---|---|---|---|
| MetaAgent setup, `recover` package, pass 1 (24–25 Oct) | | built and ran | |
| Pass 2 sealed test, live app, figures, setup guide (4 Nov) | | built and ran | |
| First report draft, pass-3 data setup, hard-case study (5 Nov) | | built | |
| Harness hardening, corrected acquisition, post-seal review (6 Nov) | built | | |
| Pass-3 protocol: held-out code, audit, pre-registration draft | designed and built | | completed the pre-registration |
| Midterm reruns and recomputation of pass-2 numbers (10 Nov) | | | ran and wrote up |
| Pass 3: pilot, freeze, train and final banks, sealed analysis (15–16 Nov) | | | ran (Sriya's key, $14.00) |
| Part 2 (pass 4) and Part 3 (pass 5) (26 Nov) | | built and ran (new key, $30.94) | |
| Reports and presentations | `report.tex` rewrite | first draft, extended and final reports, mid-review deck | `midterm.md`, pass-3 results write-up |
| **Executable-schema research direction (13–14 Dec)** | Prior-art review; offline feasibility package (`recover/sem/`: DSL, checker, calibration, baselines, calendar domain, local-model pilot, $0); dataset and local training/evaluation pipeline (built, not run); team docs (`CLAUDE.md`, README/HANDOFF/GETTING_STARTED updates); this source pack | | |

**Highlights per member** (expand from the final report's longtable):
- **Ayush:**
  - created the repository;
  - rebuilt the checkpoint-replay runtime (ids, versioned checkpoints, refuse-to-resume, sandboxed executor);
  - wrote the learning and acquisition pipeline (corrected EVSI scorer, cost-weighted random control, single budget
    ledger);
  - led the pass-2 post-seal review that withdrew the confounded claim;
  - designed the pass-3 protocol;
  - led the executable-schema direction.
- **Arya:**
  - set up MetaAgent;
  - built the original `recover` package (task generator, hidden checker, encoder, typed memory, checkpointable team,
    replay bank, controllers) and ran pass 1;
  - ran pass 2 and the live app;
  - set up the pass-3 database routes;
  - designed and ran passes 4–5, including the Schema Agent;
  - wrote the final report and figures.
- **Sriya:**
  - ran the midterm reruns (`midterm.md`);
  - fixed evaluator separation for the pass-3 audit;
  - ran pass 3 end to end (pilot, pre-registration, freeze, banks, ablations, sealed analysis, figures, write-up).

### Appendix H. Suggested paper outline with page budget (8 pages main)

| Section | Pages | Content (sections of this file) |
|---|---|---|
| Abstract | — | §1 |
| 1 Introduction (motivation, RQs, contributions) | 1.0 | §2, §3; the Ana/Ben example; `fig_benchmarks.pdf` |
| 2 Related Work | 0.6 | §12.1, grouped as in §12 |
| 3 System Architecture | 1.4 | §4: architecture figure, memory, state and checkpoints, persistence table, Schema Agent, coordinator |
| 4 Methodology | 1.0 | §5: replay figure, J, metrics, benchmarks, data table, safeguards |
| 5 Results | 2.4 | §6.1–6.6: Tables for Parts 1, 2, 3 and the ΔJ summary; the probes figure; the learning result |
| 6 Discussion and Vision | 0.9 | §7, §9 (the vision figure labelled "proposed"), §10 in one paragraph |
| 7 Conclusion | 0.3 | §8 |
| Limitations, Ethics | (not counted) | §11 |
| Appendices | (not counted) | Architecture details, every test, decision log, spend and reproduction, detailed tables, figures, division of labor, midterm commitments vs. outcomes |
