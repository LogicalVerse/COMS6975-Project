"""Acquisition strategies, simulated over a precomputed training bank at equal cumulative cost.

Each strategy starts from the same seed labels and buys (context, action, replicate) outcomes until a budget
is spent; only purchased outcomes are visible to it. Costs are the recorded replay costs (zero-token labels
are charged OBSERVE_COST_FLOOR x median replay cost), and selection overhead is charged to the same budget at a
declared CPU price.
  passive     a uniformly random behaviour policy visits contexts in random order and logs one action each
  random      uniformly random unpurchased node
  uncertainty node with the highest ensemble spread of predicted J, per unit cost
  decision    node with the highest expected reduction in posterior expected regret on the training pool, per
              unit cost, estimated with hypothetical outcomes and cheap refits (+ epsilon-random exploration)
"""
import statistics
import time

import numpy as np

from recover import config
from recover.learn.models import A, Ensemble, expected_regret

STRATEGIES = ("passive", "random", "uncertainty", "decision")
REFIT_TREES = 5
BATCH = 8


def seed_labels(bank, rng):
    ctxs = rng.choice(len(bank.change_ids), size=min(config.ACQ_SEED_LABELS // len(A), len(bank.change_ids)),
                      replace=False)
    return [(int(c), a, 1) for c in ctxs for a in A]


class Simulator:
    def __init__(self, bank, strategy, seed, cpu_usd_per_hour=config.CPU_USD_PER_HOUR):
        self.bank, self.strategy, self.seed = bank, strategy, seed
        self.cpu_usd_per_hour = cpu_usd_per_hour
        self.rng = np.random.RandomState(seed)
        self.nodes = bank.nodes()
        self.median_replay = statistics.median([bank.outcomes[n]["usd"] for n in self.nodes if n[1] != "continue"]
                                               or [1e-4]) or 1e-4
        self.cost = {n: bank.node_cost(n, self.median_replay) for n in self.nodes}
        self.total_cost = sum(self.cost.values())
        self.labeled = seed_labels(bank, self.rng)
        self.spent = sum(self.cost[n] for n in self.labeled)
        self.overhead_s = 0.0
        self.passive_order = list(self.rng.permutation(len(bank.change_ids)))

    def remaining(self):
        have = set(self.labeled)
        return [n for n in self.nodes if n not in have]

    def _fit(self, n_trees=config.ENSEMBLE_SIZE, extra=()):
        base = sorted(set(self.labeled))   # order-independent fits, as in fit_controllers
        data = base + [n for n, _ in extra]
        y = [self.bank.J(*n) for n in base] + [v for _, v in extra]
        X = self.bank.X[[c for c, _, _ in data]]
        return Ensemble(n=n_trees, seed=self.seed).fit(X, [a for _, a, _ in data], y)

    def _next_batch(self):
        rem = self.remaining()
        if not rem:
            return []
        if self.strategy == "random":
            idx = self.rng.choice(len(rem), size=min(BATCH, len(rem)), replace=False)
            return [rem[i] for i in idx]
        if self.strategy == "passive":
            batch = []
            have = set(self.labeled)
            while self.passive_order and len(batch) < BATCH:
                c = int(self.passive_order.pop(0))
                a = A[self.rng.randint(len(A))]
                if (c, a, 1) not in have:
                    batch.append((c, a, 1))
            return batch
        if self.strategy == "uncertainty":
            pred = self._fit().predict_all(self.bank.X)
            spread = pred.std(axis=0)
            scores = [spread[c, A.index(a)] / self.cost[(c, a, r)] for c, a, r in rem]
            order = np.argsort(scores)[::-1][:BATCH]
            return [rem[i] for i in order]
        if self.strategy == "decision":
            return self._decision_batch(rem)
        raise ValueError(self.strategy)

    def _decision_batch(self, rem):
        n_explore = int(self.rng.binomial(BATCH, config.ACQ_EPSILON))
        explore = [rem[i] for i in self.rng.choice(len(rem), size=min(n_explore, len(rem)), replace=False)]
        base = self._fit(REFIT_TREES)
        pred = base.predict_all(self.bank.X)
        r_now = expected_regret(pred)
        # Candidates: prioritize contexts whose current decision is uncertain (cheap pre-filter).
        choice = pred.mean(axis=0).argmin(axis=1)
        p_best = np.stack([(pred.argmin(axis=2) == j).mean(axis=0) for j in range(len(A))], axis=1)
        ambiguity = 1.0 - p_best[np.arange(len(choice)), choice]
        pre = sorted(rem, key=lambda n: -(ambiguity[n[0]] + 1e-3) / self.cost[n])[:config.ACQ_CANDIDATES]
        scores = []
        for node in pre:
            c, a, _ = node
            draws = pred[self.rng.choice(pred.shape[0], config.ACQ_HYPOTHETICALS, replace=False), c, A.index(a)]
            after = [expected_regret(self._fit(REFIT_TREES, extra=[(node, float(y))]).predict_all(self.bank.X))
                     for y in draws]
            scores.append((r_now - float(np.mean(after))) / self.cost[node])
        order = np.argsort(scores)[::-1]
        picked = [pre[i] for i in order if pre[i] not in explore][:BATCH - len(explore)]
        return picked + explore

    def run_until(self, budget):
        while self.spent < budget:
            t0 = time.process_time()
            batch = self._next_batch()
            elapsed = time.process_time() - t0
            self.overhead_s += elapsed
            self.spent += elapsed / 3600 * self.cpu_usd_per_hour
            if not batch:
                break
            for n in batch:
                if self.spent >= budget:
                    break
                self.labeled.append(n)
                self.spent += self.cost[n]
        return self.labeled
