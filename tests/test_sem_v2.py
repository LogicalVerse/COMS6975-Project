"""SEM dataset v2, training and evaluation pipeline: CPU-only checks (no MLX, no downloads, no API calls)."""
import json
import random

import pytest

from recover.sem import catalog, dataset, domain, domain_v2, dsl, errors, evaluate, train
from recover.sem.calibrate import A

CUISINES = ["Thai", "Pizza", "Indian", "Seafood", "Mexican", "Cafe", "Bakery", "Chinese"]


def fake_task(i, side="train"):
    rng = random.Random(i)
    flights = [{"id": f"F{i}{k:02d}", "price": rng.randint(60, 400), "dep": d, "arr": d + rng.randint(60, 240)}
               for k, d in enumerate(rng.sample(range(300, 1100, 20), 8))]
    hotels = [{"id": f"H{k + 1:02d}", "name": f"h{k}", "price": rng.randint(60, 600),
               "room_type": rng.choice(catalog.ROOM_TYPES[:2]),
               "rules": sorted(rng.sample(catalog.RULE_WORDS, rng.randint(0, 2))), "min_nights": rng.choice([1, 2]),
               "max_occ": rng.choice([2, 3, 4]), "rating": float(rng.randint(1, 5))} for k in range(8)]
    rests = [{"id": f"R{k + 1:02d}", "name": f"r{k}", "cuisines": sorted(rng.sample(CUISINES, 3)),
              "cost": rng.randint(10, 80), "rating": round(rng.uniform(2.5, 4.9), 1)} for k in range(12)]
    return {"task_id": f"fake-{i}", "route": f"A{i}->B{i}", "side": side, "flights": flights, "hotels": hotels,
            "restaurants": rests}


@pytest.fixture(scope="module")
def examples():
    out = []
    for i in range(80):
        t = fake_task(i)
        spec = domain_v2.generate(t, i, "A", "train")
        if spec is None:
            continue
        tables = catalog.tables_of(t)
        ex = dataset._example("dev", t, spec, tables,
                              dataset._events(spec, tables, ("reward", "sel", "eval"), False, spec["conv_id"]))
        ex["tables"] = tables
        out.append(ex)
    assert len(out) >= 60
    return out


def test_generation_is_deterministic():
    t = fake_task(3)
    a, b = domain_v2.generate(t, 7, "A", "train"), domain_v2.generate(t, 7, "A", "train")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)


def test_kind_controls():
    for i in range(30):
        t = fake_task(100 + i, "final")
        for kinds, check in (("train", lambda ks: not ks & (domain.HELDOUT_KINDS | domain.NEW_ATTR_KINDS)),
                             ("heldout_kind", lambda ks: bool(ks & domain.HELDOUT_KINDS)),
                             ("new_attr", lambda ks: bool(ks & domain.NEW_ATTR_KINDS))):
            s = domain_v2.generate(t, i, "A", kinds)
            if s is not None:
                assert check({q["kind"] for q in s["reqs"]}), kinds


def test_phrase_families_are_disjoint():
    for kind in domain_v2.SUBJ["A"]:
        assert not set(domain_v2.SUBJ["A"][kind]) & set(domain_v2.SUBJ["B"][kind])
    for k in domain_v2.FRAMES["A"]:
        assert not set(domain_v2.FRAMES["A"][k]) & set(domain_v2.FRAMES["B"][k])


def test_ambiguity_is_not_marked_by_one_phrase(examples):
    """The frozen v1 hedge regex must not catch every undetermined statement (else regex baselines win by design)."""
    caught = total = 0
    for ex in examples:
        for q in ex["spec"]["reqs"]:
            if q.get("undetermined"):
                total += 1
                text = " ".join(m["text"] for m in ex["conversation"] if m["about"] == q["id"])
                caught += bool(errors.HEDGE_RE.search(text))
    assert total >= 10 and caught < total


def test_abstain_target_semantics(examples):
    for ex in examples:
        und = [q for q in ex["spec"]["reqs"] if q.get("undetermined")]
        prog = dsl.validate(ex["abstain_program"])
        assert not {c["req"] for c in prog["constraints"]} & {q["id"] for q in und}
        for q in und:
            part = domain.KINDS[q["kind"]][0]
            if part:
                plan = ex["spec"]["plan"]
                row = plan[part] if part != "flight" else next(iter((plan["flight"] or {}).values()))
                ev = {"kind": "x", "part": part, "row": row, "column": None}
                w = {"plan": plan, "tables": ex["tables"], "nights": ex["spec"]["nights"],
                     "travelers": ex["spec"]["travelers"]}
                assert dsl.verdict(prog, w, ev) == A


def test_prompt_target_roundtrip(examples):
    for ex in examples[:30]:
        for key in ("gold_program", "abstain_program"):
            text = train.target_text(ex[key])
            prog, dropped = train.parse(text, ex)
            assert prog is not None and dropped == 0
            assert [c["expr"] for c in prog["constraints"]] == [c["expr"] for c in ex[key]["constraints"]]
        assert "Program:" in train.compact_prompt(ex) and "Catalog:" in train.compact_prompt(ex)


def test_parser_drops_invalid_and_rejects_empty(examples):
    ex = examples[0]
    good = ["<=", ["attr", "hotel", "price"], ["const", 100]]
    text = json.dumps({"constraints": [good, ["__import__", "os"], ["attr", "flight", "price"]],
                       "abstain": [["event_kind", "hotel_price"], ["bogus"]]})
    prog, dropped = train.parse(text, ex)
    assert prog is not None and dropped == 3 and len(prog["constraints"]) == 1
    assert train.parse('{"constraints": []}', ex)[0] is None
    assert train.parse("no json here", ex)[0] is None


def test_reward_prefers_the_oracle_over_always_retrieve(examples):
    better = 0
    for ex in examples[:25]:
        oracle = train.parse(train.target_text(ex["abstain_program"]), ex)[0]
        c, fa = train.program_cost(ex, oracle, "reward")
        base, _ = train.program_cost(ex, None, "reward")
        assert fa == 0.0
        better += c < base
    assert better >= 20


def test_calendar_world_replays_busy_rows():
    tables = {"meetings": {"S1": {"id": "S1", "day": "Monday", "start": 600, "end": 630}}, "busy": {}}
    ex = {"domain": "calendar", "spec": {"plan": {"meeting": "S1"}, "nights": 1, "travelers": ["Ana"]}}
    ev = {"kind": "busy_add", "part": "busy", "row": "E1", "column": None,
          "row_data": {"id": "E1", "person": "Ana", "day": "Monday", "start": 600, "end": 630}}
    w = dataset.world_after(ex, tables, ev)
    assert "E1" in w["tables"]["busy"] and "E1" not in tables["busy"]
    assert dsl.evaluate(["no_overlap", "busy", "person", "Ana"], w) is False


def test_scoring_path_with_reference_programs(examples):
    """evaluate._stack/_metrics on programs equal to the abstain oracle: certified-style metrics are well formed."""
    exs = []
    for ex in examples[:20]:
        ex = dict(ex)
        oracle = train.parse(train.target_text(ex["abstain_program"]), ex)[0]
        ex["programs"] = [oracle, oracle, oracle]
        exs.append(ex)
    dec, reps, y, cids, X = evaluate._stack(exs)
    assert set(dec) >= {"single", "majority", "unanimity", "syntactic", "always_A", "ref_gold", "random"}
    m, conv_cost = evaluate._metrics(dec["single"], y, reps["single"], cids)
    base, _ = evaluate._metrics(dec["always_A"], y, reps["always_A"], cids)
    assert m["FA"] in (None, 0.0) and m["cost_c0_per_event"] < base["cost_c0_per_event"]
    assert len(conv_cost) == len(exs)


BUILT = dataset.config.ROOT / "data" / "sem" / "dataset_v2"     # the real build (conftest isolates DATA_DIR)


def _rows(split):
    return [json.loads(line) for line in (BUILT / f"{split}.jsonl").read_text().splitlines() if line.strip()]


@pytest.mark.skipif(not (BUILT / "train.jsonl").exists(), reason="dataset v2 not built locally")
def test_built_splits_are_route_disjoint():
    routes = {s: {r["task_id"] for r in _rows(s)} for s in
              ("train", "dev", "calib", "test_id", "ood_route", "ood_lang", "ood_kind", "ood_attr", "ood_event")}
    assert not routes["train"] & routes["dev"] and not routes["train"] & routes["calib"]
    assert routes["calib"] == routes["test_id"]                    # one ID pool: fresh conversations
    ood = set().union(*(routes[s] for s in routes if s.startswith("ood_")))
    assert not ood & (routes["train"] | routes["dev"] | routes["calib"])
    ids = {s: {r["id"] for r in _rows(s)} for s in ("calib", "test_id")}
    assert not ids["calib"] & ids["test_id"]
    for ex in _rows("train")[:50]:
        assert "eval" not in ex["events"]                           # reward events never mix with scoring sets
