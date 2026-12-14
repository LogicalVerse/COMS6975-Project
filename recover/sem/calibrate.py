"""Conversation-level certification of three-way decisions (VALID / BROKEN / ABSTAIN).

Risks are ratios over events, but events (and sampled programs) are nested in conversations, which are the
exchangeable units. Each ratio constraint is linearized per conversation c:

    P(y=0 | d=V) <= dA   <=>  E[X_c - dA * N_c] <= 0     X = #{d=V, y=0},  N = #{d=V}
    P(d=V | y=0) <= dM   <=>  E[X_c - dM * B_c] <= 0     B = #{y=0}
    P(y=1 | d=B) <= dB   <=>  E[Y_c - dB * K_c] <= 0     Y = #{d=B, y=1},  K = #{d=B}

(ratios of expectations under "draw a conversation, then its events"). Each Z_c = num - d * den lies in [-d*m, m] for
m events per conversation, so the null "E[Z] > 0" is tested on the rescaled W = (Z + d*m) / ((1 + d) * m) in [0, 1]
against w0 = d / (1 + d), with a Hoeffding-Bentkus or a Waudby-Smith-Ramdas betting p-value. A threshold is certified
when the max p-value over its risks is <= alpha; thresholds are tested by fixed-sequence testing along a path fixed
in advance (conservative to permissive), so the family-wise error over the path is <= alpha (Learn-then-Test).

Zero accepted examples: if fewer than `n_min` VALID decisions occur on calibration, the threshold is not certified
(p = 1). If nothing is certified, the caller never approves (tau_V = inf): the guarantee then holds trivially.

The linearization is an elementary reduction of a ratio-of-expectations constraint, applied as in LTT; its coverage is
checked by simulation in the tests. It holds only for the calibration distribution; no claim is made under shift.
"""
import math

import numpy as np
from scipy.stats import binom

V, B, A = 1, 0, -1   # decision codes: VALID, BROKEN, ABSTAIN (y uses 1 = still valid, 0 = broken)


def conversation_counts(conv, d, y):
    """Per-conversation counts from event-level arrays. Returns (ids, dict of arrays, events per conversation)."""
    conv, d, y = np.asarray(conv), np.asarray(d), np.asarray(y)
    ids, inv = np.unique(conv, return_inverse=True)

    def tally(mask):
        return np.bincount(inv, weights=mask.astype(float), minlength=len(ids))

    c = {"N": tally(d == V), "X": tally((d == V) & (y == 0)), "B": tally(y == 0),
         "K": tally(d == B), "Y": tally((d == B) & (y == 1))}
    return ids, c, np.bincount(inv, minlength=len(ids))


def _h1(a, b):
    a = np.clip(a, 1e-12, 1 - 1e-12)
    return a * np.log(a / b) + (1 - a) * np.log((1 - a) / (1 - b))


def p_hb(w, w0):
    """Hoeffding-Bentkus p-value for H0: E[W] >= w0, W in [0, 1] (Bates et al. 2021; LTT).

    w has shape (..., n); the last axis holds the exchangeable units. Returns an array of shape (...)."""
    w = np.asarray(w, float)
    n, wbar = w.shape[-1], w.mean(-1)
    p_h = np.exp(-n * _h1(np.minimum(wbar, w0), w0))
    p_b = math.e * binom.cdf(np.ceil(n * wbar), n, w0)
    return np.where(wbar >= w0, 1.0, np.minimum(1.0, np.minimum(p_h, p_b)))


def p_betting(w, w0, alpha=0.05, seed=0):
    """Waudby-Smith-Ramdas style betting p-value for H0: E[W] >= w0, W in [0, 1]; same shapes as p_hb.

    Capital K_t = prod (1 + lam_t (w0 - W_t)) is a nonnegative supermartingale under H0 for any predictable
    lam_t in [0, 1/(1 - w0)); Ville's inequality gives p = 1 / max_t K_t. Units are taken in a fixed random order."""
    w = np.asarray(w, float)
    w = w[..., np.random.default_rng(seed).permutation(w.shape[-1])]
    n = w.shape[-1]
    cap, best = np.ones(w.shape[:-1]), np.ones(w.shape[:-1])
    s, s2 = np.zeros(w.shape[:-1]), np.zeros(w.shape[:-1])
    lam_max = 0.75 / (1 - w0)
    for t in range(n):
        mu = (0.5 + s) / (t + 1)                       # regularized running mean / variance (WSR 2023)
        var = (0.25 + s2 - 2 * mu * s + t * mu * mu) / (t + 1)
        lam = np.minimum(lam_max, np.sqrt(2 * math.log(1 / alpha) / (n * np.maximum(var, 1e-6))))
        wt = w[..., t]
        cap = cap * (1 + lam * (w0 - wt))
        best = np.maximum(best, cap)
        s, s2 = s + wt, s2 + wt * wt
    return np.minimum(1.0, 1.0 / best)


def p_ratio(num, den, delta, m, method="betting", alpha=0.05):
    """p-value for H0: E[num - delta*den] > 0, with num, den per-conversation counts in [0, m] (last axis = units)."""
    z = np.asarray(num, float) - delta * np.asarray(den, float)
    w = (z + delta * m) / ((1 + delta) * m)
    w0 = delta / (1 + delta)
    p = p_betting(w, w0, alpha) if method == "betting" else p_hb(w, w0)
    return float(p) if np.ndim(p) == 0 else p


def p_subsample(num, den, delta, seed=0):
    """Exact test of a CONVERSATION-AVERAGED risk: H0: E[num_c / den_c | den_c > 0] > delta.

    One event is drawn from each conversation's denominator set (one approved event for FA, one broken event for MV),
    giving one Bernoulli per conversation (Dunn, Wasserman & Ramdas 2023 use one draw per group); p is the exact
    binomial tail. This estimand weights conversations equally, unlike the pooled ratio of `p_ratio`; report which is
    certified. Works on (..., n) arrays like p_ratio."""
    num, den = np.asarray(num, float), np.asarray(den, float)
    rng = np.random.default_rng(seed)
    has = den > 0
    hit = (rng.random(den.shape) < np.where(has, num / np.maximum(den, 1), 0)) & has
    n, k = has.sum(-1), hit.sum(-1)
    p = np.where(n > 0, binom.cdf(k, np.maximum(n, 1), delta), 1.0)
    return float(p) if np.ndim(p) == 0 else p


def threshold_pvalue(counts, m, dA, dM, dB=None, n_min=1, method="betting", alpha=0.05):
    """Max p-value over the risks a threshold must satisfy (LTT, several risks). dB=None skips the BROKEN constraint."""
    if counts["N"].sum() < n_min:
        return 1.0                                     # too few approvals to certify anything (zero-accept rule)
    ps = [p_ratio(counts["X"], counts["N"], dA, m, method, alpha),
          p_ratio(counts["X"], counts["B"], dM, m, method, alpha)]
    if dB is not None and counts["K"].sum() > 0:
        ps.append(p_ratio(counts["Y"], counts["K"], dB, m, method, alpha))
    return max(ps)


def fixed_sequence(pvalues, alpha=0.05):
    """Fixed-sequence testing over a pre-ordered path: certified prefix length (0 = nothing certified)."""
    k = 0
    for p in pvalues:
        if p > alpha:
            break
        k += 1
    return k


def certify(path, decide, conv, y, m, dA, dM, dB=None, n_min=1, method="betting", alpha=0.05):
    """Certify thresholds along `path` (conservative first). `decide(theta)` -> event-level decision array.

    Returns (certified prefix of path, p-values tested). Choose the cheapest member of the prefix; if it is empty,
    never approve."""
    ps = []
    for theta in path:
        _, c, _ = conversation_counts(conv, decide(theta), y)
        ps.append(threshold_pvalue(c, m, dA, dM, dB, n_min, method, alpha))
        if ps[-1] > alpha:
            break
    return path[:fixed_sequence(ps, alpha)], ps


def ratio(num, den):
    return float(num.sum() / den.sum()) if den.sum() else float("nan")


def cluster_bootstrap(conv, values_fn, n_boot=2000, seed=0, level=0.95):
    """Percentile interval for a statistic of event-level data, resampling conversations with replacement.

    values_fn(index_array) -> float, given event indices of the resampled conversations."""
    conv = np.asarray(conv)
    ids, inv = np.unique(conv, return_inverse=True)
    members = [np.flatnonzero(inv == k) for k in range(len(ids))]
    rng = np.random.default_rng(seed)
    stats = []
    for _ in range(n_boot):
        pick = rng.integers(0, len(ids), len(ids))
        stats.append(values_fn(np.concatenate([members[k] for k in pick])))
    lo, hi = np.nanquantile(stats, [(1 - level) / 2, 1 - (1 - level) / 2])
    return float(lo), float(hi)
