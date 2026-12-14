"""SEM calibration: validity of the conversation-level tests (simulated), linearization, zero-accept rule."""
import numpy as np

from recover.sem import calibrate as cal
from recover.sem.calibrate import A, B, V


def test_linearization_matches_ratio():
    rng = np.random.default_rng(0)
    for _ in range(200):
        n = rng.integers(1, 21, 50)
        x = np.minimum(rng.binomial(n, 0.1), n)
        delta = 0.05
        assert (x.sum() / n.sum() <= delta) == ((x - delta * n).mean() <= 0)


def test_counts():
    conv = np.array([0, 0, 0, 1, 1])
    d = np.array([V, V, B, V, A])
    y = np.array([1, 0, 1, 0, 0])
    ids, c, m = cal.conversation_counts(conv, d, y)
    assert list(c["N"]) == [2, 1] and list(c["X"]) == [1, 1] and list(c["B"]) == [1, 2]
    assert list(c["K"]) == [1, 0] and list(c["Y"]) == [1, 0] and list(m) == [3, 2]


def _null_rate(method, delta=0.05, m=10, n=150, reps=1500, seed=1):
    """Rejection rate when the pooled false-approval rate sits at delta (boundary null), with clustering."""
    rng = np.random.default_rng(seed)
    q = rng.beta(0.5, 0.5 * (1 - delta) / delta, (reps, n))          # per-conversation error rate, mean delta
    nn = rng.binomial(m, 0.6, (reps, n))
    x = rng.binomial(nn, q)
    return float((cal.p_ratio(x, nn, delta, m, method) <= 0.05).mean())


def test_betting_and_hb_are_valid_under_the_null():
    for method in ("betting", "hb"):
        assert _null_rate(method) <= 0.05 + 3 * np.sqrt(0.05 * 0.95 / 1500)


def test_subsample_is_valid_for_its_estimand():
    rng = np.random.default_rng(2)
    reps, n, m, delta = 2000, 150, 10, 0.05
    nn = rng.binomial(m, 0.6, (reps, n)) + 1
    x = rng.binomial(nn, delta)                                        # conversation-averaged rate = delta
    rate = float((cal.p_subsample(x, nn, delta) <= 0.05).mean())
    assert rate <= 0.05 + 3 * np.sqrt(0.05 * 0.95 / reps)


def test_power_with_no_errors():
    rng = np.random.default_rng(3)
    nn = rng.binomial(20, 0.6, 400)
    assert cal.p_ratio(np.zeros(400), nn, 0.05, 20, "betting") <= 0.05


def test_zero_accept_rule_and_fixed_sequence():
    c = {k: np.zeros(100) for k in ("N", "X", "B", "K", "Y")}
    assert cal.threshold_pvalue(c, 10, 0.05, 0.05, n_min=1) == 1.0
    assert cal.fixed_sequence([0.01, 0.02, 0.2, 0.01]) == 2
    conv = np.repeat(np.arange(50), 10)
    y = np.ones(500, int)
    prefix, ps = cal.certify([0], lambda _: np.full(500, A), conv, y, 10, 0.05, 0.05, n_min=5)
    assert prefix == [] and ps == [1.0]


def test_cluster_bootstrap_interval_contains_estimate():
    rng = np.random.default_rng(4)
    conv = np.repeat(np.arange(80), 5)
    vals = rng.random(400)
    lo, hi = cal.cluster_bootstrap(conv, lambda idx: float(vals[idx].mean()), n_boot=300)
    assert lo <= vals.mean() <= hi
