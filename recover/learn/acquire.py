"""Decision-aware acquisition over a paid rollout bank, with matched controls (train split, development curves).

The bank holds node-level outcomes that were really paid for: node = (context, action, replicate), one record each.
A simulated acquisition run reveals nodes one at a time; selectors see only the public part of the bank (decision-time
states, node identities, eligibility) and the labels already revealed. They never see unrevealed outcomes, including
an unrevealed node's realized cost: they plan with an expected-cost model and are charged the realized cost on reveal.

Definitions (n = node (c, a, r); x_c = decision-time predicates of context c; L = revealed nodes):
  Eligible        n is in the training pool (train split, not dev), unrevealed, and is the NEXT replicate of its
                  (c, a) cell (rep 1, then 2, ...): replicates are revealed in order and each exactly once, so a second
                  retrieval of the same outcome can never pose as an independent replicate. `continue` has only rep 1.
  Posterior       F = {f_1..f_M}: M Poisson-bootstrap regression trees of J on (x, a), same depth/leaf as the learner.
                  Bootstrap weights are a fixed function of (seed, tree, node id), so adding one row leaves every other
                  row's weights unchanged (common random numbers for cheap, low-noise refits).
  Policy          pi_L(x) = argmin_a mean_m f_m(x, a).
  Outcome model   y | truth m ~ f_m(x_c, a) + sigma * z, sigma = pooled within-cell replicate SD of revealed J.
  Reference pool  R = every context of the training pool (labels hidden), equally weighted: where the learned policy
                  will act. Dev contexts are never in R; they only score the learning curves.
  EVSI(n)         (1/K) sum_k (1/|R|) sum_{x in R} [ f_mk(x, pi_0(x)) - f_mk(x, pi_k(x)) ]
                  with K hypothetical (truth m_k, z_k) pairs; pi_0 / pi_k = argmin of a cheap M_r-tree refit without /
                  with the hypothetical row (n, y_k). It is zero whenever the hypothetical outcome changes no decision,
                  however uncertain the prediction is.
  Expected cost   C_hat(a) = mean charged cost of revealed nodes with action a; charged cost = realized USD, floored at
                  OBSERVE_COST_FLOOR x median revealed replay USD (so `continue`, which spends no tokens, is not free).
  Overhead        selection work is charged to the same budget at CPU_USD_PER_HOUR using a deterministic operation
                  model (TREE_FIT_S per tree fit, TREE_PRED_S per tree-row prediction), so overshoot can be prevented.
  Score           decision: EVSI(n) / C_hat(a); uncertainty: sd_m f_m(x_c, a) / C_hat(a).

Strategies (same seed nodes, eligibility, posterior, cost model, batch size, budget accounting):
  random        uniform over eligible nodes
  cost_random   eligible nodes with probability proportional to 1 / C_hat (control for "cheap labels")
  passive       contexts arrive in a seeded order (repeating); a behaviour policy picks one action per arrival:
                the pre-declared dependency rule with prob 1 - PASSIVE_RANDOM, else uniform; the next replicate of
                that cell is logged. It cannot choose contexts.
  uncertainty   top sd/C_hat, at most one node per context per batch, epsilon-random slots
  decision      prefilter P candidates (contested decisions / in-play actions per cost, plus random ones), score EVSI/C_hat,
                take the top ones (one per context per batch); epsilon-random slots. If no candidate has EVSI > 0 the
                batch is filled at random (the value-stop rule would stop here; curves continue to the budget).

Approximations: K = 3 hypothetical outcomes per candidate (Gauss-Hermite nodes paired with sampled truths); M_r = 5
refit trees; only P = 32 + 8 candidates are scored per batch; no joint batch value (greedy, one node per context per
batch). For depth-limited trees a single observation often changes no decision, so EVSI is exactly zero for most nodes
(the value of information is non-concave). A KG(*)-style variant that weights the hypothetical row x4 / x8 was tried
on the diagnostic bank and only added refit noise, so it is not used; zero-value batches are filled at random instead.

Stopping: stop when the planned overhead of the next selection or the cheapest expected purchase does not fit the
remaining budget, or nothing is eligible. If a node's realized cost exceeds what is left, the run is censored: it is
charged exactly the remaining budget and gets no label (as a branch hitting its cap would), and stops.
"""
import argparse
import hashlib
import json
import math
import statistics
import time
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from sklearn.tree import DecisionTreeRegressor

from recover import config
from recover.eval.metrics import two_way_bootstrap_diff
from recover.learn.policy import LearnedPolicy
from recover.learn.records import FEATURES, load_records
from recover.learn.train import score as score_policy
from recover.learn.policy import contexts as policy_contexts

A = list(config.ACTIONS)
STRATEGIES = ("random", "cost_random", "passive", "uncertainty", "decision")
BATCH = 8
EPSILON = config.ACQ_EPSILON        # share of batch slots filled uniformly at random (decision & uncertainty)
M_POST, M_REFIT = config.ENSEMBLE_SIZE, 5
K_HYP = config.ACQ_HYPOTHETICALS
P_SCORED, P_RANDOM = 32, 8          # candidates scored by EVSI per batch: prefilter top + random extras
PASSIVE_RANDOM = 0.2                # behaviour policy: dependency rule, else uniform action
SEED_CONTEXTS = 4                   # seed nodes: these contexts x every action, rep 1 (same for all strategies)
TREE_FIT_S, TREE_PRED_S = 2e-3, 1e-6
FRACTIONS = (0.05, 0.1, 0.2, 0.35, 0.5, 0.75)
Z = {1: [0.0], 2: [-1.0, 1.0], 3: [-1.2247, 0.0, 1.2247]}   # Gauss-Hermite nodes for N(0,1)


def _h(*parts):
    return int(hashlib.sha256(":".join(map(str, parts)).encode()).hexdigest()[:8], 16)   # 32-bit seed


def fingerprint(r):
    """Everything that makes two nodes' outcomes comparable. Mixed fingerprints are never pooled."""
    ck, co = r["checkpoint"], r["continuation"]
    return json.dumps({"team": ck.get("team_hash"), "model": ck.get("model"), "H": co.get("H"),
                       "turns": co.get("max_turns_per_state"), "code": co.get("code"),
                       "predicate_code": r["visible"].get("predicate_code"), "metric": r["target"]["metric"],
                       "lambda": r["target"]["lambda"], "c0": r["target"]["c0_usd"]}, sort_keys=True)


# -- bank --------------------------------------------------------------------------------------------------------------

class RevealBank:
    """Node-level outcomes behind a reveal interface. `public` holds no outcome; `_labels` is only read by `reveal`."""

    def __init__(self, records, include_dev=False):
        """include_dev: dev histories join the purchasable pool (held-out runs, where no dev check is needed)."""
        prints = {fingerprint(r) for r in records}
        if len(prints) != 1:
            raise ValueError(f"records mix {len(prints)} configurations; acquisition never pools across them")
        if {r["group"]["split"] for r in records} != {"train"}:
            raise ValueError("acquisition uses train-split records only")
        self.fingerprint = hashlib.sha256(prints.pop().encode()).hexdigest()[:16]
        self._labels = {r["record_id"]: {"J": r["target"]["J"], "U": r["target"]["U"], "usd": r["outcome"]["usd"]}
                        for r in records}
        self._records = {r["record_id"]: r for r in records}
        ctx = {}
        for r in records:
            ctx.setdefault(r["context"], {"task": r["group"]["task"], "dev": r["group"]["dev"],
                                          "x": np.array([float(r["visible"]["predicates"][p]) for p in FEATURES]),
                                          "state": r["visible"]["predicates"]})
        self.contexts = ctx
        self.nodes = {r["record_id"]: (r["context"], r["action"], r["rep"]) for r in records}
        self.cell = {(c, a, rep): rid for rid, (c, a, rep) in self.nodes.items()}
        in_pool = (lambda c: True) if include_dev else (lambda c: not ctx[c]["dev"])
        self.pool_contexts = sorted(c for c in ctx if in_pool(c))
        self.dev_contexts = sorted(c for c, v in ctx.items() if v["dev"])
        self.pool = sorted(rid for rid, (c, _, _) in self.nodes.items() if in_pool(c))
        self.records_sha = hashlib.sha256(json.dumps(sorted(self._labels)).encode()).hexdigest()[:16]
        self.reset()

    def reset(self):
        self.revealed = {}

    def public(self):
        return {"contexts": self.contexts, "nodes": self.nodes, "pool": self.pool}

    def eligible(self):
        out = []
        for rid in self.pool:
            if rid in self.revealed:
                continue
            c, a, rep = self.nodes[rid]
            if rep == 1 or self.cell.get((c, a, rep - 1)) in self.revealed:
                out.append(rid)
        return out

    def reveal(self, rid):
        if rid in self.revealed:
            raise ValueError(f"node {rid} already revealed: an outcome is bought once")
        if rid not in set(self.eligible()):
            raise ValueError(f"node {rid} is not eligible (dev, or an earlier replicate is unrevealed)")
        self.revealed[rid] = dict(self._labels[rid])
        return self.revealed[rid]

    def full_cost(self, floor):
        return sum(max(self._labels[r]["usd"], floor) for r in self.pool)

    def replay_usd(self):
        """Actual spend that built the bank (all branches incl. dev), not a simulated reveal cost."""
        return sum(v["usd"] for v in self._labels.values())

    def revealed_records(self):
        return [self._records[r] for r in self.revealed]

    def dev_records(self):
        return [r for r in self._records.values() if r["group"]["dev"]]


# -- posterior --------------------------------------------------------------------------------------------------------

class PoissonForest:
    """M depth-limited trees on Poisson(1)-weighted rows; weights depend only on (seed, tree, row id)."""

    _W = {}   # (seed, node id) -> weights: a pure function of its key, shared by every refit

    def __init__(self, m, seed):
        self.m, self.seed = m, seed
        self.fits = 0

    def weights(self, rid):
        key = (self.seed, rid)
        if key not in self._W:
            self._W[key] = np.random.default_rng(_h(self.seed, rid)).poisson(1.0, M_POST)
        return self._W[key][:self.m]

    def fit(self, rids, D, y):
        W = np.array([self.weights(r) for r in rids])
        self.trees = []
        for j in range(self.m):
            t = DecisionTreeRegressor(max_depth=config.TREE_MAX_DEPTH, min_samples_leaf=config.TREE_MIN_LEAF,
                                      random_state=0)
            keep = W[:, j] > 0
            self.trees.append(t.fit(D[keep], y[keep], sample_weight=W[keep, j]) if keep.any() else None)
            self.fits += 1
        return self

    def predict(self, DR):
        """DR: {action: design rows for the reference contexts} -> (m, n_ctx, n_actions)."""
        out = np.zeros((self.m, len(next(iter(DR.values()))), len(A)))
        for j, t in enumerate(self.trees):
            for k, a in enumerate(A):
                out[j, :, k] = t.predict(DR[a]) if t is not None else 0.0
        return out


def _design(x, a):
    return np.concatenate([x, np.eye(len(A))[A.index(a)]])


# -- simulator --------------------------------------------------------------------------------------------------------

class Run:
    def __init__(self, bank, strategy, seed, cpu_usd_per_hour=config.CPU_USD_PER_HOUR, z=None):
        if strategy not in STRATEGIES:
            raise ValueError(strategy)
        self.bank, self.strategy, self.seed, self.cpu = bank, strategy, seed, cpu_usd_per_hour
        self.rng = np.random.RandomState(_h("strategy", strategy, seed))
        self.z = Z[K_HYP] if z is None else z
        bank.reset()
        pub = bank.public()
        self.ctx, self.nodes = pub["contexts"], pub["nodes"]
        self.R = bank.pool_contexts
        self.DR = {a: np.array([_design(self.ctx[c]["x"], a) for c in self.R]) for a in A}
        self.Ridx = {c: i for i, c in enumerate(self.R)}
        self.log, self.spent, self.overhead_usd, self.overhead_cpu_s, self.censored = [], 0.0, 0.0, 0.0, False
        self.diag = defaultdict(list)
        seed_rng = np.random.RandomState(_h("seed-nodes", seed))   # identical for every strategy at this seed
        seed_ctx = seed_rng.choice(self.R, size=min(SEED_CONTEXTS, len(self.R)), replace=False)
        self.seed_nodes = [bank.cell[(c, a, 1)] for c in seed_ctx for a in A if (c, a, 1) in bank.cell]
        for rid in self.seed_nodes:
            self._buy(rid, budget=math.inf, phase="seed")
        self.passive_order = []

    # cost model -------------------------------------------------------------------------------------------------
    def floor(self):
        replays = [v["usd"] for r, v in self.bank.revealed.items() if self.nodes[r][1] != "continue" and v["usd"] > 0]
        return config.OBSERVE_COST_FLOOR * (statistics.median(replays) if replays else 1e-3)

    def charge(self, usd):
        return max(usd, self.floor())

    def c_hat(self, a):
        key = len(self.bank.revealed)   # memo per reveal count: the model only changes when a label arrives
        if getattr(self, "_chat_key", None) != key:
            fl = self.floor()
            seen = defaultdict(list)
            for r, v in self.bank.revealed.items():
                seen[self.nodes[r][1]].append(max(v["usd"], fl))
            self._chat = {b: statistics.fmean(seen[b]) if seen[b] else fl for b in A}
            self._chat_key = key
        return self._chat[a]

    # bookkeeping ------------------------------------------------------------------------------------------------
    def _buy(self, rid, budget, phase):
        label = self.bank.reveal(rid)
        cost = self.charge(label["usd"])
        if self.spent + cost > budget:              # the branch would hit its cap: pay what is left, learn nothing
            self.bank.revealed.pop(rid)
            self.log.append({"node": rid, "cost": budget - self.spent, "phase": "censored", "spent": budget})
            self.spent, self.censored = budget, True
            return False
        self.spent += cost
        self.log.append({"node": rid, "cost": cost, "phase": phase, "spent": self.spent})
        return True

    def _overhead(self, fits, preds, budget):
        usd = (fits * TREE_FIT_S + preds * TREE_PRED_S) / 3600 * self.cpu
        if self.spent + usd > budget:
            return False
        self.spent += usd
        self.overhead_usd += usd
        self.log.append({"node": None, "cost": usd, "phase": "overhead", "spent": self.spent})
        return True

    def _rows(self):
        rids = sorted(self.bank.revealed)
        D = np.array([_design(self.ctx[self.nodes[r][0]]["x"], self.nodes[r][1]) for r in rids])
        y = np.array([self.bank.revealed[r]["J"] for r in rids])
        return rids, D, y

    def sigma(self):
        cells = defaultdict(list)
        for r, v in self.bank.revealed.items():
            c, a, _ = self.nodes[r]
            if a != "continue":
                cells[(c, a)].append(v["J"])
        var = [np.var(v, ddof=1) for v in cells.values() if len(v) > 1]
        return float(np.sqrt(np.mean(var))) if var else 0.1

    # selection ---------------------------------------------------------------------------------------------------
    def planned_ops(self, n_elig):
        n_r = len(self.R) * len(A)
        if self.strategy in ("random", "cost_random", "passive"):
            return 0, 0
        if self.strategy == "uncertainty":
            return M_POST, M_POST * n_r
        scored = min(P_SCORED + P_RANDOM, n_elig)
        return M_POST + M_REFIT + scored * K_HYP * M_REFIT, (M_POST + M_REFIT + scored * K_HYP * M_REFIT) * n_r

    def _diverse(self, ranked, k):
        out, used = [], set()
        for rid in ranked:
            if self.nodes[rid][0] not in used:
                out.append(rid)
                used.add(self.nodes[rid][0])
            if len(out) == k:
                break
        return out

    def _explore(self, picked, elig):
        """Each slot independently becomes a uniform random eligible node with probability EPSILON."""
        rest = [r for r in elig if r not in picked]
        out = []
        for rid in picked:
            if rest and self.rng.rand() < EPSILON:
                out.append(rest.pop(self.rng.randint(len(rest))))
            else:
                out.append(rid)
        return out

    def posterior(self):
        rids, D, y = self._rows()
        F = PoissonForest(M_POST, self.seed).fit(rids, D, y)
        return F, F.predict(self.DR), (rids, D, y)

    def evsi(self, rid, Fp, data, G0pi, sigma):
        """Mean improvement of the policy, under sampled truths, from refitting with one hypothetical outcome."""
        rids, D, y = data
        c, a, _ = self.nodes[rid]
        ci, ai = self.Ridx[c], A.index(a)
        truths = np.random.RandomState(_h("truths", self.seed, rid)).choice(Fp.shape[0], len(self.z), replace=False)
        gains = []
        rows = np.arange(len(self.R))
        for m, z in zip(truths, self.z):
            yk = Fp[m, ci, ai] + sigma * z
            G = PoissonForest(M_REFIT, self.seed).fit(rids + [rid], np.vstack([D, _design(self.ctx[c]["x"], a)]),
                                                      np.append(y, yk))
            pik = G.predict(self.DR).mean(axis=0).argmin(axis=1)
            gains.append(float(np.mean(Fp[m, rows, G0pi] - Fp[m, rows, pik])))
        return float(np.mean(gains))

    def select(self, elig):
        s = self.strategy
        if s == "random":
            idx = self.rng.choice(len(elig), min(BATCH, len(elig)), replace=False)
            return [elig[i] for i in idx], {}
        if s == "cost_random":
            p = np.array([1.0 / self.c_hat(self.nodes[r][1]) for r in elig])
            idx = self.rng.choice(len(elig), min(BATCH, len(elig)), replace=False, p=p / p.sum())
            return [elig[i] for i in idx], {}
        if s == "passive":
            from recover.runtime.harness import dependency_rule
            eligible, out = set(elig), []
            for _ in range(4 * len(self.R)):
                if len(out) == BATCH:
                    break
                if not self.passive_order:
                    self.passive_order = list(self.rng.permutation(self.R))
                c = self.passive_order.pop(0)
                a = (dependency_rule({"working_state": self.ctx[c]["state"]}) if self.rng.rand() >= PASSIVE_RANDOM
                     else A[self.rng.randint(len(A))])
                nxt = next((self.bank.cell[(c, a, r)] for r in range(1, 10) if (c, a, r) in self.bank.cell
                            and self.bank.cell[(c, a, r)] not in self.bank.revealed), None)
                if nxt in eligible and nxt not in out:
                    out.append(nxt)
            return out, {}
        F, Fp, data = self.posterior()
        if s == "uncertainty":
            sd = Fp.std(axis=0)
            sc = {r: sd[self.Ridx[self.nodes[r][0]], A.index(self.nodes[r][1])] / self.c_hat(self.nodes[r][1]) for r in elig}
            ranked = sorted(elig, key=lambda r: -sc[r])
            return self._explore(self._diverse(ranked, BATCH), elig), {"unc": sc}
        # decision
        mean = Fp.mean(axis=0)
        pi = mean.argmin(axis=1)
        best_share = np.stack([(Fp.argmin(axis=2) == k).mean(axis=0) for k in range(len(A))], axis=1)
        contest = 1.0 - best_share[np.arange(len(self.R)), pi]

        def proxy(r):
            c, a, _ = self.nodes[r]
            i = self.Ridx[c]
            in_play = float(pi[i] == A.index(a) or best_share[i, A.index(a)] > 0)
            return (contest[i] + 1e-3) * in_play / self.c_hat(a)
        top = sorted(elig, key=lambda r: -proxy(r))[:P_SCORED]
        others = [r for r in elig if r not in set(top)]
        extra = [others[i] for i in self.rng.choice(len(others), min(P_RANDOM, len(others)), replace=False)] if others else []
        cand = top + extra
        rids, D, y = data
        G0 = PoissonForest(M_REFIT, self.seed).fit(rids, D, y)
        G0pi = G0.predict(self.DR).mean(axis=0).argmin(axis=1)
        sigma = self.sigma()
        value = {r: self.evsi(r, Fp, data, G0pi, sigma) for r in cand}
        sc = {r: value[r] / self.c_hat(self.nodes[r][1]) for r in cand}
        ranked = [r for r in sorted(cand, key=lambda r: -sc[r]) if value[r] > 0]
        picked = self._diverse(ranked, BATCH)
        self.diag["evsi_chosen_share_of_batch"].append(len(picked) / BATCH)
        if len(picked) < BATCH:   # nothing else is expected to change a decision: fill at random (value-stop point)
            rest = [r for r in elig if r not in picked]
            picked += [rest[i] for i in self.rng.choice(len(rest), min(BATCH - len(picked), len(rest)), replace=False)]
        sd = Fp.std(axis=0)
        unc = {r: sd[self.Ridx[self.nodes[r][0]], A.index(self.nodes[r][1])] / self.c_hat(self.nodes[r][1]) for r in elig}
        unc_top = set(self._diverse(sorted(elig, key=lambda r: -unc[r]), BATCH))
        self.diag["overlap_with_uncertainty_top"].append(len(set(picked) & unc_top) / max(len(picked), 1))
        self.diag["positive_evsi_share"].append(float(np.mean([value[r] > 0 for r in cand])))
        if len(cand) > 2:
            a_ = np.argsort(np.argsort([sc[r] for r in cand]))
            b_ = np.argsort(np.argsort([unc[r] for r in cand]))
            self.diag["rank_corr_evsi_vs_uncertainty"].append(float(np.corrcoef(a_, b_)[0, 1]))
        return self._explore(picked, elig), {"evsi": value, "score": sc, "unc": unc}

    def run(self, budget):
        if self.spent > budget:
            raise ValueError(f"budget ${budget:.5f} is below the shared seed data's cost ${self.spent:.5f}")
        while True:   # only nodes whose EXPECTED cost fits are eligible; realized cost may still censor
            elig = [r for r in self.bank.eligible() if self.spent + self.c_hat(self.nodes[r][1]) <= budget]
            if not elig:
                break
            fits, preds = self.planned_ops(len(elig))
            t0 = time.process_time()
            if not self._overhead(fits, preds, budget):
                break
            batch, _ = self.select(elig)
            self.overhead_cpu_s += time.process_time() - t0
            if not batch:
                break
            for rid in batch:
                if self.spent + self.c_hat(self.nodes[rid][1]) > budget:
                    continue
                if not self._buy(rid, budget, "acquire"):
                    return self
        return self

    def snapshot(self, budget):
        """Revealed nodes at the last moment cumulative spend was within `budget` (seed included)."""
        out = []
        for e in self.log:
            if e["spent"] > budget + 1e-12:
                break
            if e["node"] and e["phase"] in ("seed", "acquire"):
                out.append(e["node"])
        return out


# -- development curves -------------------------------------------------------------------------------------------------

def evaluate_snapshot(bank, nodes, dev_ctxs, seed):
    recs = [bank._records[r] for r in nodes]
    policy = LearnedPolicy(seed=seed).fit(recs)
    rows, meta = score_policy(policy.decide, dev_ctxs, reads_memory=True)
    argmin = LearnedPolicy(seed=seed, min_support=0, min_confidence=0.0).fit(recs)
    rows2, _ = score_policy(argmin.decide, dev_ctxs, reads_memory=True)
    J = [rows[c["context"]][0] for c in dev_ctxs]
    J2 = [rows2[c["context"]][0] for c in dev_ctxs]
    return {"J": float(np.mean(J)), "J_per_context": J, "J_argmin": float(np.mean(J2)), "J_argmin_per_context": J2,
            "success": float(np.mean([v[1] for v in rows.values()])), "labels": len(nodes),
            "fallback": sum(n for k, n in meta["reasons"].items() if k != "predicted") / max(len(dev_ctxs), 1),
            "actions": dict(Counter(bank.nodes[r][1] for r in nodes))}


def _job(args):
    records, strategy, seed, cpu, fractions, eval_records = args
    bank = RevealBank(records, include_dev=eval_records is not None)
    dev = [c for c in policy_contexts(eval_records if eval_records is not None else bank.dev_records())
           if all(c["J"].get(a) for a in A)]
    run = Run(bank, strategy, seed, cpu)
    total = bank.full_cost(run.floor())
    run.run(max(fractions) * total)
    curve = {f: {**evaluate_snapshot(bank, run.snapshot(f * total), dev, seed), "spent_budget": f * total}
             for f in fractions}
    acquired = [e for e in run.log if e["phase"] == "acquire"]
    return strategy, seed, {"curve": curve, "purchases": len(acquired), "censored": run.censored,
                            "mean_cost": float(np.mean([e["cost"] for e in acquired])) if acquired else None,
                            "seed_cost": sum(e["cost"] for e in run.log if e["phase"] == "seed"),
                            "overhead_usd": run.overhead_usd, "overhead_cpu_s": run.overhead_cpu_s,
                            "spent": run.spent, "total_cost": total,
                            "diag": {k: float(np.mean(v)) for k, v in run.diag.items()}}


def _code():
    root = Path(__file__).resolve().parent.parent
    return {f: hashlib.sha256((root / f).read_bytes()).hexdigest()[:12]
            for f in ("learn/acquire.py", "learn/policy.py", "learn/train.py", "learn/models.py", "learn/records.py")}


def cache_key(bank, strategies, seeds, cpu, fractions):
    """Results are reused only for the same bank, labels, settings AND code (a code change invalidates them)."""
    return hashlib.sha256(json.dumps({"bank": bank.fingerprint, "code": _code(), "records": bank.records_sha, "strategies": strategies,
                                      "seeds": seeds, "cpu": cpu, "fractions": fractions, "batch": BATCH,
                                      "eps": EPSILON, "k": K_HYP, "m": [M_POST, M_REFIT], "p": [P_SCORED, P_RANDOM],
                                      "passive": PASSIVE_RANDOM, "seedctx": SEED_CONTEXTS,
                                      "tree": [config.TREE_MAX_DEPTH, config.TREE_MIN_LEAF]},
                                     sort_keys=True).encode()).hexdigest()[:16]


def curves(records, strategies=STRATEGIES, seeds=10, cpu=config.CPU_USD_PER_HOUR, fractions=FRACTIONS, workers=8,
           cache_dir=None, eval_records=None):
    """Learning curves. Default: pool = non-dev train, scored on dev. With `eval_records` (held-out records, never put
    in the bank), pool = all train and the curves are scored on those contexts instead."""
    bank = RevealBank(records, include_dev=eval_records is not None)
    key = cache_key(bank, list(strategies), seeds, cpu, list(fractions))
    if eval_records is not None:
        key = hashlib.sha256((key + json.dumps(sorted(r["record_id"] for r in eval_records))).encode()).hexdigest()[:16]
    if cache_dir and (Path(cache_dir) / f"{key}.json").exists():
        return json.loads((Path(cache_dir) / f"{key}.json").read_text())
    jobs = [(records, s, seed, cpu, fractions, eval_records) for s in strategies for seed in range(seeds)]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            done = list(pool.map(_job, jobs))
    else:
        done = [_job(j) for j in jobs]
    runs = defaultdict(dict)
    for s, seed, res in done:
        runs[s][seed] = res
    dev_tasks = [c["task"] for c in policy_contexts(eval_records if eval_records is not None else bank.dev_records())
                 if all(c["J"].get(a) for a in A)]
    fr = [f for f in fractions if f < 1.0]

    def auc(s, metric="J_per_context"):
        return np.array([np.mean([runs[s][k]["curve"][f][metric] for f in fr], axis=0) for k in range(seeds)])
    out = {"key": key, "bank": {"fingerprint": bank.fingerprint, "records_sha": bank.records_sha,
                                "pool_nodes": len(bank.pool), "pool_contexts": len(bank.pool_contexts),
                                "dev_contexts": len(dev_tasks), "bank_construction_replay_usd": bank.replay_usd()},
           "summary": {}, "differences_auc_J": {}, "runs": {s: {str(k): v for k, v in r.items()} for s, r in runs.items()}}
    for s in strategies:
        out["summary"][s] = {str(f): {m: round(float(np.mean([runs[s][k]["curve"][f][m] for k in range(seeds)])), 4)
                                      for m in ("J", "J_argmin", "success", "labels", "fallback")} for f in fractions}
        out["summary"][s]["auc_J"] = round(float(auc(s).mean()), 4)
        out["summary"][s]["auc_J_argmin"] = round(float(auc(s, "J_argmin_per_context").mean()), 4)
        out["summary"][s]["labels_by_action_at_max"] = dict(Counter(
            {a: float(np.mean([runs[s][k]["curve"][max(fractions)]["actions"].get(a, 0) for k in range(seeds)])) for a in A}))
        out["summary"][s]["simulated_reveal_usd_at_max"] = round(float(np.mean([runs[s][k]["spent"] for k in range(seeds)])), 5)
        out["summary"][s]["overhead_usd"] = float(np.mean([runs[s][k]["overhead_usd"] for k in range(seeds)]))
        out["summary"][s]["overhead_cpu_s"] = round(float(np.mean([runs[s][k]["overhead_cpu_s"] for k in range(seeds)])), 2)
        out["summary"][s]["purchases"] = float(np.mean([runs[s][k]["purchases"] for k in range(seeds)]))
        out["summary"][s]["diag"] = {d: round(float(np.mean([runs[s][k]["diag"][d] for k in range(seeds)])), 3)
                                     for d in runs[s][0]["diag"]}
    if "decision" in strategies:
        for metric, name in (("J_per_context", "deployed_policy"), ("J_argmin_per_context", "model_argmin")):
            for other in strategies:
                if other != "decision":
                    out["differences_auc_J"][f"{name}:decision_minus_{other}"] = {k: round(v, 4) for k, v in
                        two_way_bootstrap_diff(dev_tasks, auc("decision", metric), auc(other, metric)).items()}
    if cache_dir:
        Path(cache_dir).mkdir(parents=True, exist_ok=True)
        (Path(cache_dir) / f"{key}.json").write_text(json.dumps(out, default=float))
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Development learning curves for acquisition strategies.")
    ap.add_argument("--records", required=True)
    ap.add_argument("--seeds", type=int, default=10)
    ap.add_argument("--strategies", default=",".join(STRATEGIES))
    ap.add_argument("--cpu-usd-per-hour", type=float, default=config.CPU_USD_PER_HOUR)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--cache", default=None)
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    res = curves(load_records(args.records), args.strategies.split(","), args.seeds, args.cpu_usd_per_hour,
                 workers=args.workers, cache_dir=args.cache)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(res, indent=1, default=float))
    print(json.dumps({"key": res["key"], "bank": res["bank"], "summary": {s: {k: v for k, v in d.items() if k in (
        "auc_J", "purchases", "overhead_usd", "diag")} for s, d in res["summary"].items()},
        "differences_auc_J": res["differences_auc_J"]}, indent=1, default=float))


if __name__ == "__main__":
    main()
