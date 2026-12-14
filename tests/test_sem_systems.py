"""SEM decision systems, error model and cost model."""
import numpy as np

from recover.sem import costmodel, dsl, errors, systems
from recover.sem.calibrate import A, B, V

VIEW = {"parts": ["hotel"], "travelers": ["Ana", "Ben"], "nights": 2}
WORLD = {"plan": {"flight": None, "hotel": "H1", "dinner": None},
         "tables": {"flights": {}, "restaurants": {},
                    "hotels": {"H1": {"id": "H1", "price": 300, "room_type": "Private room", "rules": [],
                                      "min_nights": 1, "max_occ": 2, "rating": 4.0}}},
         "nights": 2, "travelers": ["Ana", "Ben"]}
CONV = [{"id": "m1", "session": 1, "speaker": "Ana", "text": "I'd rather keep the place under $250 a night.",
         "about": "q1"},
        {"id": "m2", "session": 1, "speaker": "Ben", "text": "Ideally under $200, but $350 would still work.",
         "about": "q2"}]


def rec(i, kind="night_price_max", strength="firm", value=250, limit=None):
    return {"id": i, "source_req": i, "kind": kind, "who": "Ana", "strength": strength, "value": value,
            "limit": limit, "scope": None, "relayed_by": None, "revised_from": None}


def test_three_way_vote_is_symmetric_and_exclusive():
    vm = np.array([[V, B, A, V], [V, B, B, B], [V, B, A, B]])
    assert list(systems.vote_decide(vm, 0.6, 0.6)) == [V, B, A, B]
    assert list(systems.vote_decide(vm, 1.0, 1.0)) == [V, B, A, A]
    assert list(systems.certain_answer(vm)) == [V, B, A, A]


def test_requirement_events_abstain_for_program_systems():
    p = systems.records_program([rec("q1")], VIEW)
    ev = {"kind": "req_budget", "part": None, "change": {"who": "Ana", "kind": "total_budget", "value": 1}}
    assert dsl.verdict(p, WORLD, ev) == A


def test_unknown_strength_is_implication():
    flags = errors.unknown_fields([rec("q1", value=250)], CONV)            # hedged: strength unknown
    p = systems.records_program(flags, VIEW, unknown=True)
    assert dsl.verdict(p, WORLD) == A                                      # 300 > 250 would break only if firm
    ok = dict(WORLD, tables={**WORLD["tables"], "hotels": {"H1": {**WORLD["tables"]["hotels"]["H1"], "price": 100}}})
    assert dsl.verdict(p, ok) == V                                         # satisfied either way


def test_unknown_value_from_flexible_cue():
    flags = errors.unknown_fields([rec("q2", strength="flexible", value=200, limit=350)], CONV)
    p = systems.records_program(flags, VIEW, unknown=True)
    assert dsl.verdict(p, WORLD) == A


def test_b5_interpretations_cover_cued_alternatives():
    interp = errors.interpretations([rec("q1"), rec("q2", strength="flexible", value=200, limit=350)], CONV)
    assert len(interp) == 4
    vm = systems.verdicts([systems.records_program(r, VIEW) for r in interp], [WORLD], [None], None)
    assert systems.certain_answer(vm)[0] == A


def test_syntactic_abstention_on_unread_touched_column():
    p = systems.records_program([rec("q1")], VIEW)
    ev_read = {"kind": "hotel_price", "part": "hotel", "row": "H1", "column": "price", "new": 1}
    ev_unread = {"kind": "hotel_rating_change", "part": "hotel", "row": "H1", "column": "rating", "new": 1}
    assert list(systems.syntactic_abstain(p, [WORLD, WORLD], [ev_read, ev_unread])) == [False, True]


def test_error_model_split_and_b2_view():
    spec = {"conv_id": "c", "travelers": ["Ana", "Ben"],
            "reqs": [dict(rec("q1"), hedged=False), dict(rec("q2", kind="room_type", value="Private room"),
                                                          hedged=False)]}
    clean = errors.extract(spec, k=3, eps_in=0, eps_out=0)
    assert all(len(x) == 2 and all(r["error"] is None for r in x) for x in clean)
    noisy = errors.extract(spec, k=50, eps_in=0, eps_out=1.0, rho=0.0, seed=1)
    assert any(len(x) < 2 for x in noisy)                                  # drops occur
    keep, other = errors.b2_view(clean[0])
    assert other and all(r["kind"] in errors.B2_VOCAB for r in keep)


def test_costs_and_break_even():
    p = costmodel.priors()
    none, ok_same, ok_new, bad = ((costmodel.REPAIR_NONE, 0), (costmodel.REPAIR_VALID, 0),
                                  (costmodel.REPAIR_VALID, 1), (costmodel.REPAIR_INVALID, 1))
    assert costmodel.event_cost(V, 1, none, p, "fail_on_broken")[3] == 0
    assert costmodel.event_cost(V, 0, none, p, "fail_on_broken")[3] > 0
    assert costmodel.event_cost(B, 0, ok_new, p, "fail_on_broken")[:3] == (0.0, 0, 1.0)  # zero-call repair
    assert costmodel.event_cost(B, 1, ok_new, p, "fail_on_broken", churn_usd=0.01)[3] == 0.01
    assert costmodel.event_cost(B, 1, ok_same, p, "fail_on_broken", churn_usd=0.01)[3] == 0.0
    # a returned but invalid plan is used without any LLM call: a silent failure, not an escalation
    usd, calls, succ, total = costmodel.event_cost(B, 0, bad, p, "fail_on_broken")
    assert (usd, calls, succ) == (0.0, 0, 0.0) and total == 4 * p["c0"]
    # no plan returned: the system knows and escalates to revise
    assert costmodel.event_cost(B, 0, none, p, "fail_on_broken")[1] == 1
    base = {"per_event_total_usd": 0.002, "compile_usd": 0.0}
    sys_ = {"per_event_total_usd": 0.001, "compile_usd": 0.0025}
    assert costmodel.break_even(sys_, base) == 3
    assert costmodel.break_even({"per_event_total_usd": 0.003, "compile_usd": 0.0}, base) is None
