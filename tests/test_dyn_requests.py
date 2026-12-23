"""Pass 6: requests, the independent hidden checker and oracle, and the agent-visible catalog tools (offline, $0)."""
import csv
import json

import pytest

from recover.dyn import catalog as C
from recover.dyn import requests as Q
from recover.dyn import tools as T
from recover.dyn import world as W

FLIGHTS = [
    {"id": "F01", "Flight Number": "F1", "Price": "100", "DepTime": "08:00", "ArrTime": "10:00",
     "ActualElapsedTime": "2 hours 0 minutes", "FlightDate": "2022-03-01", "OriginCityName": "A", "DestCityName": "B",
     "Distance": "500.0"},
    {"id": "F02", "Flight Number": "F2", "Price": "80", "DepTime": "06:00", "ArrTime": "08:30",
     "ActualElapsedTime": "2 hours 30 minutes", "FlightDate": "2022-03-01", "OriginCityName": "A", "DestCityName": "B",
     "Distance": "500.0"},
    {"id": "F03", "Flight Number": "F3", "Price": "150", "DepTime": "12:00", "ArrTime": "13:00",
     "ActualElapsedTime": "1 hours 0 minutes", "FlightDate": "2022-03-01", "OriginCityName": "A", "DestCityName": "B",
     "Distance": "500.0"},
]
HOTELS = [
    {"id": "H01", "NAME": "Cheap bunk", "room type": "Shared room", "price": "100.0", "minimum nights": "1.0",
     "review rate number": "3.0", "house_rules": "No pets", "maximum occupancy": "2", "city": "B"},
    {"id": "H02", "NAME": "Whole flat", "room type": "Entire home/apt", "price": "200.0", "minimum nights": "1.0",
     "review rate number": "5.0", "house_rules": "No smoking & No parties", "maximum occupancy": "3", "city": "B"},
    {"id": "H03", "NAME": "Spare room", "room type": "Private room", "price": "150.0", "minimum nights": "2.0",
     "review rate number": "4.0", "house_rules": "", "maximum occupancy": "2", "city": "B"},
]
RESTAURANTS = [
    {"id": "R01", "Name": "Quick Bite", "City": "B", "Cuisines": "Fast Food, Pizza", "Average Cost": "20",
     "Aggregate Rating": "3.5"},
    {"id": "R02", "Name": "Trattoria", "City": "B", "Cuisines": "Italian, Cafe", "Average Cost": "40",
     "Aggregate Rating": "4.6"},
]
ATTRACTIONS = [{"id": "A01", "Name": "City Museum", "City": "B"}, {"id": "A02", "Name": "Rose Garden", "City": "B"},
               {"id": "A03", "Name": "Lake Park", "City": "B"}]
DRIVE = [{"id": "D01", "origin": "A", "destination": "B", "cost": "", "duration": "2 hours 16 mins", "distance": "248 km"}]
ROWS = {"flights": FLIGHTS, "accommodations": HOTELS, "restaurants": RESTAURANTS, "attractions": ATTRACTIONS,
        "googleDistanceMatrix": DRIVE}


def lim(part, attribute, op, value):
    return {"part": part, "attribute": attribute, "op": op, "value": value}


def request(parts, a_limits=(), a_max=None, b_max=1000):
    return {"request_id": "t", "nights": 2, "names": ["Ana", "Ben"], "parts": dict(parts), "tables": {},
            "travelers": [{"name": "Ana", "max_total": a_max, "limits": list(a_limits)},
                          {"name": "Ben", "max_total": b_max, "limits": []}]}


# -- raw-column semantics ----------------------------------------------------------------------------------------------

def test_ok_semantics():
    assert Q.ok(lim("hotel", "house_rules", "excludes", "pets"), HOTELS[2])
    assert not Q.ok(lim("hotel", "house_rules", "excludes", "pets"), HOTELS[0])
    assert not Q.ok(lim("hotel", "house_rules", "excludes", "smoking"), HOTELS[1])
    assert Q.ok(lim("hotel", "room_type", "one_of", ["Entire home/apt", "Private room"]), HOTELS[2])
    assert not Q.ok(lim("hotel", "room_type", "one_of", ["Entire home/apt", "Private room"]), HOTELS[0])
    assert Q.ok(lim("hotel", "room_type", "equals", "entire home/apt"), HOTELS[1])
    assert Q.ok(lim("dinner", "cuisines", "includes", "Cafe"), RESTAURANTS[1])
    assert not Q.ok(lim("dinner", "cuisines", "excludes", "pizza"), RESTAURANTS[0])
    assert Q.ok(lim("flight", "arrival_time", "at_most", "10:00"), FLIGHTS[0])
    assert not Q.ok(lim("flight", "departure_time", "at_least", "07:00"), FLIGHTS[1])
    assert Q.ok(lim("flight", "duration", "at_most", 120), FLIGHTS[0])
    assert not Q.ok(lim("flight", "duration", "at_most", 120), FLIGHTS[1])
    assert Q.ok(lim("drive", "duration", "at_most", 180), DRIVE[0])
    assert Q._mins("1 day 2 hours") == 1560
    assert Q.ok(lim("attraction", "name", "contains", "museum"), ATTRACTIONS[0])


# -- oracle and checker ------------------------------------------------------------------------------------------------

def test_oracle_cheapest_valid():
    r = request({"flight": 1, "hotel": 1}, [lim("flight", "arrival_time", "at_most", "12:00"),
                                            lim("hotel", "house_rules", "excludes", "pets")])
    best = Q.oracle(r["parts"], r["travelers"], ROWS)
    assert best["plan"] == {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H03"}
    assert best["group_total"] == pytest.approx(80 * 2 + 150 * 2)
    assert Q.check(r, best["plan"], ROWS)["success"]


def test_oracle_budget_and_counts():
    r = request({"hotel": 1, "attraction": 2}, [lim("attraction", "name", "contains", "a")], a_max=100)
    best = Q.oracle(r["parts"], r["travelers"], ROWS)
    assert best["plan"] == {"hotel": "H01", "attraction": ["A02", "A03"]}
    r2 = request({"hotel": 1}, [lim("hotel", "rating", "at_least", 5)], a_max=150)
    assert Q.oracle(r2["parts"], r2["travelers"], ROWS) is None     # H02 costs 200 a head for 2 nights


@pytest.mark.parametrize("plan,why", [
    ({"hotel": "H03"}, "underbooked"),
    ({"hotel": "H03", "dinner": "R01", "drive": "D01"}, "overbooked"),
    ({"hotel": "H01", "dinner": "R01"}, "pets"),
    ({"hotel": "H09", "dinner": "R01"}, "missing row"),
    ({"stay": ["H03"], "eat": {"Ana": "R01"}}, None),                # any part names; ids decide
    ({"hotel": "H03", "dinner": ["R01", "R02"]}, "count"),
])
def test_check_shapes(plan, why):
    r = request({"hotel": 1, "dinner": 1}, [lim("hotel", "house_rules", "excludes", "pets")])
    res = Q.check(r, plan, ROWS)
    assert res["success"] is (why is None)
    if why == "overbooked":
        assert res["overbooked"]
    if why == "underbooked":
        assert res["underbooked"]


def test_check_flights_per_traveler():
    r = request({"flight": 1}, [lim("flight", "departure_time", "at_least", "07:00")])
    assert Q.check(r, {"flight": {"Ana": "F01", "Ben": "F02"}}, ROWS)["success"]
    assert not Q.check(r, {"flight": {"Ana": "F02", "Ben": "F01"}}, ROWS)["success"]     # Ana's own limit
    assert Q.check(r, {"flight": "F01"}, ROWS)["success"]                                 # one flight for both
    assert not Q.check(r, {"flight": ["F01", "F02"]}, ROWS)["success"]                    # who takes which?
    assert not Q.check(r, {"flight": {"Ana": "F01"}}, ROWS)["success"]                    # Ben has none


def test_check_budget():
    r = request({"flight": 1, "hotel": 1}, a_max=230)                                    # 80 + 150 * 2 nights / 2
    assert Q.check(r, {"flight": "F02", "hotel": "H03"}, ROWS)["success"]
    r = request({"flight": 1, "hotel": 1}, a_max=229)
    assert not Q.check(r, {"flight": "F02", "hotel": "H03"}, ROWS)["success"]


def _ctx(catalog):
    return {"catalog": catalog, "names": ["Ana", "Ben"], "nights": 2,
            "rows": {p: ROWS[Q.TABLE_OF[p]] for p in Q.TABLE_OF}}


def _tool_verdict(r, plan, catalog):
    reqs = T.norm_requirements(catalog, {t["name"]: {"max_total": t["max_total"], "limits": t["limits"]}
                                         for t in r["travelers"]}, r["names"])
    return all(ok for _, _, ok in T.evaluate(_ctx(catalog), r["parts"], T.norm_plan(catalog, plan, r["names"]), reqs))


@pytest.mark.parametrize("plan", [
    {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H03", "dinner": "R02"},
    {"flight": {"Ana": "F01", "Ben": "F02"}, "hotel": "H03", "dinner": "R02"},
    {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H01", "dinner": "R02"},
    {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H03", "dinner": "R01"},
    {"flight": {"Ana": "F03", "Ben": "F02"}, "hotel": "H02", "dinner": "R02"},
    {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H03"},
    {"flight": {"Ana": "F02", "Ben": "F02"}, "hotel": "H03", "dinner": "R02", "attraction": ["A01", "A02"]},
])
def test_checker_agrees_with_catalog_tools(plan):
    """The independent checker and tools.evaluate (reference catalog) give the same verdict."""
    r = request({"flight": 1, "hotel": 1, "dinner": 1},
                [lim("flight", "arrival_time", "at_most", "12:00"), lim("hotel", "house_rules", "excludes", "pets"),
                 lim("dinner", "cuisines", "excludes", "Pizza")], a_max=330)
    assert Q.check(r, plan, ROWS)["success"] == _tool_verdict(r, plan, C.reference())


def test_tools_options_match_oracle():
    ref = C.reference()
    r = request({"flight": 1, "hotel": 1, "dinner": 1, "attraction": 2},
                [lim("hotel", "room_type", "one_of", ["Entire home/apt", "Private room"]),
                 lim("attraction", "name", "contains", "a")], a_max=400)
    reqs = T.norm_requirements(ref, {t["name"]: {"max_total": t["max_total"], "limits": t["limits"]}
                                     for t in r["travelers"]}, r["names"])
    opts = T.options(_ctx(ref), r["parts"], reqs)
    best = Q.oracle(r["parts"], r["travelers"], ROWS)
    assert opts[0]["group_total"] == pytest.approx(best["group_total"])
    assert Q.check(r, opts[0]["booking"], ROWS)["success"]


def _write_context(tmp_path, catalog):
    tables = {}
    for p, rows in _ctx(catalog)["rows"].items():
        path = tmp_path / f"{p}.csv"
        with open(path, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        tables[p] = str(path)
    ctx = tmp_path / "ctx.json"
    ctx.write_text(json.dumps({"catalog": catalog, "tables": tables, "names": ["Ana", "Ben"], "nights": 2}))
    return str(ctx)


def test_show_options_and_check_booking(tmp_path, capsys):
    ctx = _write_context(tmp_path, C.reference())
    reqs = {"Ana": {"max_total": 400, "limits": [{"part": "Hotels", "attribute": "house_rules", "op": "excludes",
                                                   "value": "pets"}]}, "ben": {"max_total": 1000}}
    found = T.show_options(ctx, {"flight": 1, "hotel": 1}, reqs, k=2)
    out = capsys.readouterr().out
    assert "PLAN_JSON" in out and found and found[0]["booking"]["hotel"] == ["H03"]
    assert T.check_booking(ctx, ["flight", "hotel"], found[0]["booking"], reqs)
    assert not T.check_booking(ctx, ["flight", "hotel"], {**found[0]["booking"], "dinner": "R01"}, reqs)
    assert "SOME CHECKS FAIL" in capsys.readouterr().out


def test_show_options_explains_empty(tmp_path, capsys):
    ctx = _write_context(tmp_path, C.reference())
    reqs = {"Ana": {"max_total": 150, "limits": [{"part": "hotel", "attribute": "rating", "op": "at_least",
                                                   "value": 5}]}}
    assert T.show_options(ctx, {"hotel": 1, "dinner": 1}, reqs) == []
    out = capsys.readouterr().out
    assert "Nothing qualifies" in out and "max_total" in out


def test_tools_reject_unknown_names(tmp_path):
    ctx = _write_context(tmp_path, C.reference())
    with pytest.raises(ValueError, match="unknown part"):
        T.show_options(ctx, {"spa": 1}, {})
    with pytest.raises(ValueError, match="not allowed"):
        T.show_options(ctx, {"hotel": 1}, {"Ana": {"limits": [{"part": "hotel", "attribute": "rating",
                                                               "op": "contains", "value": 4}]}})


# -- real data (skipped without the TravelPlanner database) ------------------------------------------------------------

needs_db = pytest.mark.skipif(not (W.DB / W.FILES["flights"]).exists(), reason="TravelPlanner database not downloaded")


@needs_db
def test_real_requests_are_valid_and_hidden():
    sets = Q.build("final", n_routes=8)
    ref = C.reference()
    for rset, reqs in sets.items():
        assert reqs, rset
        for r in reqs:
            rows = Q.load_rows(r)
            assert Q.check(r, r["oracle"]["plan"], rows)["success"]
            ctx = {"catalog": ref, "names": r["names"], "nights": r["nights"],
                   "rows": {p: rows[Q.TABLE_OF[p]] for p in Q.TABLE_OF}}
            reqs_ = T.norm_requirements(ref, {t["name"]: {"max_total": t["max_total"], "limits": t["limits"]}
                                              for t in r["travelers"]}, r["names"])
            assert T.options(ctx, r["parts"], reqs_, limit=1)[0]["group_total"] == pytest.approx(r["oracle"]["group_total"])
            assert not {"oracle", "travelers", "parts", "new", "soft", "type"} & set(Q.public(r))
    assert all(nk["binding"] for r in sets["new_limits"] for nk in r["new"]
               if nk["kind"] not in ("ticket_price", "dinner_cost"))
    assert not any("driv" in e["text"].lower() for r in sets["known"] for e in r["events"])


# -- reader ------------------------------------------------------------------------------------------------------------

from recover.dyn import reader as R  # noqa: E402

EVENTS = [
    {"event_id": "e1", "session": 1, "speaker": "Ana", "text": "Ben and I are flying from A to B on 2022-03-01 and need a "
     "place to stay for 2 nights. We'll sort out food ourselves."},
    {"event_id": "e2", "session": 1, "speaker": "Ana", "text": "I'd prefer to land in B by 09:00, but anything before "
     "12:00 works."},
    {"event_id": "e3", "session": 1, "speaker": "Ana", "text": "I'm bringing my dog, so the place has to allow pets."},
    {"event_id": "e4", "session": 1, "speaker": "Ana", "text": "A place rated 5 or higher would be nice, but it's not a must."},
    {"event_id": "e5", "session": 2, "speaker": "Ben", "text": "Sounds good. My total budget is $1000, firm. I can\u2019t "
     "take a flight that leaves before 07:00."},
]


def hidden_request():
    r = request({"flight": 1, "hotel": 1}, [lim("flight", "arrival_time", "at_most", "12:00"),
                                            lim("hotel", "house_rules", "excludes", "pets")])
    r["travelers"][1]["limits"] = [lim("flight", "departure_time", "at_least", "07:00")]
    r.update(events=EVENTS, origin="A", dest="B", date="2022-03-01")
    return r


def reply(extra_a=(), parts=None, flight="flight", hotel="hotel", attrs=None):
    attrs = attrs or {}
    a = [{"part": flight, "attribute": attrs.get("arrival_time", "arrival_time"), "op": "at_most", "value": "12:00",
          "quote": "anything before 12:00 works"},
         {"part": hotel, "attribute": attrs.get("house_rules", "house_rules"), "op": "excludes", "value": "Pets",
          "quote": "the place has to allow pets"}] + list(extra_a)
    b = [{"part": flight, "attribute": attrs.get("departure_time", "departure_time"), "op": "at_least", "value": "7:00",
          "quote": "I can't take a flight that leaves before 07:00"}]
    return {"parts": parts or {flight: 1, hotel: 1},
            "travelers": {"Ana": {"max_total": None, "constraints": a}, "ben": {"max_total": "$1,000", "constraints": b}},
            "notes": ["Ana would like a place rated 5+"]}


def test_reader_perfect_reply_agrees():
    r = hidden_request()
    out = R.normalize(reply(), C.reference(), r)
    assert out["dropped"] == []
    assert out["requirements"]["Ben"]["max_total"] == 1000
    assert out["requirements"]["Ana"]["limits"][1]["value"] == "pets"              # snapped to the listed value
    assert R.agreement(r, out, C.reference(), ROWS)["exact"]


def test_reader_drops_invented_and_invalid():
    r = hidden_request()
    bad = [{"part": "hotel", "attribute": "rating", "op": "at_least", "value": 5, "quote": "must be rated 5"},
           {"part": "hotel", "attribute": "wifi", "op": "equals", "value": "yes", "quote": "allow pets"},
           {"part": "hotel", "attribute": "rating", "op": "contains", "value": 5, "quote": "rated 5 or higher"},
           {"part": "hotel", "attribute": "room_type", "op": "equals", "value": "castle", "quote": "allow pets"}]
    out = R.normalize({**reply(bad), "parts": {"flight": 1, "hotel": 1, "spa": 1}}, C.reference(), r)
    whys = sorted(d["why"].split(" ")[0] for d in out["dropped"])
    assert len(out["dropped"]) == 5 and "quote" in whys and "unknown" in whys and "not" in whys
    assert R.agreement(r, out, C.reference(), ROWS)["exact"]


def test_reader_preference_as_limit_is_scored_wrong():
    r = hidden_request()
    soft = [{"part": "hotel", "attribute": "rating", "op": "at_least", "value": 5, "quote": "A place rated 5 or higher"}]
    out = R.normalize(reply(soft), C.reference(), r)
    ag = R.agreement(r, out, C.reference(), ROWS)
    assert not ag["limits"] and ag["parts"] and ag["budgets"]
    out = R.normalize(reply(parts={"flight": 1, "hotel": 1, "dinner": 1}), C.reference(), r)
    assert not R.agreement(r, out, C.reference(), ROWS)["parts"]


def renamed_reference():
    cat = C.reference()
    names = {"flight": "air", "hotel": "stay", "dinner": "meal"}
    for p in cat["parts"]:
        p["name"] = names.get(p["name"], p["name"])
        for a in p["attributes"]:
            a["name"] = {"arrival_time": "lands_by", "house_rules": "rules", "departure_time": "leaves"}.get(a["name"],
                                                                                                         a["name"])
    return cat


def test_reader_agreement_is_by_meaning():
    """A catalog with other names is scored by the rows it selects, not by its vocabulary."""
    r, cat = hidden_request(), renamed_reference()
    attrs = {"arrival_time": "lands_by", "house_rules": "rules", "departure_time": "leaves"}
    out = R.normalize(reply(flight="air", hotel="stay", attrs=attrs), cat, r)
    assert out["dropped"] == [] and R.agreement(r, out, cat, ROWS)["exact"]
    wrong = reply(flight="air", hotel="stay", attrs=attrs)
    wrong["travelers"]["Ana"]["constraints"][0]["value"] = "09:00"        # the preferred time, not the fallback
    wrong["travelers"]["Ana"]["constraints"][0]["quote"] = "land in B by 09:00"
    assert not R.agreement(r, R.normalize(wrong, cat, r), cat, ROWS)["limits"]


def test_reader_read_retries_then_gives_up():
    r = hidden_request()
    calls = []

    def ask(system, user):
        calls.append(1)
        return "sorry" if len(calls) == 1 else json.dumps(reply())
    out, raw = R.read(C.reference(), r, ask)
    assert len(calls) == 2 and raw is not None and R.agreement(r, out, C.reference(), ROWS)["exact"]
    out, raw = R.read(C.reference(), r, lambda s, u: "no json here")
    assert raw is None and out["parts"] == {}


def test_reader_prompt_has_menu_and_no_hidden_request():
    r = hidden_request()
    system, user = R.prompt(C.reference(), r)
    for p in C.reference()["parts"]:
        assert f"part {p['name']}" in system
    assert "children under 10" in system and "Entire home/apt" in system
    assert "12:00" in user and "travelers" not in user.lower().split("conversation")[0].replace("travelers:", "")
    assert "oracle" not in system + user and "excludes" not in user


@needs_db
def test_real_gold_readings_agree():
    sets = Q.build("final", n_routes=6)
    ref = C.reference()
    for reqs in sets.values():
        for r in reqs:
            assert R.agreement(r, R.gold_reading(r, ref), ref)["exact"], r["request_id"]
