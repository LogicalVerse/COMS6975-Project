import numpy as np

from recover.data import travelplanner as tp
from recover.eval.metrics import two_way_bootstrap_diff
from recover.learn.acquisition import Simulator
from recover.memory.encoder import _parse, normalize
from test_learning import synthetic_bank


def test_final_split_is_disjoint_from_burned_and_train():
    tasks = tp.load_tasks()
    first = tp.make_splits(tasks, n_per_split=80)
    s = tp.make_splits(tasks, n_per_split=80, n_final=69)
    assert [t.task_id for t in first["heldout"]] == [t.task_id for t in s["heldout"]]   # first pass unchanged
    assert len(s["final"]) == 69
    routes = {k: {t.route for t in v} for k, v in s.items()}
    assert not routes["final"] & routes["heldout"] and not routes["final"] & routes["train"]


def test_parser_repairs_bare_ids_and_reports_failure():
    text = '{"records":[{"subject":"Jo","speaker":"Jo","kind":"budget","value":560,"strength":"strict","limit":null,"source_event_ids":[e7,e8]}]}'
    assert _parse(text)[0]["source_event_ids"] == ["e7", "e8"]
    assert _parse("not json") is None


def _rec(**kw):
    base = {"subject": "Ana", "speaker": "Ana", "kind": "budget", "value": "300", "strength": "strict",
            "limit_value": None, "source_event_ids": ["e1"]}
    return {**base, **kw}


def test_normalize_subject_strength_and_swap():
    events = [{"event_id": "e1", "speaker": "Bo", "text": "My budget is $300."},
              {"event_id": "e2", "speaker": "Bo", "text": "Ana asked me to pass this on: she must land by 09:00."}]
    assert normalize([_rec()], events)[0]["subject"] == "Bo"                         # first person -> speaker
    relayed = normalize([_rec(source_event_ids=["e2"], kind="arrival_deadline", value="09:00", strength="mandatory")], events)[0]
    assert relayed["subject"] == "Ana" and relayed["speaker"] == "Bo"                # named -> relayed requirement stays
    swapped = normalize([_rec(kind="arrival_deadline", value="22:00", limit_value="19:00")], [])[0]
    assert (swapped["value"], swapped["limit_value"], swapped["strength"]) == ("19:00", "22:00", "flexible")
    assert normalize([_rec(kind="arrival_deadline", value="2022-03-23")], []) == []  # dates are not deadlines


def test_overhead_is_charged_to_the_budget():
    bank = synthetic_bank()
    free = Simulator(bank, "uncertainty", 1, cpu_usd_per_hour=0.0)
    charged = Simulator(bank, "uncertainty", 1, cpu_usd_per_hour=3600.0 * 1000)   # absurdly expensive CPU
    budget = 0.3 * free.total_cost
    assert len(charged.run_until(budget)) < len(free.run_until(budget))


def test_two_way_interval_includes_seed_noise():
    rng = np.random.RandomState(0)
    tasks = [i // 2 for i in range(100)]
    a = rng.normal(0, 0.05, (5, 100))
    quiet = two_way_bootstrap_diff(tasks, a, np.zeros((5, 100)), n_boot=500)
    noisy_seed = a + rng.normal(0, 1.0, (5, 1))
    loud = two_way_bootstrap_diff(tasks, noisy_seed, np.zeros((5, 100)), n_boot=500)
    assert loud["hi"] - loud["lo"] > 3 * (quiet["hi"] - quiet["lo"])


def test_memory_requirements_use_hard_limits_and_apply_updates():
    from types import SimpleNamespace
    from recover.runtime.actions import memory_requirements
    records = [
        {"subject": "Noah", "kind": "budget", "value": "310", "limit_value": "460", "strength": "flexible"},
        {"subject": "Noah", "kind": "arrival_deadline", "value": "09:00", "limit_value": None, "strength": "mandatory"},
        {"subject": "Ines", "kind": "budget", "value": "560", "limit_value": None, "strength": "strict"},
        {"subject": "Ines", "kind": "companion", "value": "Noah", "limit_value": None, "strength": "prefer"},
    ]
    req = memory_requirements(["Noah", "Ines"], records, SimpleNamespace(requirement=None))
    assert req["Noah"] == {"max_price": 460, "latest_arrival": "09:00", "same_flight_as": None}   # stretch limit is the hard one
    assert req["Ines"] == {"max_price": 560, "latest_arrival": None, "same_flight_as": None}      # prefer is not must
    records[3]["strength"] = "must"
    update = SimpleNamespace(requirement={"traveler": "Noah", "deadline": "08:00"})
    req = memory_requirements(["Noah", "Ines"], records, update)
    assert req["Ines"]["same_flight_as"] == "Noah" and req["Noah"]["latest_arrival"] == "08:00"


def test_database_tasks_exclude_used_routes_and_pick_one_day(tmp_path):
    rows = ["Flight Number,Price,DepTime,ArrTime,ActualElapsedTime,FlightDate,OriginCityName,DestCityName,Distance"]
    for day in ("2022-03-01", "2022-03-02"):
        for i in range(5):
            rows.append(f"F{day[-1]}{i},{100 + i},0{i + 1}:00,0{i + 2}:00,1 hours,{day},Reno,Boise,400.0")
    rows += [f"G{i},100,06:00,07:00,1 hours,2022-03-01,Reno,Tulsa,900.0" for i in range(5)]    # excluded route
    rows += [f"H{i},100,23:00,01:00,2 hours,2022-03-01,Reno,Omaha,900.0" for i in range(5)]    # overnight only
    path = tmp_path / "flights.csv"
    path.write_text("\n".join(rows))
    tasks = tp.load_database_tasks(path, exclude_routes={"Reno->Tulsa"})
    assert [t.route for t in tasks] == ["Reno->Boise"] and len(tasks[0].flights) == 5
    assert tasks == tp.load_database_tasks(path, exclude_routes={"Reno->Tulsa"})   # deterministic
    assert isinstance(tasks[0].flights[0]["Price"], int)
