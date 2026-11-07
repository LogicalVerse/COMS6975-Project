"""Action-loss predictors and controllers.

Ensemble: bootstrap ensemble of small regression trees predicting J(context, action); its spread is the
uncertainty used by acquisition. Controllers:
  FlatController   argmin over the ensemble's mean prediction, using every candidate predicate
  MealyController  a compact abstract-state machine: states are cells of a partition built by splitting on at
                   most MEMORY_BUDGET predicates, accepting a split only when it reduces the shared-action
                   penalty G(z); it updates its state online as events arrive and outputs an action at a change
"""
import numpy as np
from sklearn.tree import DecisionTreeRegressor

from recover import config
from recover.memory.state import PREDICATES

A = list(config.ACTIONS)


def design(X, actions):
    onehot = np.zeros((len(actions), len(A)))
    for i, a in enumerate(actions):
        onehot[i, A.index(a)] = 1.0
    return np.hstack([X, onehot])


class Ensemble:
    def __init__(self, n=config.ENSEMBLE_SIZE, seed=0, features=None, max_depth=None, min_leaf=None):
        self.n, self.seed = n, seed
        self.features = features          # column subset of X (None = all predicates)
        self.max_depth, self.min_leaf = max_depth, min_leaf   # None = config values at fit time
        self.trees = []

    def _x(self, X):
        return X if self.features is None else X[:, self.features]

    def fit(self, X, actions, y):
        X = design(self._x(X), actions)
        rng = np.random.RandomState(self.seed)
        self.trees = []
        for b in range(self.n):
            idx = rng.randint(0, len(y), len(y))
            t = DecisionTreeRegressor(max_depth=self.max_depth or config.TREE_MAX_DEPTH,
                                      min_samples_leaf=self.min_leaf or config.TREE_MIN_LEAF,
                                      random_state=self.seed * 1000 + b)
            self.trees.append(t.fit(X[idx], np.asarray(y)[idx]))
        return self

    def predict_all(self, X):
        """Array (n_trees, n_contexts, n_actions) of predicted J."""
        X = self._x(X)
        out = np.empty((len(self.trees), len(X), len(A)))
        for j, a in enumerate(A):
            D = design(X, [a] * len(X))
            for b, t in enumerate(self.trees):
                out[b, :, j] = t.predict(D)
        return out

    def importances(self):
        n_pred = len(PREDICATES) if self.features is None else len(self.features)
        imp = np.mean([t.feature_importances_[:n_pred] for t in self.trees], axis=0)
        cols = list(range(len(PREDICATES))) if self.features is None else list(self.features)
        return dict(zip(cols, imp))


def expected_regret(pred):
    """Posterior expected regret of acting on the mean prediction: E_b[J_b(x, pi(x)) - min_a J_b(x, a)]."""
    choice = pred.mean(axis=0).argmin(axis=1)
    chosen = pred[:, np.arange(pred.shape[1]), choice]
    return float((chosen - pred.min(axis=2)).mean())


class FlatController:
    name = "flat"

    def __init__(self, ensemble):
        self.ensemble = ensemble

    def act(self, X):
        return [A[i] for i in self.ensemble.predict_all(X).mean(axis=0).argmin(axis=1)]

    def memory_size(self):
        imp = self.ensemble.importances()
        return sum(v > 0 for v in imp.values())


class MealyController:
    """Abstract states = cells of a predicate partition (<= MEMORY_BUDGET distinct predicates).

    Built from the ensemble's predictions on a reference pool of training contexts. A cell z is split on
    predicate p only if the weighted shared-action penalty sum |z_i| G(z_i) drops by more than `min_gain`
    per pool context. Cells with no pool support fall back to retrieve_validate (the system cannot tell the
    histories apart, so it re-reads the evidence).
    """
    name = "mealy"

    def __init__(self, memory_budget=None, min_gain=None, min_support=3):
        self.memory_budget = config.MEMORY_BUDGET if memory_budget is None else memory_budget
        self.min_gain = config.MEALY_MIN_GAIN if min_gain is None else min_gain
        self.min_support = min_support
        self.tree = None
        self.used = []

    @staticmethod
    def _G(J):
        # Shared-action penalty: best single action for the cell vs history-specific best actions.
        if len(J) == 0:
            return 0.0
        return float(J.mean(axis=0).min() - J.min(axis=1).mean())

    def fit(self, X_pool, J_pool):
        self.used = []
        self.tree = self._grow(np.arange(len(X_pool)), X_pool, J_pool)
        return self

    def _grow(self, idx, X, J):
        node = {"action": A[int(J[idx].mean(axis=0).argmin())] if len(idx) else "retrieve_validate"}
        base = len(idx) * self._G(J[idx])
        best = None
        for p in range(X.shape[1]):
            if p not in self.used and len(self.used) >= self.memory_budget:
                continue
            on, off = idx[X[idx, p] > 0.5], idx[X[idx, p] <= 0.5]
            if len(on) < self.min_support or len(off) < self.min_support:
                continue
            gain = (base - len(on) * self._G(J[on]) - len(off) * self._G(J[off])) / len(X)
            if gain > self.min_gain and (best is None or gain > best[0]):
                best = (gain, p, on, off)
        if best:
            _, p, on, off = best
            if p not in self.used:
                self.used.append(p)
            node.update(pred=p, on=self._grow(on, X, J), off=self._grow(off, X, J))
        return node

    # Online execution: the state is the vector of retained predicate values, updated as events arrive.
    def initial_state(self):
        return {p: False for p in self.used}

    def step(self, state, predicates):
        """Mealy transition on an event: refresh the retained predicates from the event's observable effects."""
        return {p: bool(predicates[PREDICATES[p]]) for p in self.used} if predicates else state

    def output(self, state):
        node = self.tree
        while "pred" in node:
            node = node["on"] if state.get(node["pred"]) else node["off"]
        return node["action"]

    def act(self, X):
        out = []
        for x in X:
            node = self.tree
            while "pred" in node:
                node = node["on"] if x[node["pred"]] > 0.5 else node["off"]
            out.append(node["action"])
        return out

    def memory_size(self):
        return len(self.used)

    def describe(self, node=None, depth=0):
        node = node or self.tree
        if "pred" not in node:
            return "  " * depth + f"-> {node['action']}\n"
        name = PREDICATES[node["pred"]]
        return ("  " * depth + f"if {name}:\n" + self.describe(node["on"], depth + 1) +
                "  " * depth + "else:\n" + self.describe(node["off"], depth + 1))


def fit_controllers(bank, labeled, seed=0, pool=None):
    """Fit flat and Mealy controllers from purchased nodes [(ctx, action, rep)].

    Labels are put in a canonical order first, so the fitted controller depends only on WHICH labels were bought,
    not on the order a strategy bought them in (the bootstrap draws would otherwise differ by order)."""
    labeled = sorted(set(labeled))
    X = bank.X[[c for c, _, _ in labeled]]
    y = [bank.J(c, a, r) for c, a, r in labeled]
    ens = Ensemble(seed=seed).fit(X, [a for _, a, _ in labeled], y)
    pool_X = bank.X if pool is None else pool
    mealy = MealyController().fit(pool_X, ens.predict_all(pool_X).mean(axis=0))
    imp = ens.importances()
    top = [p for p, v in sorted(imp.items(), key=lambda kv: -kv[1])[:config.MEMORY_BUDGET] if v > 0] or [0]
    flat_k = Ensemble(seed=seed, features=sorted(top)).fit(X, [a for _, a, _ in labeled], y)
    return {"flat": FlatController(ens), "flat_k": FlatController(flat_k), "mealy": mealy}
