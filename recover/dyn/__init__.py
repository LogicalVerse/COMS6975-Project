"""Pass 6: Approach 3 with a dynamic task schema and a stronger fixed-schema baseline. Offline-tested; no paid call made yet.

The SQL tables stay fixed. What becomes dynamic is the TASK schema: which parts can be booked, their attributes, how
each attribute is compared and how cost is shared. It is built once per dataset from data, not typed by hand.

  parsers.py      allowlisted value parsers and the typed constraint engine (no model text is ever executed)
  profile.py      deterministic data profile of a new dataset: what the schema coordinator reads ($0)
  catalog.py      the catalog format, its validator (columns exist, parsers cover the data, every comparison runs),
                  the hand-written reference catalog (system D) and generated-vs-reference agreement
  costs.py        pass-6 ledger: the shared ledger plus Claude prices (recover/ledger.py is hashed by frozen passes)
  coordinator.py  the schema coordinator: Claude Fable 5.2 reads the profile and writes the catalog, with at most
                  two repair rounds driven by the validator
  tools.py        AGENT-VISIBLE catalog-driven tools: show_options / check_booking with zero-option diagnostics
  world.py        per-request tables cut from the raw CSVs (raw column names + id), and the pass-6 routes
  requests.py     the three request sets (known / new limits / new parts), the hidden request, and an oracle and
                  checker written independently of the catalog and tools
  reader.py       per-request reader (gpt-4o-mini) with the quote check; agreement with the hidden request by meaning
  teams.py        the code-derived AUTO catalog (Fixed+), team specs, input, context files, plan parsing, sandbox
  run.py          runner: first plans (systems A, B, C, D, E, E0, G) and recovery branches, pass-6 ledger, mock mode
  recovery.py     changes to booked rows, the team's own memory, engine-computed facts, the pre-declared rule
  continuity.py   pass 5's fixed team (A) and Schema Agent (C), unchanged, on pass-6 requests
  paraphrase.py   cheap-model rewording with code checks that no deciding token, firmness or hedge is lost
  optimize.py     equal-rounds prompt optimization on development (same optimizer and rounds for B and E)
  analyze.py      valid first plans with a cluster bootstrap over routes, paired differences, the stop rule

Plan and decisions: experiments/pass6/approach3_dynamic_schema.txt. Outputs go to experiments/pass6/.
"""
