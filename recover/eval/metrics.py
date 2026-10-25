"""Held-out evaluation by lookup in the held-out bank, and clustered bootstrap statistics.

A policy only chooses the first action; the continuation is the fixed team, so its held-out outcome is the
recorded outcome of that action. Replicate 1 is used wherever a choice is made from outcomes (the empirical
oracle); replicate 2 is used for every reported number, so the oracle is not scored on the draws it was
selected with.
"""
import numpy as np

from recover import config

REPORT_REP = 2
SELECT_REP = 1


def evaluate(bank, actions, extra_usd=None):
    """actions: list of chosen actions per held-out context. extra_usd: per-context decision cost (e.g. LLM
    coordinator calls). Returns per-context arrays and summary metrics."""
    n = len(actions)
    extra = np.zeros(n) if extra_usd is None else np.asarray(extra_usd)
    J, U, S, C, unnecessary, revise_on_valid = (np.zeros(n) for _ in range(6))
    for c, a in enumerate(actions):
        o = bank.outcome(c, a, REPORT_REP)
        U[c] = bank.U(c, a, REPORT_REP)
        S[c] = float(o["success"])
        C[c] = (o["usd"] + extra[c]) / bank.norm_usd
        J[c] = 1.0 - U[c] + config.LAMBDA * C[c]
        unnecessary[c] = bank.valid_after[c] and a != "continue"
        revise_on_valid[c] = bank.valid_after[c] and a == "revise_validate"
    valid = np.array(bank.valid_after, dtype=bool)
    summary = {"J": J.mean(), "success": S.mean(), "U": U.mean(), "cost": C.mean(),
               "unnecessary_intervention": unnecessary[valid].mean() if valid.any() else float("nan"),
               "revise_on_valid": revise_on_valid[valid].mean() if valid.any() else float("nan"),
               "action_mix": {a: actions.count(a) / n for a in set(actions)}}
    return {"per_context": {"J": J, "success": S, "cost": C}, "summary": summary}


def oracle_actions(bank):
    return [min(config.ACTIONS, key=lambda a: bank.J(c, a, SELECT_REP)) for c in range(len(bank.change_ids))]


def cluster_bootstrap_diff(task_ids, a, b, n_boot=2000, seed=0):
    """Mean of (a - b) with a 95% interval, resampling source tasks (clusters) with replacement."""
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    tasks = sorted(set(task_ids))
    idx = {t: [i for i, x in enumerate(task_ids) if x == t] for t in tasks}
    rng = np.random.RandomState(seed)
    diffs = []
    for _ in range(n_boot):
        pick = rng.choice(len(tasks), len(tasks), replace=True)
        rows = [i for k in pick for i in idx[tasks[k]]]
        diffs.append((a[rows] - b[rows]).mean())
    return {"mean": float((a - b).mean()), "lo": float(np.percentile(diffs, 2.5)),
            "hi": float(np.percentile(diffs, 97.5))}
