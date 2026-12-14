"""SEM DSL: allowlisted interpreter, typing, Kleene semantics, verdicts. No network, no database."""
import inspect
import random

import pytest
from hypothesis import given, settings, strategies as st

from recover.sem import dsl
from recover.sem.calibrate import A, B, V
from recover.sem.dsl import UNKNOWN, DSLError

WORLD = {"plan": {"flight": {"Ana": "F1", "Ben": "F2"}, "hotel": "H1", "dinner": "R1"},
         "tables": {"flights": {"F1": {"id": "F1", "price": 100, "dep": 600, "arr": 700},
                                "F2": {"id": "F2", "price": 150, "dep": 610, "arr": 760}},
                    "hotels": {"H1": {"id": "H1", "price": 200, "room_type": "Private room", "rules": ["pets"],
                                      "min_nights": 1, "max_occ": 2, "rating": 4.0}},
                    "restaurants": {"R1": {"id": "R1", "cuisines": ["Thai", "Pizza"], "cost": 30, "rating": 4.2}}},
         "nights": 2, "travelers": ["Ana", "Ben"]}


def prog(*exprs, abstain=()):
    return dsl.validate({"travelers": ["Ana", "Ben"], "parts": ["flight", "hotel", "dinner"], "nights": 2,
                         "constraints": [{"id": f"c{i}", "req": None, "expr": e} for i, e in enumerate(exprs)],
                         "abstain": list(abstain)})


def test_interpreter_has_no_eval_or_exec():
    src = inspect.getsource(dsl)
    for banned in ("eval(", "exec(", "__import__", "compile("):
        assert banned not in src.replace("evaluate(", "").replace("eval_event(", "")


@pytest.mark.parametrize("bad", [
    ["__import__", ["const", "os"]], ["exec", ["const", "x"]], ["attr", "flight", "price"],     # flight needs traveler
    ["attr", "hotel", "no_such_column"], ["<=", ["const", "a"], ["const", 3]], ["contains", ["const", 3], ["const", 1]],
    ["and", ["const", 1]], "not a list", [], ["const", {"x": 1}]])
def test_rejects_ill_formed(bad):
    with pytest.raises(DSLError):
        prog(bad)


def test_size_and_depth_limits():
    deep = ["const", True]
    for _ in range(dsl.MAX_DEPTH + 2):
        deep = ["not", deep]
    with pytest.raises(DSLError):
        prog(deep)
    with pytest.raises(DSLError):
        prog(*[["const", True]] * (dsl.MAX_CONSTRAINTS + 1))


def test_values_and_verdicts():
    budget = ["<=", ["+", ["attr", "flight", "price", "Ana"], ["/", ["*", ["attr", "hotel", "price"], ["nights"]],
                                                               ["n_travelers"]]], ["const", 300]]
    assert dsl.evaluate(budget, WORLD) is True                     # 100 + 200*2/2 = 300
    assert dsl.verdict(prog(budget), WORLD) == V
    assert dsl.verdict(prog(budget, ["contains", ["attr", "hotel", "rules"], ["const", "smoking"]]), WORLD) == B
    assert dsl.verdict(prog(["<=", ["unknown"], ["const", 1]]), WORLD) == A
    same = ["==", ["attr", "flight", "id", "Ana"], ["attr", "flight", "id", "Ben"]]
    assert dsl.evaluate(same, WORLD) is False


def test_missing_row_is_unknown_and_booked_false():
    w = {**WORLD, "tables": {**WORLD["tables"], "hotels": {}}}
    assert dsl.evaluate(["attr", "hotel", "price"], w) is UNKNOWN
    assert dsl.evaluate(["booked", "hotel"], w) is False
    assert dsl.verdict(prog(["booked", "hotel"], ["<=", ["attr", "hotel", "price"], ["const", 500]]), w) == B


def test_abstain_rule_precedes_constraints():
    p = prog(["const", False], abstain=[{"id": "a", "when": ["event_kind", "hotel_price"]}])
    assert dsl.verdict(p, WORLD, {"kind": "hotel_price", "part": "hotel", "row": "H1", "column": "price"}) == A
    assert dsl.verdict(p, WORLD, {"kind": "flight_price", "part": "flight", "row": "F1", "column": "price"}) == B
    touch = prog(["const", True], abstain=[{"id": "t", "when": ["event_touches", "hotel", "price"]}])
    assert dsl.verdict(touch, WORLD, {"kind": "hotel_price", "part": "hotel", "row": "H9", "column": "price"}) == V
    assert dsl.verdict(touch, WORLD, {"kind": "hotel_price", "part": "hotel", "row": "H1", "column": "price"}) == A


def test_dependencies():
    p = prog(["<=", ["attr", "hotel", "price"], ["const", 1]], ["booked", "dinner"])
    assert dsl.dependencies(p) == {"c0": {("hotel", "price")}, "c1": {("dinner", "*")}}


# -- property tests --------------------------------------------------------------------------------------------------

NUM_LEAVES = [["const", 1], ["const", 250.5], ["attr", "hotel", "price"], ["attr", "flight", "price", "Ana"],
              ["attr", "dinner", "cost"], ["nights"], ["n_travelers"], ["unknown"], ["time", "18:00"]]


def num_expr(depth):
    if depth == 0:
        return st.sampled_from(NUM_LEAVES)
    return st.one_of(st.sampled_from(NUM_LEAVES),
                     st.tuples(st.sampled_from(["+", "-", "*", "/", "min", "max"]), num_expr(depth - 1),
                               num_expr(depth - 1)).map(list))


def bool_expr(depth):
    cmp = st.tuples(st.sampled_from(["<=", "<", ">=", ">", "==", "!="]), num_expr(2), num_expr(2)).map(list)
    leaf = st.one_of(cmp, st.just(["booked", "hotel"]), st.just(["contains", ["attr", "dinner", "cuisines"],
                                                                      ["const", "Thai"]]))
    if depth == 0:
        return leaf
    return st.one_of(leaf, st.tuples(st.sampled_from(["and", "or"]), bool_expr(depth - 1),
                                     bool_expr(depth - 1)).map(list),
                     bool_expr(depth - 1).map(lambda e: ["not", e]))


@settings(max_examples=300, deadline=None)
@given(bool_expr(3))
def test_interpreter_is_total_on_valid_programs(expr):
    p = prog(expr)
    assert dsl.evaluate(expr, WORLD) in (True, False, UNKNOWN)
    assert dsl.verdict(p, WORLD) in (V, B, A)


def _complete(expr, rng):
    if isinstance(expr, list) and expr == ["unknown"]:
        return ["const", rng.choice([0, 1, 2, 150, 300, 1e6])]
    if isinstance(expr, list) and expr and isinstance(expr[0], str) and expr[0] not in ("attr", "booked", "const",
                                                                                          "time"):
        return [expr[0], *[_complete(a, rng) for a in expr[1:]]]
    return expr


@settings(max_examples=300, deadline=None)
@given(bool_expr(3), st.integers(0, 10 ** 6))
def test_kleene_soundness(expr, seed):
    """A definite value with UNKNOWN leaves equals the value under every completion of those leaves."""
    prog(expr)
    v = dsl.evaluate(expr, WORLD)
    if v is UNKNOWN:
        return
    rng = random.Random(seed)
    for _ in range(5):
        assert dsl.evaluate(_complete(expr, rng), WORLD) == v
