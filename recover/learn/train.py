"""Training, evaluation and inference for the learned first-action policies (train split only).

  python -m recover.learn.train records  --source harness --out experiments/models/records.jsonl
  python -m recover.learn.train evaluate --records experiments/models/records.jsonl
  python -m recover.learn.train fit      --records experiments/models/records.jsonl --out experiments/models/NAME --note "..."
  python -m recover.learn.train decide   --model experiments/models/NAME --change-id ID [--records PATH]

`fit` uses the non-dev train pool by default, so dev histories stay a development check of the saved model;
`--include-dev` refits on all train histories for deployment. Final-side and held-out records are refused everywhere.
Scores computed here are development estimates on the train split, never held-out evidence.
"""
import argparse
import json
from collections import Counter

import numpy as np
from sklearn.model_selection import GroupKFold

from recover import config
from recover.eval.metrics import cluster_bootstrap_diff
from recover.learn.policy import CompactController, LearnedPolicy, contexts, load_bundle, save_bundle
from recover.learn.records import FEATURES, harness_records, legacy_records, load_records, save_records
from recover.runtime import harness

A = list(config.ACTIONS)


def train_only(records):
    bad = sorted({r["group"]["split"] for r in records} - {"train"})
    if bad:
        raise ValueError(f"records from {bad}: learning uses the train split only (final data stays sealed)")
    return records


def pool_dev(records):
    train_only(records)
    return [r for r in records if not r["group"]["dev"]], [r for r in records if r["group"]["dev"]]


def fit_bundle(records, seed=0):
    """Predictor, compact controller, and the two flat controls with the same records, actions and budget."""
    flat = LearnedPolicy("flat", seed=seed).fit(records)
    compact = CompactController(seed=seed).fit(records)
    imp = flat.ensemble.importances()
    top = [FEATURES[p] for p, v in sorted(imp.items(), key=lambda kv: -kv[1])[:config.MEMORY_BUDGET] if v > 0]
    return {"flat": flat,
            "flat_k": LearnedPolicy("flat_k", features=top, seed=seed).fit(records),            # own top-k selection
            "flat_same": LearnedPolicy("flat_same", features=compact.used, seed=seed).fit(records),  # compact's set
            "compact": compact}


def _view(ctx):
    return {"working_state": ctx["x"]}


def _crossfit_oracle(ctx):
    """Best action chosen on replicate 1, scored on the other replicates (falls back to rep 1 when only one)."""
    first = {a: ctx["J"][a][min(ctx["J"][a])] for a in ctx["J"]}
    return min(first, key=first.get)


MEMORY_READERS = {"flat", "flat_k", "flat_same", "compact", "dependency_rule"}   # decide from encoder memory


def systems_for(bundle):
    out = {name: (lambda v, p=p: p.decide(v)) for name, p in bundle.items()}
    out.update({f"always_{a}": (lambda v, a=a: (a, {"reason": "fixed"})) for a in A})
    out["dependency_rule"] = lambda v: (harness.dependency_rule(v), {"reason": "rule"})
    return out


def score(decide, ctxs, crossfit=False, reads_memory=False):
    """Per-context observed J/U/USD of the chosen action (mean over its replicates). Unexecuted -> unscorable.
    The encoder's cost is charged to systems that decide from memory and to actions that broadcast it."""
    rows, unscorable, reasons, acts = {}, 0, Counter(), Counter()
    for c in ctxs:
        if crossfit:
            a, info = _crossfit_oracle(c), {"reason": "oracle"}
            reps = {r: v for r, v in c["J"][a].items() if r != min(c["J"][a])} or c["J"][a]
        else:
            a, info = decide(_view(c))
            reps = c["J"].get(a)
        reasons[info.get("reason")] += 1
        acts[a] += 1
        if not reps:
            unscorable += 1
            continue
        mem = c["memory_usd"] if (reads_memory or a in ("retrieve_validate", "revise_validate")) else 0.0
        rows[c["context"]] = (float(np.mean(list(reps.values()))) + config.LAMBDA * mem / c["c0"],
                              float(np.mean([c["U"][a][r] for r in reps])),
                              float(np.mean([c["usd"][a][r] for r in reps])) + mem)
    return rows, {"unscorable": unscorable, "reasons": dict(reasons), "actions": dict(acts)}


def _summary(rows, meta, ctxs):
    v = np.array(list(rows.values())) if rows else np.zeros((0, 3))
    fb = sum(n for k, n in meta["reasons"].items() if k in ("missing", "unseen", "ambiguous", "indistinguishable", "no_leaf"))
    return {"J": round(float(v[:, 0].mean()), 4) if len(v) else None, "success": round(float(v[:, 1].mean()), 4) if len(v) else None,
            "usd": round(float(v[:, 2].mean()), 6) if len(v) else None, "scored": len(rows), **meta,
            "fallback_rate": round(fb / max(len(ctxs), 1), 4)}


def evaluate(records, folds=5, seed=0):
    pool, dev = pool_dev(records)
    out = {"records": len(records), "pool_records": len(pool), "dev_records": len(dev)}
    if dev and pool:   # fit on the pool, score dev histories
        bundle, ctxs = fit_bundle(pool, seed), [c for c in contexts(dev) if all(c["J"].get(a) for a in A)]
        out["dev"] = {"contexts": len(ctxs), "systems": {}}
        for name, fn in systems_for(bundle).items():
            out["dev"]["systems"][name] = _summary(*score(fn, ctxs, reads_memory=name in MEMORY_READERS), ctxs)
        out["dev"]["systems"]["oracle_cross_fit"] = _summary(*score(None, ctxs, crossfit=True), ctxs)
    pctx = [c for c in contexts(pool) if all(c["J"].get(a) for a in A)]
    tasks = sorted({c["task"] for c in pctx})
    k = min(folds, len(tasks))
    if k >= 2:   # grouped cross-validation over source tasks inside the pool
        per = {}
        task_of = np.array([c["task"] for c in pctx])
        for f, (tr, te) in enumerate(GroupKFold(n_splits=k).split(pctx, groups=task_of)):
            tr_ctx = {pctx[i]["context"] for i in tr}
            bundle = fit_bundle([r for r in pool if r["context"] in tr_ctx], seed + f)
            test = [pctx[i] for i in te]
            for name, fn in systems_for(bundle).items():
                rows, meta = score(fn, test, reads_memory=name in MEMORY_READERS)
                agg = per.setdefault(name, [{}, Counter(), Counter(), 0])
                agg[0].update(rows), agg[1].update(meta["reasons"]), agg[2].update(meta["actions"])
                agg[3] += meta["unscorable"]
            rows, meta = score(None, test, crossfit=True)
            agg = per.setdefault("oracle_cross_fit", [{}, Counter(), Counter(), 0])
            agg[0].update(rows), agg[1].update(meta["reasons"]), agg[2].update(meta["actions"])
        cv = {name: _summary(rows, {"unscorable": un, "reasons": dict(rs), "actions": dict(ac)}, pctx)
              for name, (rows, rs, ac, un) in per.items()}
        common = sorted(set.intersection(*(set(v[0]) for v in per.values())))
        tk = [next(c["task"] for c in pctx if c["context"] == x) for x in common]
        J = {n: np.array([per[n][0][x][0] for x in common]) for n in per}
        diffs = {f"{a}_minus_{b}": {k2: round(v, 4) for k2, v in cluster_bootstrap_diff(tk, J[a], J[b]).items()}
                 for a, b in (("flat", "dependency_rule"), ("compact", "dependency_rule"), ("compact", "flat_k"),
                              ("flat_same", "compact"), ("flat", "always_retrieve_validate"),
                              ("flat", "oracle_cross_fit"))}
        out["grouped_cv"] = {"folds": k, "tasks": len(tasks), "contexts": len(pctx), "systems": cv,
                             "J_differences_task_bootstrap": diffs}
    return out


def decide_cmd(model_dir, change_id, records_path=None):
    from recover.memory.store import Store
    from recover.memory.state import observe_change
    from recover.tasks import checker
    store = Store()
    bundle, manifest = load_bundle(model_dir)
    ch = next(c for c in store.get_changes() if c.change_id == change_id)
    ckpt = next(c for c in store.get_checkpoints() if c["scenario_id"] == ch.scenario_id)
    view = harness.decision_view(ckpt, ch)
    out = {"model_id": manifest["model_id"], "visible": {"plan": view["plan"], "change": view["change"],
                                                         "true_predicates": [p for p, v in view["working_state"].items() if v]}}
    for name, policy in bundle.items():
        action, info = policy.decide(view)
        out[name] = {"action": action, **info}
    compact = bundle["compact"]
    action, state, slots = compact.online(ckpt["memory"]["records"], ckpt["plan"], checker.load_table(ckpt["table"]),
                                          observe_change(ch))
    out["compact_online"] = {"action": action, "state": state, "memory_slots": slots,
                             "full_memory_records": len(ckpt["memory"]["records"])}
    if records_path:
        ctx = harness._sha([ckpt["checkpoint_id"], change_id])[:16]
        out["observed"] = [{"action": r["action"], "rep": r["rep"], "success": r["outcome"]["success"],
                            "usd": r["outcome"]["usd"], "J": round(r["target"]["J"], 4), "cell_n": r["target"]["cell_n"]}
                           for r in load_records(records_path) if r["context"] == ctx]
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Learned first-action policies (train split only).")
    ap.add_argument("cmd", choices=("records", "evaluate", "fit", "decide"))
    ap.add_argument("--source", choices=("harness", "legacy"), default="harness")
    ap.add_argument("--records")
    ap.add_argument("--out")
    ap.add_argument("--model")
    ap.add_argument("--change-id")
    ap.add_argument("--note", default="")
    ap.add_argument("--include-dev", action="store_true")
    ap.add_argument("--satisfaction", action="store_true", help="U = constraint satisfaction (pilot fallback rule)")
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args(argv)
    if args.cmd == "records":
        from recover.memory.store import Store
        rows, manifest = (harness_records if args.source == "harness" else legacy_records)(Store(), args.satisfaction)
        rows = [r for r in rows if r["group"]["split"] == "train"]   # final-side records are never written out
        manifest["n_train"] = len(rows)
        save_records(rows, manifest, args.out)
        print(json.dumps(manifest, indent=1))
    elif args.cmd == "evaluate":
        print(json.dumps(evaluate(load_records(args.records), args.folds, args.seed), indent=1, default=str))
    elif args.cmd == "fit":
        records = load_records(args.records)
        pool, dev = pool_dev(records)
        data = records if args.include_dev else pool
        bundle = fit_bundle(data, args.seed)
        manifest = json.loads(open(args.records + ".manifest.json").read())
        extra = {"data_note": args.note, "records": {**manifest, "used": len(data), "include_dev": args.include_dev,
                                                     "tasks": len({r["group"]["task"] for r in data}),
                                                     "contexts": len({r["context"] for r in data})},
                 "tree": {"n_trees": bundle["flat"].n_trees, "max_depth": bundle["flat"].max_depth,
                          "min_leaf": bundle["flat"].min_leaf, "seed": args.seed},
                 "policy_thresholds": {"min_support": bundle["flat"].min_support,
                                       "min_confidence": bundle["flat"].min_confidence},
                 "compact": {"tests": bundle["compact"].tests, "leaves": bundle["compact"].leaves,
                             "excluded_incomplete_contexts": bundle["compact"].excluded_incomplete}}
        print(json.dumps(save_bundle(bundle, args.out, extra), indent=1, default=str))
    else:
        print(json.dumps(decide_cmd(args.model, args.change_id, args.records), indent=1, default=str))


if __name__ == "__main__":
    main()
