"""Learned first-action policies over the decision-time working state (22 observable predicates).

LearnedPolicy (the predictor). A bootstrap ensemble of depth-limited regression trees fitted to the observed loss J of
executed (state, action) replicates. Learned parameters: each tree's split predicates and leaf values. At runtime it
takes the action with the lowest mean predicted J, unless one of the defined fallbacks applies (FALLBACK =
retrieve_validate: re-read the travelers' original statements and re-verify):
  missing     a predicate the trees read is absent or not a boolean
  unseen      fewer than POLICY_MIN_SUPPORT training replicates had this action in a state that matches on every
              predicate the trees test on this state's decision path (median over trees): no extrapolation of an
              action's loss to situations it was never run in
  ambiguous   fewer than POLICY_MIN_CONFIDENCE of the bootstrap trees agree on the best action

CompactController (memory refinement, fitted separately from the predictor, on observed outcomes only). A greedy
partition over at most k = MEMORY_BUDGET predicates. It is feature selection plus a decision tree. The only sequential
part is CompactMemory, which retains only the memory records the chosen predicates read, updated session by session.
  - A split is chosen on a structure half of the source tasks and its gain in shared-action loss is estimated on the
    other half (honest estimation). It is accepted only if the bootstrap lower bound (over tasks) of that held-out
    gain exceeds MEMORY_COST_J for a new predicate (0 for one already retained). Each successive test uses a smaller
    alpha (alpha * 6 / (pi^2 t^2), summing to alpha), which accounts for repeated split selection.
  - Proposals are one split or a split followed by a second split of one child (two-step lookahead), so interactions
    such as "a fee hits the plan" x "the fee is over the hard limit" are not lost to greedy myopia; a two-step
    proposal is charged for every new predicate and tested as a unit.
  - Leaf actions are chosen among all actions, including retrieve_validate at its measured cost, from retained
    predicates only: information the memory dropped can be recovered only by paying for retrieval, never from the
    unrestricted predicate vector. A leaf whose residual shared-action penalty stays above MEMORY_COST_J is labelled
    "separable_unretained" if an unretained predicate would separate it but did not pass the evidence and memory-cost
    bar (it keeps its lowest-loss action), or "indistinguishable" if
    no observable predicate does; indistinguishable leaves use FALLBACK (the defined retrieval behaviour).
"""
import hashlib
import json
import math
import pickle
import platform
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import sklearn

from recover import config
from recover.learn.models import Ensemble, design
from recover.learn.records import FEATURES, SCHEMA_VERSION, predicate_code_hash
from recover.memory.state import compute_predicates

A = list(config.ACTIONS)
FALLBACK = "retrieve_validate"


def matrix(records, features=FEATURES):
    X = np.array([[float(r["visible"]["predicates"][p]) for p in features] for r in records]).reshape(len(records),
                                                                                                    len(features))
    return X, [r["action"] for r in records], np.array([r["target"]["J"] for r in records])


def contexts(records):
    """Per decision context: group, predicate vector, and observed J per action and replicate."""
    out = {}
    for r in records:
        c = out.setdefault(r["context"], {"context": r["context"], "task": r["group"]["task"],
                                          "x": r["visible"]["predicates"], "J": defaultdict(dict), "U": defaultdict(dict),
                                          "usd": defaultdict(dict)})
        c["J"][r["action"]][r["rep"]] = r["target"]["J"]
        c["U"][r["action"]][r["rep"]] = r["target"]["U"]
        c["usd"][r["action"]][r["rep"]] = r["outcome"]["usd"]
        c["c0"], c["checkpoint"] = r["target"]["c0_usd"], r["checkpoint"]["id"]
        c["encoder_usd"] = (r["checkpoint"].get("encoder_usd") or 0.0)
    per_ckpt = Counter(c["checkpoint"] for c in out.values())
    for c in out.values():   # each history's encoder cost is shared by the decisions made from its memory
        c["memory_usd"] = c["encoder_usd"] / per_ckpt[c["checkpoint"]]
    return list(out.values())


# -- predictor ------------------------------------------------------------------------------------------------------

class LearnedPolicy:
    kind = "predictor"

    def __init__(self, name="flat", features=None, n_trees=config.ENSEMBLE_SIZE, max_depth=None, min_leaf=None,
                 seed=0, min_support=None, min_confidence=None):
        self.name, self.__name__ = name, f"learned_{name}"
        self.features = None if features is None else sorted(FEATURES.index(f) for f in features)
        self.n_trees, self.seed = n_trees, seed
        self.max_depth = max_depth or config.TREE_MAX_DEPTH
        self.min_leaf = min_leaf or config.TREE_MIN_LEAF
        self.min_support = config.POLICY_MIN_SUPPORT if min_support is None else min_support
        self.min_confidence = config.POLICY_MIN_CONFIDENCE if min_confidence is None else min_confidence

    def fit(self, records):
        X, acts, y = matrix(records)
        self.ensemble = Ensemble(self.n_trees, self.seed, self.features, self.max_depth, self.min_leaf).fit(X, acts, y)
        self.used = sorted(p for p, v in self.ensemble.importances().items() if v > 0)
        self.X_train, self.acts_train = X > 0.5, np.array(acts)   # kept to measure support at decision time
        self.n_train = len(y)
        return self

    def support(self, x, action):
        """Training replicates of `action` that agree with x on every predicate the trees test on x's decision path
        (median over trees): how much evidence stands behind this action's prediction for this state."""
        cols = list(range(len(FEATURES))) if self.features is None else self.features
        D = design(self.ensemble._x(x[None]), [action])
        same = self.acts_train == action
        counts = []
        for t in self.ensemble.trees:
            nodes = t.decision_path(D).indices
            tested = {cols[f] for f in t.tree_.feature[nodes] if 0 <= f < len(cols)}
            match = same.copy()
            for p in tested:
                match &= self.X_train[:, p] == (x[p] > 0.5)
            counts.append(int(match.sum()))
        return int(np.median(counts))

    def memory_size(self):
        return len(self.used)

    def reads(self):
        return [FEATURES[p] for p in self.used]

    def decide(self, view):
        ws = (view or {}).get("working_state") or {}
        missing = [FEATURES[p] for p in self.used if not isinstance(ws.get(FEATURES[p]), bool)]
        if missing:
            return FALLBACK, {"reason": "missing", "missing": missing}
        x = np.array([float(ws.get(p) is True) for p in FEATURES])   # unread predicates never reach a split
        pred = self.ensemble.predict_all(x[None])[:, 0, :]
        mean = pred.mean(axis=0)
        best = int(mean.argmin())
        info = {"predicted_J": dict(zip(A, mean.round(4).tolist())), "sd": dict(zip(A, pred.std(axis=0).round(4).tolist())),
                "p_best": float(np.mean(pred.argmin(axis=1) == best)),
                "support": self.support(x, A[best]), "reads": self.reads()}
        if info["support"] < self.min_support:
            return FALLBACK, {**info, "reason": "unseen", "model_choice": A[best]}
        if info["p_best"] < self.min_confidence:
            return FALLBACK, {**info, "reason": "ambiguous", "model_choice": A[best]}
        return A[best], {**info, "reason": "predicted"}

    def __call__(self, view):   # harness coordinator interface: (action, decision USD, rationale)
        action, info = self.decide(view)
        return action, 0.0, json.dumps(info)


# -- compact memory and controller ----------------------------------------------------------------------------------

KIND_NEEDS = {"aff_deadline_mandatory": {"arrival_deadline"}, "delay_after_pref": {"arrival_deadline"},
              "delay_after_limit": {"arrival_deadline"}, "aff_budget_strict": {"budget"}, "fee_over_budget": {"budget"},
              "fee_over_limit": {"budget"}, "memory_gap": {"arrival_deadline", "budget"},
              "aff_must_companion": {"companion_must"}}
_WORDS = {"any_window": ("window", "aisle"), "any_meal": ("vegetarian", "meal"), "any_loyalty": ("frequent", "flyer"),
          "any_carryon": ("carry-on", "carry on")}
FLAGS = {"relayed_statement": lambda r: bool(r["speaker"] and r["subject"] and r["speaker"].lower() != r["subject"].lower()),
         "b_prefers_companion": lambda r: r["kind"] == "companion" and r["strength"] == "prefer",
         **{p: (lambda r, w=w: r["kind"] == "preference" and any(x in (r["value"] or "").lower() for x in w))
            for p, w in _WORDS.items()}}


class CompactMemory:
    """Bounded online memory: keeps only the records the retained predicates read, updated one record at a time in
    chronological order. Predicates over the change, the plan and the pre-change table need no memory slot."""

    def __init__(self, retained):
        self.retained = list(retained)
        self.kinds = set().union(*(KIND_NEEDS.get(p, set()) for p in self.retained))
        self.flags = [p for p in self.retained if p in FLAGS]
        self.latest, self.companions, self.flagged = {}, [], {}

    def observe(self, r):
        if r["kind"] in self.kinds:   # budget / arrival_deadline: the latest record per traveler wins, as in memory
            self.latest[((r["subject"] or "").lower(), r["kind"])] = r
        if "companion_must" in self.kinds and r["kind"] == "companion" and r["strength"] == "must":
            self.companions.append(r)
        for f in self.flags:
            if f not in self.flagged and FLAGS[f](r):
                self.flagged[f] = r

    def records(self):
        unique = {id(r): r for r in [*self.latest.values(), *self.companions, *self.flagged.values()]}
        return list(unique.values())

    def size(self):
        return len(self.records())

    def predicates(self, plan, table0, obs):
        full = compute_predicates(self.records(), plan, table0, obs)
        return {p: full[p] for p in self.retained}


def _boot_lower(task_of, values, alpha, n_boot, seed, denom):
    """alpha-quantile of sum(values)/denom, resampling source tasks with replacement."""
    tasks = sorted(set(task_of))
    by = defaultdict(float)
    for t, v in zip(task_of, values):
        by[t] += v
    n_by = Counter(task_of)
    rng = np.random.RandomState(seed)
    sums, ns = np.array([by[t] for t in tasks]), np.array([n_by[t] for t in tasks])
    draws = rng.randint(0, len(tasks), (n_boot, len(tasks)))
    stats = sums[draws].sum(axis=1) / np.maximum(ns[draws].sum(axis=1), 1) * (sum(ns) / denom)
    return float(np.quantile(stats, alpha))


class CompactController:
    kind = "compact"

    def __init__(self, budget=None, kappa=None, min_support=4, alpha=0.05, n_boot=4000, seed=0):
        self.__name__ = "learned_compact"
        self.budget = config.MEMORY_BUDGET if budget is None else budget
        self.kappa = config.MEMORY_COST_J if kappa is None else kappa
        self.min_support, self.alpha, self.n_boot, self.seed = min_support, alpha, n_boot, seed

    @staticmethod
    def _means(ctxs):
        """(n, actions) mean J over replicates; selection (rep 1) and evaluation (other reps) estimates."""
        mean = np.array([[np.mean(list(c["J"][a].values())) for a in A] for c in ctxs])
        sel = np.array([[c["J"][a][min(c["J"][a])] for a in A] for c in ctxs])
        ev = np.array([[np.mean([v for r, v in c["J"][a].items() if r != min(c["J"][a])] or [c["J"][a][min(c["J"][a])]])
                        for a in A] for c in ctxs])
        return mean, sel, ev

    def fit(self, records):
        ctxs = contexts(records)
        full = [c for c in ctxs if all(c["J"].get(a) for a in A)]
        self.excluded_incomplete = len(ctxs) - len(full)   # an unexecuted action is a missing label, not a failure
        self.n_contexts = len(full)
        X = np.array([[float(c["x"][p]) for p in FEATURES] for c in full]).reshape(len(full), len(FEATURES)) > 0.5
        J, Jsel, Jev = self._means(full)
        task = [c["task"] for c in full]
        half = np.array([int(hashlib.sha256(f"{self.seed}:{t}".encode()).hexdigest(), 16) % 2 for t in task], dtype=bool)
        inA = ~half                                           # structure half (chooses splits and actions) / estimation half
        self.used, self.tests = [], []

        def shared(m):                                        # summed loss of the best single action for mask m
            return J[m].sum(axis=0).min() if m.any() else 0.0

        def act(m):
            return int(J[m].sum(axis=0).argmin()) if m.any() else A.index(FALLBACK)

        def ok(*masks):                                       # every cell has support in both halves
            return all((m & inA).sum() >= self.min_support and (m & ~inA).sum() >= self.min_support for m in masks)

        def proposals(leaf):
            """One split, or a split then a second split of one child (lookahead for interactions such as
            'a fee hits the plan' x 'the fee is over the hard limit'). Gains and actions use the structure half."""
            m = leaf["mask"]
            for p in range(len(FEATURES)):
                on, off = m & X[:, p], m & ~X[:, p]
                if not ok(on, off):
                    continue
                yield [(p, None)], [on, off]
                for child, other in ((on, off), (off, on)):
                    for q in range(len(FEATURES)):
                        if q != p and ok(child & X[:, q], child & ~X[:, q]):
                            yield [(p, None), (q, child is on)], [other, child & X[:, q], child & ~X[:, q]]

        def new_preds(splits):
            return {FEATURES[p] for p, _ in splits} - set(self.used)

        leaves = [{"mask": np.ones(len(full), dtype=bool), "path": [], "open": True}]
        while True:
            best = None
            for leaf in [x for x in leaves if x["open"]]:
                cand = None
                for splits, cells in proposals(leaf):
                    new = new_preds(splits)
                    if len(self.used) + len(new) > self.budget:
                        continue
                    gain = (shared(leaf["mask"] & inA) - sum(shared(c & inA) for c in cells)) / max(inA.sum(), 1)
                    net = gain - self.kappa * len(new)
                    if net > 0 and (cand is None or net > cand[0]):
                        cand = (net, splits, cells, gain, new)
                if cand is None:
                    leaf["open"] = False
                elif best is None or cand[0] > best[0]:
                    best = (*cand, leaf)
            if best is None:
                break
            net, splits, cells, gain, new, leaf = best
            alpha_t = self.alpha * 6 / (math.pi ** 2 * (len(self.tests) + 1) ** 2)   # alpha spending over tests
            a_leaf, a_cells = act(leaf["mask"] & inA), [act(c & inA) for c in cells]
            b = np.where(leaf["mask"] & ~inA)[0]
            g = [J[i, a_leaf] - J[i, next(a for c, a in zip(cells, a_cells) if c[i])] for i in b]
            held_out = float(np.sum(g) / max((~inA).sum(), 1))
            need = self.kappa * len(new)
            lo = _boot_lower([task[i] for i in b], g, alpha_t, self.n_boot, self.seed + len(self.tests),
                             max((~inA).sum(), 1))
            accepted = lo > need
            self.tests.append({"leaf": leaf["path"], "splits": [FEATURES[p] for p, _ in splits],
                               "new_predicates": sorted(new), "gain_structure_half": round(float(gain), 5),
                               "gain_estimation_half": round(held_out, 5), "lower_bound": round(lo, 5),
                               "alpha": round(alpha_t, 5), "memory_charge": round(need, 5), "accepted": bool(accepted)})
            if not accepted:
                leaf["open"] = False
                continue
            leaves = [x for x in leaves if x is not leaf]       # identity: leaves hold numpy arrays
            self.used += sorted(new)
            p0 = FEATURES[splits[0][0]]
            if len(splits) == 1:
                kids = [(cells[0], [(p0, True)]), (cells[1], [(p0, False)])]
            else:
                q, side = FEATURES[splits[1][0]], splits[1][1]
                kids = [(cells[0], [(p0, not side)]), (cells[1], [(p0, side), (q, True)]),
                        (cells[2], [(p0, side), (q, False)])]
            leaves += [{"mask": m, "path": leaf["path"] + path, "open": True} for m, path in kids]
        self.leaves = []
        for leaf in leaves:
            m = leaf["mask"]
            idx = np.where(m)[0]
            a = act(m)
            own = Jsel[idx].argmin(axis=1)                    # each history's best action chosen on rep 1, scored on others
            pen = [Jev[i, a] - Jev[i, j] for i, j in zip(idx, own)]
            lo = _boot_lower([task[i] for i in idx], pen, self.alpha, self.n_boot, self.seed, max(len(idx), 1)) \
                if len(idx) else 0.0
            entry = {"path": leaf["path"], "contexts": int(len(idx)), "action": A[a], "shared_best": A[a],
                     "residual_penalty": round(float(np.mean(pen)) if pen else 0.0, 5),
                     "penalty_lower": round(lo, 5), "status": "resolved"}
            if lo > self.kappa:   # histories here need different actions and no accepted split separates them
                helps = [FEATURES[p] for p in range(len(FEATURES)) if FEATURES[p] not in self.used
                         and (shared(m) - shared(m & X[:, p]) - shared(m & ~X[:, p])) / max(len(full), 1) > self.kappa]
                if helps:     # separable, but not within the memory budget / evidence bar: keep the lowest-loss action
                    entry.update(status="separable_unretained", would_separate=helps)
                else:         # no observable predicate separates them: the defined retrieval behaviour, cost charged
                    entry.update(status="indistinguishable", action=FALLBACK)
            self.leaves.append(entry)
        return self

    def output(self, state):
        """state: values of the retained predicates only."""
        for leaf in self.leaves:
            if all(state[p] == v for p, v in leaf["path"]):
                return leaf["action"], leaf
        return FALLBACK, None

    def decide(self, view):
        ws = (view or {}).get("working_state") or {}
        missing = [p for p in self.used if not isinstance(ws.get(p), bool)]
        if missing:
            return FALLBACK, {"reason": "missing", "missing": missing}
        action, leaf = self.output({p: ws[p] for p in self.used})   # projection: unretained predicates are never read
        return action, {"reason": leaf["status"] if leaf else "no_leaf", "leaf": leaf, "reads": list(self.used)}

    def online(self, memory_records, plan, table0, obs):
        """Run from chronological memory with bounded state; returns (action, compact state, memory slots used)."""
        mem = CompactMemory(self.used)
        for r in sorted(memory_records, key=lambda r: r["session"]):
            mem.observe(r)
        state = mem.predicates(plan, table0, obs)
        return self.output(state)[0], state, mem.size()

    def memory_size(self):
        return len(self.used)

    def reads(self):
        return list(self.used)

    def __call__(self, view):
        action, info = self.decide(view)
        return action, 0.0, json.dumps(info, default=str)

    def describe(self):
        return "\n".join(" & ".join(f"{p}={v}" for p, v in leaf["path"]) + f" -> {leaf['action']} "
                         f"({leaf['status']}, n={leaf['contexts']}, residual {leaf['residual_penalty']})"
                         for leaf in self.leaves) or "(no leaves)"


# -- versioned save / load -------------------------------------------------------------------------------------------

def _code_hashes():
    root = Path(__file__).resolve().parent.parent
    return {f: hashlib.sha256((root / f).read_bytes()).hexdigest()[:12]
            for f in ("learn/policy.py", "learn/models.py", "learn/records.py", "memory/state.py")}


def save_bundle(policies, out_dir, extra):
    """Write model.pkl (the fitted policies) and manifest.json. The model id is the hash of the pickle bytes."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    payload = pickle.dumps(policies)
    model_id = hashlib.sha256(payload).hexdigest()[:16]
    manifest = {"model_id": model_id, "record_schema": SCHEMA_VERSION, "features": FEATURES, "actions": A,
                "fallback": FALLBACK, "predicate_code": predicate_code_hash(), "lambda": config.LAMBDA,
                "memory_budget": config.MEMORY_BUDGET, "memory_cost_J": config.MEMORY_COST_J,
                "policies": {k: {"kind": v.kind, "reads": v.reads(), "memory_size": v.memory_size()}
                             for k, v in policies.items()},
                "versions": {"python": platform.python_version(), "numpy": np.__version__, "sklearn": sklearn.__version__},
                "code": _code_hashes(), "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), **extra}
    (out / "model.pkl").write_bytes(payload)
    (out / "manifest.json").write_text(json.dumps(manifest, indent=1, default=str))
    return manifest


def load_bundle(model_dir, strict=True):
    """Load a saved bundle after checking integrity and that today's features mean what they meant at training.
    Only load bundles you wrote: pickle runs code, and the hash check proves integrity, not authorship."""
    d = Path(model_dir)
    manifest = json.loads((d / "manifest.json").read_text())
    payload = (d / "model.pkl").read_bytes()
    if hashlib.sha256(payload).hexdigest()[:16] != manifest["model_id"]:
        raise ValueError("model.pkl does not match the manifest's model id")
    problems = [k for k, now in (("features", FEATURES), ("actions", A), ("predicate_code", predicate_code_hash()),
                                 ("record_schema", SCHEMA_VERSION)) if manifest[k] != now]
    if manifest["versions"]["sklearn"] != sklearn.__version__:
        problems.append("sklearn")
    if problems and strict:
        raise ValueError(f"model {manifest['model_id']} is incompatible with this code: {problems}")
    return pickle.loads(payload), manifest
