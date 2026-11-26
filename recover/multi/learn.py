"""Learning and evaluation for pass 4 (dinner, trip).

Decision contexts: one per change point whose branches were banked for every first action. Target J = 1 - success +
lambda * USD / c0 (c0 = median initial-run USD of valid train histories), as in passes 2-3.

Learner (fixed before any final outcome): the pass-3 flat controller's design, a bootstrap ensemble of 10 regression
trees (depth 4, leaf 3) predicting J from (yes/no facts, action); the policy takes the argmin; 5 training seeds.

Systems on the final split: always continue / retrieve / revise, the existing team (unmodified MetaAgent, no memory),
the pre-declared dependency rule, the learned controller, the full-history LLM coordinator, and the cross-fit oracle
(choose on replicate 1, score on replicate 2: a reference, not deployable).

Accuracy measures:
  decision accuracy      the chosen action is a best action for that change (lowest mean J over replicates)
  intervention accuracy  the system acts (retrieve or revise) exactly when the change broke the plan
  task success           the final plan satisfies every hidden hard requirement
"""
import json
import statistics
from collections import Counter, defaultdict

import numpy as np
from sklearn.tree import DecisionTreeRegressor

from recover import config
from recover.multi import runtime

A = list(runtime.ACTIONS)
LAM = config.LAMBDA
LEARNER = {"trees": 10, "max_depth": 4, "min_leaf": 3, "seeds": [0, 1, 2, 3, 4], "policy": "argmin"}
BOOT = 2000


# -- contexts -------------------------------------------------------------------------------------------------------

def _branches(store):
    cells, errors = defaultdict(lambda: defaultdict(dict)), Counter()
    for o in store.get_outcomes():
        d = o["data"]
        if d.get("kind") != "branch":
            continue
        if o["status"] != "ok":
            errors[f"{d['action']}:{o['status']}"] += 1
            continue
        cells[d["change_id"]][d["action"]][d["rep"]] = d
    return cells, errors


def contexts(store, dom, split):
    scen = {s.scenario_id: s for s in store.get_scenarios(split)}
    ckpts = {c["scenario_id"]: c for c in store.get_checkpoints() if c["scenario_id"] in scen}
    cells, errors = _branches(store)
    llm = {d["change_id"]: d for d in store.get_decisions("full_history")}
    out = []
    for sid, ck in sorted(ckpts.items()):
        if not ck["initial"]["valid"]:
            continue
        for ch in store.get_changes(sid):
            c = cells.get(ch.change_id, {})
            if not all(1 in c.get(a, {}) for a in A):
                continue
            out.append({"change": ch, "scenario": scen[sid], "task": scen[sid].task_id, "ckpt": ck, "cells": c,
                        "x": dom.predicates(ck["memory"], ck["plan"], ck["tables"], ch), "broken": not ch.plan_valid_after,
                        "llm": llm.get(ch.change_id)})
    return out, errors, ckpts


def c0_of(store, dom):
    _, _, ckpts = contexts(store, dom, "train")
    usd = [c["initial"]["usd"] for c in ckpts.values() if c["initial"]["valid"] and c["initial"]["usd"]]
    return statistics.median(usd) if usd else 1.0


def J(cell, c0):
    return 1.0 - float(cell["success"]) + LAM * cell["usd"] / c0


def value(ctx, action, c0, extra_usd=0.0, rep=None):
    """Mean J / success / USD of an action's banked replicates (or one replicate) at a context."""
    reps = ctx["cells"][action]
    rows = [reps[rep]] if rep is not None and rep in reps else list(reps.values())
    return {"J": float(np.mean([J(r, c0) for r in rows])) + LAM * extra_usd / c0,
            "success": float(np.mean([r["success"] for r in rows])),
            "usd": float(np.mean([r["usd"] for r in rows])) + extra_usd}


def best_actions(ctx, c0):
    js = {a: value(ctx, a, c0)["J"] for a in A}
    m = min(js.values())
    return {a for a, j in js.items() if j <= m + 1e-9}


# -- learner --------------------------------------------------------------------------------------------------------

class FlatController:
    def __init__(self, features, seed=0, trees=LEARNER["trees"], depth=LEARNER["max_depth"], leaf=LEARNER["min_leaf"]):
        self.features, self.seed, self.n, self.depth, self.leaf = list(features), seed, trees, depth, leaf

    def _row(self, x, action):
        return [float(x[f]) for f in self.features] + [float(action == a) for a in A]

    def fit(self, ctxs, c0, pairs=None):
        """Fit on every banked (context, action) cell, or only on `pairs` = [(context, action), ...]."""
        pairs = pairs if pairs is not None else [(ctx, a) for ctx in ctxs for a in A]
        X, y = [], []
        for ctx, a in pairs:
            for cell in ctx["cells"][a].values():
                X.append(self._row(ctx["x"], a))
                y.append(J(cell, c0))
        X, y = np.array(X), np.array(y)
        rng = np.random.RandomState(self.seed)
        self.trees = []
        for b in range(self.n):
            idx = rng.randint(0, len(y), len(y))
            self.trees.append(DecisionTreeRegressor(max_depth=self.depth, min_samples_leaf=self.leaf,
                                                    random_state=self.seed * 1000 + b).fit(X[idx], y[idx]))
        imp = np.mean([t.feature_importances_[:len(self.features)] for t in self.trees], axis=0)
        self.used = [f for f, v in zip(self.features, imp) if v > 0]
        self.n_rows = len(y)
        return self

    def predict_all(self, x):
        D = np.array([self._row(x, a) for a in A])
        return np.array([t.predict(D) for t in self.trees])        # (trees, actions)

    def predict(self, x):
        return self.predict_all(x).mean(axis=0)

    def decide(self, x):
        return A[int(np.argmin(self.predict(x)))]


# -- evaluation -----------------------------------------------------------------------------------------------------

def _cluster_ci(per_task_diff, seed=0):
    tasks = sorted(per_task_diff)
    vals = np.array([np.mean(per_task_diff[t]) for t in tasks])
    rng = np.random.RandomState(seed)
    boots = [vals[rng.randint(0, len(vals), len(vals))].mean() for _ in range(BOOT)]
    return {"mean": round(float(vals.mean()), 4), "lo": round(float(np.percentile(boots, 2.5)), 4),
            "hi": round(float(np.percentile(boots, 97.5)), 4), "tasks": len(tasks)}


def evaluate(final, c0, deciders):
    """deciders: name -> fn(ctx) -> (action or 'existing_team', extra_usd) or list of those (one per seed)."""
    rows = {}
    for name, fn in deciders.items():
        per = []
        for ctx in final:
            outs = fn(ctx)
            outs = outs if isinstance(outs, list) else [outs]
            vals = []
            for action, extra, rep in outs:
                v = value(ctx, action, c0, extra, rep)
                best = best_actions(ctx, c0)
                acts = action != "continue"
                vals.append({**v, "decision_correct": float(action in best) if action in A else float("nan"),
                             "intervention_correct": float(acts == ctx["broken"]),
                             "unnecessary": float(acts and not ctx["broken"]), "missed": float(not acts and ctx["broken"]),
                             "action": action})
            per.append({k: (float(np.nanmean([v[k] for v in vals])) if k != "action" else Counter(v["action"] for v in vals))
                        for k in vals[0]})
        rows[name] = per
    return rows


def _summary(per):
    keys = ["J", "success", "usd", "decision_correct", "intervention_correct", "unnecessary", "missed"]
    out = {k: round(float(np.nanmean([p[k] for p in per])), 4) for k in keys}
    acts = Counter()
    for p in per:
        acts.update(p["action"])
    total = sum(acts.values())
    out["actions"] = {a: round(n / total, 3) for a, n in sorted(acts.items())}
    return out


def encoder_accuracy(store, dom, split="final"):
    """Field accuracy of the stored memory against records written from the hidden spec (diagnostic only)."""
    scen = {s.scenario_id: s for s in store.get_scenarios(split)}
    ckpts = {c["scenario_id"]: c for c in store.get_checkpoints() if c["scenario_id"] in scen}
    stats = Counter()

    def same(a, b):
        if a is None or b is None:
            return a == b
        try:
            return abs(float(str(a).replace("$", "").replace(",", "")) - float(str(b).replace("$", "").replace(",", ""))) < 1e-6
        except ValueError:
            return str(a).strip().lower().lstrip("0") == str(b).strip().lower().lstrip("0")
    for sid, ck in ckpts.items():
        mem = {}
        for r in ck["memory"]:
            mem[((r["subject"] or "").lower(), r["kind"])] = r
        for g in dom.gold_records(scen[sid]):
            r = mem.get((g["subject"].lower(), g["kind"]))
            stats["records"] += 1
            stats["present"] += r is not None
            if r is not None:
                stats["strength"] += r["strength"] == g["strength"]
                stats["value"] += same(r["value"], g["value"])
                if g["limit_value"] is not None:
                    stats["limit_n"] += 1
                    stats["limit"] += same(r["limit_value"], g["limit_value"])
    n = max(stats["records"], 1)
    return {"records": stats["records"], "present": round(stats["present"] / n, 3), "strength": round(stats["strength"] / n, 3),
            "value": round(stats["value"] / n, 3), "limit": round(stats["limit"] / max(stats["limit_n"], 1), 3)}


def analyze(store, dom, out_dir):
    c0 = c0_of(store, dom)
    train, train_err, train_ck = contexts(store, dom, "train")
    final, final_err, final_ck = contexts(store, dom, "final")
    if not train or not final:
        raise SystemExit(f"need banked train and final contexts (train {len(train)}, final {len(final)})")
    feats = list(dom.PREDICATES)
    models = [FlatController(feats, seed).fit(train, c0) for seed in LEARNER["seeds"]]
    have_team = all("existing_team" in c["cells"] for c in final)
    have_llm = all(c["llm"] for c in final)

    def oracle(ctx):
        a = min(A, key=lambda a: value(ctx, a, c0, rep=1)["J"])
        return (a, 0.0, 2 if 2 in ctx["cells"][a] else 1)
    deciders = {f"always_{a}": (lambda a: lambda ctx: (a, 0.0, None))(a) for a in A}
    if have_team:
        deciders["existing_team"] = lambda ctx: ("existing_team", 0.0, None)
    deciders["dependency_rule"] = lambda ctx: (dom.dependency_rule(ctx["x"]), 0.0, None)
    deciders["learned_flat"] = lambda ctx: [(m.decide(ctx["x"]), 0.0, None) for m in models]
    if have_llm:
        deciders["full_history_llm"] = lambda ctx: (ctx["llm"]["action"], ctx["llm"]["usd"], None)
    deciders["oracle_cross_fit"] = oracle
    per = evaluate(final, c0, deciders)
    systems = {k: _summary(v) for k, v in per.items()}

    def diff(a, b, metric="J"):
        by_task = defaultdict(list)
        for ctx, pa, pb in zip(final, per[a], per[b]):
            by_task[ctx["task"]].append(pa[metric] - pb[metric])
        return _cluster_ci(by_task)
    comparisons = {}
    base = "existing_team" if have_team else "always_revise_validate"
    for a, b in [("dependency_rule", base), ("learned_flat", base), ("learned_flat", "dependency_rule"),
                 ("dependency_rule", "always_retrieve_validate"), ("learned_flat", "oracle_cross_fit"),
                 ("dependency_rule", "oracle_cross_fit")] + ([("dependency_rule", "full_history_llm"),
                                                             ("learned_flat", "full_history_llm")] if have_llm else []):
        comparisons[f"{a} - {b}"] = {"J": diff(a, b), "success": diff(a, b, "success"),
                                     "decision_correct": diff(a, b, "decision_correct")}
    kinds = defaultdict(lambda: defaultdict(list))
    for i, ctx in enumerate(final):
        for name in ("dependency_rule", "learned_flat", "oracle_cross_fit"):
            kinds[ctx["change"].kind][name].append(per[name][i]["decision_correct"])
    by_kind = {k: {"n": len(v["dependency_rule"]), **{n: round(float(np.mean(x)), 3) for n, x in v.items()}}
               for k, v in sorted(kinds.items())}
    best_counts = Counter()
    for ctx in final:
        for a in best_actions(ctx, c0):
            best_counts[a] += 1
    flagged = sum((o["data"].get("flagged") or 0) for o in store.get_outcomes())
    tool_calls = sum((o["data"].get("tool_calls") or 0) for o in store.get_outcomes())
    res = {
        "domain": dom.DOMAIN, "c0_usd": round(c0, 6), "lambda": LAM,
        "data": {"train_histories": len(train_ck), "train_valid": sum(c["initial"]["valid"] for c in train_ck.values()),
                 "final_histories": len(final_ck), "final_valid": sum(c["initial"]["valid"] for c in final_ck.values()),
                 "train_contexts": len(train), "final_contexts": len(final),
                 "train_tasks": len({c["task"] for c in train}), "final_tasks": len({c["task"] for c in final}),
                 "training_rows": models[0].n_rows, "broken_share_final": round(float(np.mean([c["broken"] for c in final])), 3),
                 "best_action_counts_final": dict(best_counts)},
        "systems": systems, "comparisons": comparisons, "decision_accuracy_by_change_kind": by_kind,
        "learned": {"facts_used": sorted({f for m in models for f in m.used}), "per_seed_facts": [m.used for m in models]},
        "encoder_accuracy": {"train": encoder_accuracy(store, dom, "train"), "final": encoder_accuracy(store, dom, "final")},
        "integrity": {"agent_tool_calls": tool_calls, "flagged": flagged},
        "branch_errors": {"train": dict(train_err), "final": dict(final_err)},
        "ledger": runtime.get_ledger().summary(),
    }
    res["acquisition"] = acquisition(train, final, c0, dom, feats)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "results.json").write_text(json.dumps(res, indent=1, default=str))
    return res


# -- acquisition: which replays to buy (the research question) ------------------------------------------------------

ACQ = {"seeds": 10, "fractions": [0.05, 0.1, 0.2, 0.35, 0.5, 0.75], "seed_contexts": 6, "batch": 8, "explore": 0.1,
       "strategies": ["passive", "random", "cost_random", "uncertainty", "decision_aware"]}


def acquisition(train, final, c0, dom, features):
    """Pool-based simulation over the paid train bank. A label is one (context, action) cell with all its replicates;
    buying it costs its realized USD. Every strategy starts from the same seed contexts and spends the same dollars at
    each budget fraction; cost-aware scoring uses a predicted cost (mean USD of that action among labels bought so
    far), never the realized one. Strategies:
      passive         the cells the deployed dependency rule would have produced (one action per context)
      random          uniform over unbought cells
      cost_random     random, weighted by 1 / predicted cost (added after first results: the fair control for label count)
      uncertainty     largest ensemble spread of predicted J (cost-blind)
      decision_aware  expected loss reduction of the decision at that context per predicted dollar, 10% exploration
    Scored by held-out J of the learned argmin policy on the final contexts."""
    cells = [(i, a) for i in range(len(train)) for a in A]
    cost = {(i, a): sum(c["usd"] for c in train[i]["cells"][a].values()) for i, a in cells}
    total = sum(cost.values())
    finals_J = {a: np.array([value(ctx, a, c0)["J"] for ctx in final]) for a in A}

    def held_out(model):
        choice = [model.decide(ctx["x"]) for ctx in final]
        return float(np.mean([finals_J[a][k] for k, a in enumerate(choice)]))

    def fit(bought, seed):
        return FlatController(features, seed).fit(train, c0, [(train[i], a) for i, a in bought])

    out = {s: [] for s in ACQ["strategies"]}
    for seed in range(ACQ["seeds"]):
        rng = np.random.RandomState(1000 + seed)
        seed_ctx = rng.choice(len(train), ACQ["seed_contexts"], replace=False)
        start = [(int(i), a) for i in seed_ctx for a in A]
        for strat in ACQ["strategies"]:
            bought, spent, curve = list(start), sum(cost[c] for c in start), []
            pool = [c for c in cells if c not in set(start)]
            srng = np.random.RandomState(2000 + seed)
            if strat == "passive":
                order = [(i, dom.dependency_rule(train[i]["x"])) for i in srng.permutation(len(train))]
                pool = [c for c in order if c not in set(start)]
            elif strat == "random":
                pool = [pool[k] for k in srng.permutation(len(pool))]
            elif strat == "cost_random":   # added after the first results: buys cheap labels as often as cost-aware
                seed_avg = {a: np.mean([cost[c] for c in start if c[1] == a]) for a in A}   # predicted, not realized
                w = np.array([1.0 / (seed_avg[a] + 1e-4) for _, a in pool])
                pool = [pool[k] for k in srng.choice(len(pool), len(pool), replace=False, p=w / w.sum())]
            for frac in ACQ["fractions"]:
                budget = frac * total
                while pool and spent < budget:
                    if strat in ("passive", "random", "cost_random"):
                        pick = [pool.pop(0)]
                    else:
                        model = fit(bought, seed)
                        avg = {a: np.mean([cost[c] for c in bought if c[1] == a] or [1e-6]) for a in A}
                        ctx_ids = sorted({i for i, _ in pool})
                        pos = {i: k for k, i in enumerate(ctx_ids)}
                        # all (context, action) predictions at once: (trees, contexts, actions); same models and
                        # formulas as scoring one cell at a time (performance change only, checked identical on dinner)
                        D = np.array([model._row(train[i]["x"], a) for i in ctx_ids for a in A])
                        preds = np.array([t.predict(D) for t in model.trees]).reshape(len(model.trees), len(ctx_ids), len(A))
                        scores = []
                        for i, a in pool:
                            P = preds[:, pos[i], :]
                            if strat == "uncertainty":
                                scores.append(P[:, A.index(a)].std())
                                continue
                            mean = P.mean(axis=0)
                            best = int(mean.argmin())
                            j = A.index(a)
                            if j == best:
                                others = np.delete(mean, best)
                                gain = np.mean(np.maximum(0, P[:, best] - others.min()))
                            else:
                                gain = np.mean(np.maximum(0, mean[best] - P[:, j]))
                            scores.append(gain / (avg[a] + 1e-4))
                        order = list(np.argsort(scores)[::-1])
                        k = ACQ["batch"]
                        if strat == "decision_aware" and srng.rand() < ACQ["explore"]:
                            order = list(srng.permutation(len(pool)))
                        pick = [pool[q] for q in order[:k]]
                        pool = [c for c in pool if c not in set(pick)]
                    for c in pick:
                        bought.append(c)
                        spent += cost[c]
                curve.append({"fraction": frac, "spent_usd": round(spent, 4), "labels": len(bought),
                              "held_out_J": round(held_out(fit(bought, seed)), 4)})
            out[strat].append(curve)
    auc = {s: [float(np.mean([p["held_out_J"] for p in curve])) for curve in curves] for s, curves in out.items()}
    rng = np.random.RandomState(7)
    diffs = {}
    for other in ("random", "cost_random", "uncertainty", "passive"):
        d = np.array(auc["decision_aware"]) - np.array(auc[other])
        boots = [d[rng.randint(0, len(d), len(d))].mean() for _ in range(BOOT)]
        diffs[f"decision_aware - {other}"] = {"mean": round(float(d.mean()), 4), "lo": round(float(np.percentile(boots, 2.5)), 4),
                                              "hi": round(float(np.percentile(boots, 97.5)), 4)}
    mean_curves = {s: [{"fraction": f, "held_out_J": round(float(np.mean([c[k]["held_out_J"] for c in curves])), 4),
                        "labels": round(float(np.mean([c[k]["labels"] for c in curves])), 1)}
                       for k, f in enumerate(ACQ["fractions"])] for s, curves in out.items()}
    return {"design": ACQ, "total_bank_usd": round(total, 4), "auc_mean": {s: round(float(np.mean(v)), 4) for s, v in auc.items()},
            "differences_auc": diffs, "curves": mean_curves}


# -- pilot gates ----------------------------------------------------------------------------------------------------

def pilot_report(store, dom):
    ckpts = store.get_checkpoints()
    outs = [o for o in store.get_outcomes() if o["data"].get("kind") == "branch"]
    by_action = defaultdict(list)
    for o in outs:
        by_action[o["data"]["action"]].append(o)
    rep = {"histories": len(ckpts), "initial_valid": round(np.mean([c["initial"]["valid"] for c in ckpts]), 3) if ckpts else None,
           "initial_usd_mean": round(np.mean([c["initial"]["usd"] for c in ckpts]), 5) if ckpts else None,
           "encoder_usd_mean": round(np.mean([c["encoder_usd"] for c in ckpts]), 5) if ckpts else None,
           "initial_seconds_mean": round(np.mean([c["initial"]["seconds"] for c in ckpts]), 1) if ckpts else None,
           "changes": len(store.get_changes()), "branches": len(outs)}
    for a, os_ in sorted(by_action.items()):
        ok = [o["data"] for o in os_ if o["status"] == "ok"]
        rep[a] = {"n": len(os_), "ok": len(ok), "completed": round(np.mean([d["completed"] for d in ok]), 3) if ok else None,
                  "success": round(np.mean([d["success"] for d in ok]), 3) if ok else None,
                  "usd_mean": round(np.mean([d["usd"] for d in ok]), 5) if ok else None,
                  "seconds_mean": round(np.mean([d["seconds"] for d in ok]), 1) if ok else None}
    rep["encoder_accuracy"] = encoder_accuracy(store, dom, "train")
    rep["ledger"] = runtime.get_ledger().summary()
    return rep
