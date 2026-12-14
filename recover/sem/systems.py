"""Decision systems over a conversation's events. Each returns event-level decisions (V / B / A codes).

Inputs per conversation (a "bundle"): the rendered conversation, the booked plan, k program samples (or extractions
turned into programs), the pre-event tables and the events with their post-event tables. Systems never read the
hidden spec; only the evaluation (labels, repair success) does.

Shared deterministic control: every program-based system abstains on requirement-change events, which are observable
from the event kind and invisible to a compiled program. Without it, any system with abstention rules would win for
free on those events.
"""
import math

import numpy as np

from recover.sem import dsl, errors
from recover.sem.calibrate import A, B, V
from recover.sem.domain import program_from_reqs
from recover.sem.events import REQ_KINDS, TABLE_KINDS

KIND_INDEX = list(TABLE_KINDS) + list(REQ_KINDS)
REQ_RULE = {"id": "req_events", "when": ["or", *[["event_kind", k] for k in REQ_KINDS]]}


def records_program(records, spec_view, abstain=(), unknown=False):
    """Program from extracted records. With `unknown` (B6), a record with unknown strength becomes
    implies(UNKNOWN, constraint) (True stays True, False becomes UNKNOWN), and one with an unknown number has its
    constants replaced by UNKNOWN."""
    recs = []
    for r in records:
        r = dict(r, id=r["source_req"])
        if unknown and (r.get("unknown_strength") or r.get("unknown_value")) and r["strength"] != "firm":
            r["value"] = r["limit"] if r["value"] is None else r["value"]
            r["strength"], r["limit"] = "firm", None
        recs.append(r)
    prog = program_from_reqs(recs, spec_view["parts"], spec_view["travelers"], spec_view["nights"],
                             abstain=[REQ_RULE, *abstain])
    if unknown:
        flags = {r["source_req"]: r for r in records}
        for c in prog["constraints"]:
            rec = flags.get(c["req"])
            if rec and rec.get("unknown_value"):
                c["expr"] = _unknownify(c["expr"])
            if rec and rec.get("unknown_strength"):
                c["expr"] = ["implies", ["unknown"], c["expr"]]
    return dsl.validate(prog)


def _unknownify(expr):
    """Replace constants of a constraint by UNKNOWN (keeps structure and dependencies)."""
    if isinstance(expr, list) and expr and expr[0] == "const":
        return ["unknown"]
    if isinstance(expr, list) and expr and isinstance(expr[0], str) and expr[0] not in ("attr", "booked"):
        return [expr[0], *[_unknownify(a) for a in expr[1:]]]
    return expr


def verdicts(programs, worlds, events, plan):
    """(k, n_events) verdict matrix."""
    return np.array([[dsl.verdict(p, w, e) for w, e in zip(worlds, events)] for p in programs], dtype=int)


def vote_decide(vm, tau_v, tau_b):
    """Symmetric three-way aggregation: V if share of V votes >= tau_v; B if share of B votes >= tau_b; else A."""
    k = vm.shape[0]
    fv, fb = (vm == V).sum(0) / k, (vm == B).sum(0) / k
    return np.where(fv >= tau_v, V, np.where(fb >= tau_b, B, A))


def syntactic_abstain(program, worlds, events):
    """B1 syntactic rule: abstain when an event touches a booked (part, column) the program never reads."""
    reads = set().union(*dsl.dependencies(program).values()) if program["constraints"] else set()
    out = []
    for w, e in zip(worlds, events):
        touched = [(x["part"], x.get("column") or "*") for x in dsl.leaf_events(e)
                   if x.get("part") and dsl._on_booked(x, w["plan"])]
        out.append(any(t not in reads for t in touched))
    return np.array(out)


def b7_abstain_rules(records, conversation):
    """SEED-style prompted abstention, simulated: abstain when an event touches the part of a requirement whose source
    text carries an ambiguity cue."""
    from recover.sem.domain import KINDS
    rules = []
    for r in records:
        f = errors.cue_flags(conversation, r["source_req"])
        part = KINDS[r["kind"]][0]
        if any(f.values()):
            parts = [part] if part else ["flight", "hotel", "dinner"]
            for p in parts:
                rules.append({"id": f"cue_{r['source_req']}_{p}", "when": ["event_touches", p]})
    return rules


def certain_answer(vm):
    """B5: V iff every interpretation says V, B iff every one says B, else A (certain answers / CSS)."""
    return np.where((vm == V).all(0), V, np.where((vm == B).all(0), B, A))


# -- learned post-hoc components ---------------------------------------------------------------------------------

def event_features(bundle, j_events, base_decision, vm=None):
    """Pre-event (conversation, program) + event features for the post-hoc classifiers (B3, B4, B9)."""
    conv = bundle["conversation"]
    text = " ".join(m["text"] for m in conv)
    pre = [len(errors.HEDGE_RE.findall(text)), len(errors.FLEX_RE.findall(text)),
           len(errors.REVISE_RE.findall(text)), sum("pass" in m["text"].lower() for m in conv),
           len(bundle["programs"][0]["constraints"]), len(bundle["spec_view"]["travelers"])]
    kinds = KIND_INDEX
    rows = []
    for idx in j_events:
        e = bundle["events"][idx]
        leaves = dsl.leaf_events(e)
        onehot = [float(any(x["kind"] == k for x in leaves)) for k in kinds]
        booked = float(any(dsl._on_booked(x, bundle["plan"]) for x in leaves if x.get("part")))
        reads = set().union(*dsl.dependencies(bundle["programs"][0]).values()) or set()
        hits = float(any((x.get("part"), x.get("column")) in reads or (x.get("part"), "*") in reads for x in leaves))
        extra = [] if vm is None else [float((vm[:, idx] == V).mean()), float((vm[:, idx] == B).mean())]
        rows.append(pre + onehot + [booked, hits, float(base_decision[idx] == V), len(leaves)] + extra)
    return np.array(rows, dtype=float)


def fit_risk_classifier(X, y):
    """Logistic regression for P(broken | features); returns a predict function. Constant if one class only."""
    from sklearn.linear_model import LogisticRegression
    if len(set(y.tolist())) < 2:
        p = float(1 - y.mean())
        return lambda Z: np.full(len(Z), p)
    clf = LogisticRegression(max_iter=2000, C=1.0)
    clf.fit(X, 1 - y)
    return lambda Z: clf.predict_proba(Z)[:, 1]


def dawid_skene(vm_list, iters=30):
    """Two-class Dawid-Skene over exchangeable program votes (abstentions ignored): returns P(y=1) per event for each
    conversation's matrix, with one shared program accuracy (samples are exchangeable)."""
    acc, prior = 0.8, 0.6
    for _ in range(iters):
        post = []
        for vm in vm_list:
            nv, nb = (vm == V).sum(0), (vm == B).sum(0)
            l1 = math.log(prior) + nv * math.log(acc) + nb * math.log(1 - acc)
            l0 = math.log(1 - prior) + nb * math.log(acc) + nv * math.log(1 - acc)
            post.append(1 / (1 + np.exp(l0 - l1)))
        num = sum(((vm == V) * p + (vm == B) * (1 - p)).sum() for vm, p in zip(vm_list, post))
        den = sum(((vm == V) | (vm == B)).sum() for vm in vm_list)
        acc = float(np.clip(num / max(den, 1), 0.51, 0.999))
        prior = float(np.clip(np.mean(np.concatenate(post)), 0.01, 0.99))
    return post, acc
