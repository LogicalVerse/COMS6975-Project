"""Acquisition over a revealed-on-demand bank: leakage, repeats, replicates, config mixing, budget, value of a node."""
import copy

import numpy as np
import pytest

from recover import config
from recover.learn import acquire as aq
from recover.learn.records import FEATURES

A = list(config.ACTIONS)


def make_records(n_ctx=60, J=None, usd=None, reps=2, dev_every=4, seed=0, lam=0.25, noise=None):
    """Schema-complete synthetic records. J(state, action, rng) and usd(action) define the hidden outcomes."""
    rng = np.random.RandomState(seed)
    J = J or (lambda x, a, r: (0.0 if a == ("revise_validate" if x["hits_plan"] else "continue") else 0.4)
              + (0.0 if a == "continue" else 0.1))
    usd = usd or (lambda a: {"continue": 0.0, "retrieve_validate": 0.001, "revise_validate": 0.002}[a])
    rows = []
    for c in range(n_ctx):
        x = {p: bool(rng.rand() < 0.5) for p in FEATURES}
        task = f"t{c // 2}"
        for a in A:
            for rep in ([1] if a == "continue" else range(1, reps + 1)):
                j = J(x, a, rng)
                rows.append({
                    "record_id": f"n{c}-{a}-{rep}", "context": f"c{c}", "action": a, "rep": rep,
                    "group": {"task": task, "split": "train", "dev": (c // 2) % dev_every == 0, "history": f"h{c}"},
                    "checkpoint": {"id": f"k{c}", "team_hash": "T", "model": "m", "encoder_usd": 0.0},
                    "continuation": {"H": 8, "max_turns_per_state": 4, "code": {"x": "1"}},
                    "visible": {"predicates": x, "predicate_code": "P"},
                    "target": {"J": j, "U": float(j < 0.3), "metric": "success", "lambda": lam, "c0_usd": 0.001},
                    "outcome": {"usd": usd(a)}})
    return rows


def run(records, strategy, frac=0.3, seed=0, cpu=config.CPU_USD_PER_HOUR, budget=None):
    bank = aq.RevealBank(records)
    r = aq.Run(bank, strategy, seed, cpu)
    budget = frac * bank.full_cost(r.floor()) if budget is None else budget
    return r.run(budget), budget, bank


def bought(r):
    return [e["node"] for e in r.log if e["phase"] in ("seed", "acquire")]


@pytest.mark.parametrize("strategy", aq.STRATEGIES)
def test_unrevealed_outcomes_never_influence_selection(strategy):
    recs = make_records()
    first, budget, _ = run(recs, strategy)
    seen = {e["node"] for e in first.log if e["node"]}   # bought, seeded, or censored (paid for, partly)
    rng = np.random.RandomState(1)
    scrambled = copy.deepcopy(recs)
    for r in scrambled:   # every outcome the first run never revealed, including its realized cost, is changed
        if r["record_id"] not in seen:
            r["target"]["J"], r["target"]["U"] = float(rng.rand()), float(rng.rand() < 0.5)
            r["outcome"]["usd"] = float(rng.rand() * 0.003)
    second, _, _ = run(scrambled, strategy, budget=budget)   # same absolute budget: the bank total is not a selector input
    assert [e["node"] for e in second.log] == [e["node"] for e in first.log]


@pytest.mark.parametrize("strategy", aq.STRATEGIES)
def test_no_node_is_bought_twice_and_replicates_come_in_order(strategy):
    recs = make_records(n_ctx=24)
    r, _, bank = run(recs, strategy, frac=1.0)
    nodes = bought(r)
    assert len(nodes) == len(set(nodes))
    for rid in nodes:
        c, a, rep = bank.nodes[rid]
        assert rep == 1 or nodes.index(bank.cell[(c, a, rep - 1)]) < nodes.index(rid)
    with pytest.raises(ValueError, match="already revealed"):
        bank.reveal(nodes[0])
    rids, _, _ = r._rows()
    assert len(rids) == len(set(rids)) == len(bank.revealed)   # one training row per distinct replicate


def test_a_cell_with_one_replicate_cannot_yield_a_second():
    recs = [r for r in make_records(n_ctx=10) if not (r["context"] == "c3" and r["rep"] == 2)]
    bank = aq.RevealBank(recs)
    assert not bank.contexts["c3"]["dev"] and not bank.contexts["c5"]["dev"]
    bank.reveal(bank.cell[("c3", "revise_validate", 1)])
    assert ("c3", "revise_validate", 2) not in bank.cell
    assert all(bank.nodes[r][:2] != ("c3", "revise_validate") for r in bank.eligible())
    assert not [r for r in bank.pool if bank.nodes[r][1] == "continue" and bank.nodes[r][2] > 1]
    with pytest.raises(ValueError, match="not eligible"):
        bank.reveal(bank.cell[("c5", "retrieve_validate", 2)])   # rep 2 before rep 1


def test_dev_contexts_are_never_purchasable():
    r, _, bank = run(make_records(), "random", frac=1.0)
    assert not [n for n in bought(r) if bank.contexts[bank.nodes[n][0]]["dev"]]


def test_configurations_are_never_pooled_and_cache_keys_track_them(monkeypatch):
    recs = make_records()
    mixed = copy.deepcopy(recs)
    mixed[0]["target"]["lambda"] = 0.5
    with pytest.raises(ValueError, match="mix"):
        aq.RevealBank(mixed)
    mixed = copy.deepcopy(recs)
    mixed[0]["continuation"]["H"] = 6
    with pytest.raises(ValueError, match="mix"):
        aq.RevealBank(mixed)
    other = make_records(lam=0.5)
    k1 = aq.cache_key(aq.RevealBank(recs), ["decision"], 2, 0.05, [0.1])
    assert k1 != aq.cache_key(aq.RevealBank(other), ["decision"], 2, 0.05, [0.1])          # labels changed
    assert k1 != aq.cache_key(aq.RevealBank(recs), ["decision"], 2, 5.0, [0.1])             # overhead price
    assert k1 == aq.cache_key(aq.RevealBank(recs), ["decision"], 2, 0.05, [0.1])
    monkeypatch.setattr(aq, "_code", lambda: {"learn/acquire.py": "edited"})
    assert k1 != aq.cache_key(aq.RevealBank(recs), ["decision"], 2, 0.05, [0.1])            # code changed


@pytest.mark.parametrize("strategy", aq.STRATEGIES)
@pytest.mark.parametrize("frac", [0.06, 0.17, 0.6])
def test_budget_is_never_exceeded(strategy, frac):
    r, budget, _ = run(make_records(), strategy, frac=frac, cpu=500.0)   # expensive CPU: overhead matters
    assert r.spent <= budget + 1e-12
    assert abs(sum(e["cost"] for e in r.log) - r.spent) < 1e-9


def test_budget_below_the_shared_seed_cost_is_refused():
    with pytest.raises(ValueError, match="seed"):
        run(make_records(), "decision", frac=0.001)


def test_realized_cost_above_expectation_is_censored_not_overspent():
    recs = make_records(n_ctx=20)
    seeds = set(aq.Run(aq.RevealBank(recs), "random", 0).seed_nodes)
    for rec in recs:   # unseen revise runs cost far more than the seed data suggest: the first one hits its cap
        if rec["action"] == "revise_validate" and rec["record_id"] not in seeds:
            rec["outcome"]["usd"] = 0.05
    bank = aq.RevealBank(recs)
    r = aq.Run(bank, "random", 0)
    budget = r.spent + 0.01
    r.run(budget)
    assert r.censored and r.spent == budget and r.log[-1]["phase"] == "censored"
    assert r.log[-1]["node"] not in bank.revealed


def test_same_seed_nodes_and_overhead_charged_by_work():
    recs = make_records()
    runs = {s: run(recs, s, frac=0.2, cpu=config.CPU_USD_PER_HOUR_SENSITIVITY)[0] for s in aq.STRATEGIES}
    assert len({tuple(r.seed_nodes) for r in runs.values()}) == 1
    assert runs["decision"].overhead_usd > runs["uncertainty"].overhead_usd > 0 == runs["random"].overhead_usd


def _diagnostic_records():
    """Two kinds of context. 'Settled' (hits_plan False): continue is clearly best and revise's outcome is very noisy
    but always far worse, so learning more about it changes nothing. 'Contested' (hits_plan True): retrieve and revise
    are close, and which is better depends on chg_fee, which only data reveal."""
    def J(x, a, rng):
        if not x["hits_plan"]:
            return {"continue": 0.0, "retrieve_validate": 0.5, "revise_validate": 1.5 + rng.normal(0, 0.6)}[a]
        good = "retrieve_validate" if x["chg_fee"] else "revise_validate"
        return {"continue": 1.0}.get(a, 0.2 if a == good else 0.35)
    return make_records(n_ctx=120, J=J, reps=3, seed=4)


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_high_uncertainty_that_cannot_change_a_decision_is_not_prioritised(seed):
    """Premise: revise nodes in 'settled' contexts where EVERY tree prefers continue, with predictive SD >= 0.4 J.
    Claim: their value of information is ~0 on average and the decision batch rarely contains them."""
    bank = aq.RevealBank(_diagnostic_records())
    r = aq.Run(bank, "decision", seed)
    r.run(0.05 * bank.full_cost(r.floor()))                       # early: some decisions are still open
    elig = bank.eligible()
    F, Fp, data = r.posterior()
    sd, agree = Fp.std(axis=0), (Fp.argmin(axis=2) == A.index("continue")).mean(axis=0)
    i = lambda n: r.Ridx[bank.nodes[n][0]]
    settled = [n for n in elig if bank.nodes[n][1] == "revise_validate" and agree[i(n)] == 1.0 and sd[i(n), 2] >= 0.4]
    assert len(settled) >= 5                                       # the premise holds: very uncertain, decision fixed
    rids, D, y = data
    G0pi = aq.PoissonForest(aq.M_REFIT, r.seed).fit(rids, D, y).predict(r.DR).mean(axis=0).argmin(axis=1)
    top = sorted(settled, key=lambda n: -sd[i(n), 2])[:10]
    assert np.mean([r.evsi(n, Fp, data, G0pi, r.sigma()) for n in top]) <= 1e-3
    batch, _ = r.select(elig)
    assert sum(n in set(settled) for n in batch) <= 2


def test_value_of_information_is_zero_once_the_policy_is_right():
    bank = aq.RevealBank(_diagnostic_records())
    r = aq.Run(bank, "decision", 0)
    r.run(0.3 * bank.full_cost(r.floor()))
    _, info = r.select(bank.eligible())
    assert max(info["evsi"].values()) <= 1e-12 and r.diag["positive_evsi_share"][-1] == 0.0


def test_decision_buys_informative_not_merely_cheap_or_uncertain_nodes():
    recs = _diagnostic_records()
    out = {}
    for s in ("uncertainty", "decision"):
        r, _, bank = run(recs, s, frac=0.25)
        acq = [n for n in bought(r)[len(r.seed_nodes):]]
        out[s] = sum(not bank.contexts[bank.nodes[n][0]]["state"]["hits_plan"] for n in acq) / len(acq)
    assert out["decision"] < 0.5 < out["uncertainty"]
