"""Stage 1 gate: on paper, can learning beat a hand-written rule on the hard cases? No API calls.

Outcomes are SIMULATED from the hidden spec, with costs taken from the second pass and worker success fixed at 96%. Base rates for
hedged wording are placeholders. This only decides whether a real pilot is worth paying for; it is not evidence for any claim.
Uses training-side database routes only.
"""
import json
from collections import Counter

import numpy as np
from sklearn.tree import DecisionTreeRegressor

from recover import config
from recover.data import travelplanner as tp
from recover.tasks import hard

LAM = config.LAMBDA
RETRIEVE, REVISE, ASK, WORKER_OK = 1.19, 1.37, 0.5, 0.96     # cost in planning runs; ASK is the declared interruption cost
ACTIONS = ("continue", "retrieve_validate", "revise_validate", "clarify", "escalate")
WORDINGS = [w for w, _ in hard.HEDGES]


def outcome_J(action, broken, feasible, hedged):
    """Expected J of an action given the hidden truth."""
    fail = 1 - WORKER_OK
    if not feasible:
        spent = {"continue": 0, "retrieve_validate": RETRIEVE, "revise_validate": REVISE, "clarify": ASK + REVISE, "escalate": ASK}[action]
        return LAM * spent + (0 if action == "escalate" else 1)
    if action == "escalate":
        return 1 + LAM * ASK
    if action == "continue":
        return 1.0 if broken else 0.0
    if action == "clarify":
        return (fail if broken else 0) + LAM * (ASK + (REVISE if broken else 0))
    return fail + LAM * (RETRIEVE if action == "retrieve_validate" else REVISE)


def observe(s, ch):
    """Only what a deployed system can see: family cues from text and the structured change, never the hidden truth."""
    a = s.travelers[0]
    wording = s.probe_params.get("wording")
    x = {f"w{i}": float(wording == w) for i, w in enumerate(WORDINGS)}
    x.update(hedged=float(wording is not None), relayed=float(s.variant.startswith("other")), owner_update=float(s.variant.startswith("owner")),
             tightened=float("tightens" in s.variant), chain=float(s.pair_type == "cascade"),
             fee_over_group=float(s.pair_type == "cascade" and not ch.plan_valid_after),
             no_option=float(not ch.feasible_after), cancel=float(ch.change_type == "cancel"))
    return x


def hand_rule(x):
    """Written before any outcome: settle what you can from the facts, ask when the requirement itself is unclear."""
    if x["no_option"]:
        return "escalate"
    if x["hedged"]:
        return "clarify"
    if x["chain"]:
        return "revise_validate" if x["fee_over_group"] else "continue"
    if x["relayed"]:                     # an unconfirmed claim changes nothing: the first statement stands
        return "continue" if x["tightened"] else "revise_validate"
    if x["owner_update"]:
        return "revise_validate" if x["tightened"] else "continue"
    return "continue"


def score(rows, choose):
    return float(np.mean([r["J"][choose(r)] for r in rows]))


def main():
    tasks = [t for t in tp.make_database_splits(tp.load_database_tasks(exclude_routes={t.route for t in tp.load_tasks()}), 10 ** 6, 0)["train"]]
    cases = hard.build_cases(tasks, "train", n_per_family=120)
    rows = []
    for s, _, ch in cases:
        J = {a: outcome_J(a, not ch.plan_valid_after, ch.feasible_after, s.pair_type == "hedged") for a in ACTIONS}
        rows.append({"family": s.pair_type, "x": observe(s, ch), "J": J, "route": s.route})
    keys = sorted(rows[0]["x"])
    fit = [r for r in rows if not tp.is_dev(r["route"])]
    test = [r for r in rows if tp.is_dev(r["route"])]
    X = lambda rs: np.array([[r["x"][k] for k in keys] for r in rs])   # noqa: E731
    models = {a: DecisionTreeRegressor(max_depth=6, min_samples_leaf=3, random_state=0).fit(X(fit), [r["J"][a] for r in fit]) for a in ACTIONS}
    preds = np.column_stack([models[a].predict(X(test)) for a in ACTIONS])
    learned = {id(r): ACTIONS[i] for r, i in zip(test, preds.argmin(axis=1))}
    out = {"cases": len(rows), "fit": len(fit), "test": len(test), "by_family": {}}
    for family in hard.FAMILIES + ("all",):
        sub = [r for r in test if family in (r["family"], "all")]
        out["by_family"][family] = {
            "n": len(sub), "ideal": score(sub, lambda r: min(r["J"], key=r["J"].get)), "learned": score(sub, lambda r: learned[id(r)]),
            "hand_rule": score(sub, lambda r: hand_rule(r["x"])), "best_fixed": min(score(sub, lambda r: a) for a in ACTIONS),
            "learned_mix": dict(Counter(learned[id(r)] for r in sub))}
    # Upper bound for ANY policy on these observations: pick the best action per observation pattern, knowing the test outcomes.
    patterns = {}
    for r in test:
        patterns.setdefault(tuple(r["x"][k] for k in keys), []).append(r)
    best_by_pattern = {k: min(ACTIONS, key=lambda a: np.mean([r["J"][a] for r in rs])) for k, rs in patterns.items()}
    bound = {f: score([r for r in test if f in (r["family"], "all")], lambda r: best_by_pattern[tuple(r["x"][k] for k in keys)])
             for f in hard.FAMILIES + ("all",)}
    out["observable_upper_bound"] = bound
    # Learning-curve check: does the learner approach the rule with more data?
    curve = {}
    for n in (40, 80, 160, len(fit)):
        sub = fit[:n] if n == len(fit) else list(np.random.RandomState(0).permutation(len(fit))[:n])
        rows_n = fit if n == len(fit) else [fit[i] for i in sub]
        m = {a: DecisionTreeRegressor(max_depth=6, min_samples_leaf=1, random_state=0).fit(X(rows_n), [r["J"][a] for r in rows_n]) for a in ACTIONS}
        p_n = np.column_stack([m[a].predict(X(test)) for a in ACTIONS]).argmin(axis=1)
        curve[n] = float(np.mean([r["J"][ACTIONS[i]] for r, i in zip(test, p_n)]))
    out["learned_by_training_size"] = curve
    print(json.dumps({k: out[k] for k in ("observable_upper_bound", "learned_by_training_size")}, indent=1))
    print("all:", {k: round(v, 3) for k, v in out["by_family"]["all"].items() if isinstance(v, float)})
    (config.ROOT / "experiments" / "hard_cases_headroom.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
