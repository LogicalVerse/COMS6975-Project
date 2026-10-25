"""Learning components on a synthetic bank whose best action is a known function of two predicates."""
import numpy as np

from recover import config
from recover.learn.acquisition import STRATEGIES, Simulator
from recover.learn.bank import Bank
from recover.learn.models import MealyController, fit_controllers
from recover.memory.state import PREDICATES


def synthetic_bank(n=120, seed=0):
    rng = np.random.RandomState(seed)
    X = (rng.rand(n, len(PREDICATES)) < 0.5).astype(float)
    i_hit, i_after = PREDICATES.index("hits_plan"), PREDICATES.index("delay_after_limit")
    outcomes, valid = {}, []
    for c in range(n):
        invalid = X[c, i_hit] > 0.5 and X[c, i_after] > 0.5
        valid.append(not invalid)
        outcomes[(c, "continue", 1)] = {"success": not invalid, "satisfaction": float(not invalid), "usd": 0.0,
                                        "plan_changed": False}
        for rep in (1, 2):
            outcomes[(c, "retrieve_validate", rep)] = {"success": True, "satisfaction": 1.0, "usd": 0.6 if invalid else 0.3,
                                                       "plan_changed": invalid}
            outcomes[(c, "revise_validate", rep)] = {"success": True, "satisfaction": 1.0, "usd": 0.4, "plan_changed": True}
    return Bank([f"c{i}" for i in range(n)], [f"t{i // 2}" for i in range(n)], X, outcomes, valid, 1.0)


def test_mealy_finds_the_two_relevant_predicates():
    bank = synthetic_bank()
    ctrls = fit_controllers(bank, bank.nodes(), seed=0)
    used = {PREDICATES[p] for p in ctrls["mealy"].used}
    assert {"hits_plan", "delay_after_limit"} <= used
    assert len(used) <= config.MEMORY_BUDGET
    acts = ctrls["mealy"].act(bank.X)
    oracle = [min(config.ACTIONS, key=lambda a: bank.J(c, a, 1)) for c in range(len(acts))]
    assert np.mean([a == o for a, o in zip(acts, oracle)]) > 0.9


def test_mealy_online_state_matches_batch():
    bank = synthetic_bank()
    m = fit_controllers(bank, bank.nodes(), seed=0)["mealy"]
    for x, batch in zip(bank.X, m.act(bank.X)):
        state = m.step(m.initial_state(), {p: bool(v) for p, v in zip(PREDICATES, x)})
        assert m.output(state) == batch


def test_shared_action_penalty_is_zero_when_one_action_fits_all():
    J = np.array([[0.0, 0.1, 0.2], [0.0, 0.3, 0.1]])
    assert MealyController._G(J) == 0.0
    assert MealyController._G(np.array([[0.0, 1.0, 1.0], [1.0, 0.0, 1.0]])) > 0


def test_all_strategies_respect_budget_and_start_from_same_seed_labels():
    bank = synthetic_bank()
    seeds = set()
    for s in STRATEGIES:
        sim = Simulator(bank, s, seed=3)
        seeds.add(tuple(sim.labeled))
        budget = 0.2 * sim.total_cost
        labeled = sim.run_until(budget)
        over = sim.spent - budget
        assert over <= max(sim.cost.values()) + 1e-9
        assert len(set(labeled)) == len(labeled)
    assert len(seeds) == 1
