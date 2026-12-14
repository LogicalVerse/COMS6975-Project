"""SEM (Selective Executable Memory): offline feasibility code for the ICML 2027 method study.

A program in a restricted typed DSL (dsl.py) is compiled once per conversation and reused on a stream of future
events, returning VALID / BROKEN / ABSTAIN per event. This package holds the pieces needed to test, before any paid run
or training, whether that idea has headroom over deterministic and post-hoc controls:

  calibrate   conversation-level (clustered) risk certification for three-way decisions, Learn-then-Test style
  feasibility calibration feasibility simulation and headroom diagnostics; writes experiments/sem/
  catalog     public tool catalog (what a generator may read) over the TravelPlanner sandbox tables
  dsl         restricted JSON DSL, allowlisted Kleene three-valued interpreter (no eval/exec)
  domain      open-requirement travel generator (hidden spec kept apart from any program)
  checker     independent per-kind checker and oracle (does not use the DSL interpreter)
  events      synthetic event sampler, including requirement changes
  solver      program-side solver (cheapest plan a given program certainly accepts)
  errors      frozen error model (sensitivity map only) and deterministic ambiguity expander for B5
  systems     decision systems: degenerate, B1-B10, ensembles, hindsight reference
  costmodel   per-conversation execution cost and break-even event counts

Everything is new code beside the frozen passes 1-5, which it does not modify.
"""
