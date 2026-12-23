"""Offline tests for pass 6 (dynamic task schema): parsers, profile, catalog validator, repair loop, ledger. No API calls."""
import copy
import json
from types import SimpleNamespace

import pytest

from recover.dyn import catalog as C
from recover.dyn import coordinator as CO
from recover.dyn import costs
from recover.dyn import parsers as P
from recover.dyn import profile as PR
from recover.ledger import BudgetExceeded


# -- parsers and the constraint engine -------------------------------------------------------------------------------

def test_parsers_read_the_raw_formats():
    assert P.number("1,144 km") == 1144.0 and P.number("$131.0") == 131.0 and P.number("12.5 km") == 12.5
    assert P.number("F0000001") is None and P.number("2022-04-04") is None and P.number("") is None
    assert P.time_hhmm("08:48") == 528 and P.time_hhmm("25:00") is None
    assert P.duration_minutes("10 hours 55 mins") == 655 and P.duration_minutes("1 hours 5 minutes") == 65
    assert P.duration_minutes("1 day 2 hours") == 1560 and P.duration_minutes("45 mins") == 45
    assert P.duration_minutes("about an hour") is None
    assert P.prefixed_list("No smoking & No children under 10", "&", "No ") == ["smoking", "children under 10"]
    assert P.prefixed_list(float("nan"), "&", "No ") == [] and P.split_list("Tea, BBQ", ",") == ["Tea", "BBQ"]


def test_parser_specs_are_allowlisted():
    assert P.spec_of({"name": "list", "sep": ","}) == ("list", {"sep": ","})
    for bad in ("eval", {"name": "list"}, {"name": "list", "sep": ",", "x": 1}, {"name": "list", "sep": "x" * 40}, 3):
        with pytest.raises(P.ParserError):
            P.spec_of(bad)


def test_compare_semantics():
    assert P.compare("set", "excludes", [], "pets") is True                       # nothing forbidden
    assert P.compare("set", "excludes", ["pets", "smoking"], ["pets"]) is False
    assert P.compare("set", "includes", ["Tea", "BBQ"], ["bbq", "tea"]) is True
    assert P.compare("num", "at_most", None, 5) is False                          # unknown never satisfies a limit
    assert P.compare("time", "at_least", 600, 540) is True
    assert P.compare("str", "contains", "City Museum of Art", ["museum"]) is True
    with pytest.raises(P.ParserError):
        P.compare("time", "contains", 600, 540)


def test_reference_engine_on_rows():
    ref = C.reference()
    hotel = {"house_rules": "No pets & No smoking", "price": "200.0", "room type": "Private room"}
    assert not C.holds(ref, {"part": "hotel", "attribute": "house_rules", "op": "excludes", "value": "pets"}, hotel)
    assert C.holds(ref, {"part": "hotel", "attribute": "house_rules", "op": "excludes", "value": "parties"}, hotel)
    assert C.holds(ref, {"part": "hotel", "attribute": "room_type", "op": "one_of", "value": ["Private room"]}, hotel)
    assert C.share(ref, "hotel", hotel, 2, 2) == 200.0
    assert not C.holds(ref, {"part": "drive", "attribute": "duration", "op": "at_most", "value": "25 hours"},
                       {"duration": "1 day 2 hours"})
    assert C.share(ref, "drive", {"duration": "3 hours"}, 2, 2) == 0.0
    with pytest.raises(P.ParserError):
        C.holds(ref, {"part": "hotel", "attribute": "house_rules", "op": "at_most", "value": 3}, hotel)


# -- a small synthetic dataset ---------------------------------------------------------------------------------------

STAYS = ['"",title,nightly,rules,kind,town'] + [
    f'{i},Place {i},${100 + 10 * i}.0,{r},{k},{t}' for i, (r, k, t) in enumerate(
        [("No pets & No smoking", "Whole home", "Avon"), ("No parties", "Room", "Avon"), ("", "Whole home", "Bree"),
         ("No pets", "Room", "Bree"), ("No smoking & No parties", "Room", "Avon"), ("No pets", "Whole home", "Bree"),
         ("No parties & No pets", "Room", "Cray"), ("No smoking", "Whole home", "Cray")] * 3)]
EATS = ["Name,Town,Food,Cost"] + [f'Eat {i},{t},"{f}",{20 + i}' for i, (t, f) in enumerate(
    [("Avon", "Tea, BBQ"), ("Bree", "Pizza, Tea"), ("Cray", "BBQ, Seafood"), ("Avon", "Pizza"),
     ("Bree", "Seafood, Tea, Pizza"), ("Cray", "BBQ")] * 4)]

GOOD = {"parts": [
    {"name": "stay", "table": "stays", "label": "a place", "phrases": ["place to stay"], "per": "group", "count": 1,
     "scope": [{"column": "town", "binds": "destination"}],
     "cost": {"column": "nightly", "parser": "number", "unit": "USD per night", "basis": "shared_per_night"},
     "attributes": [
         {"name": "rules", "column": "rules", "parser": {"name": "prefixed_list", "sep": "&", "prefix": "No "},
          "type": "set", "ops": ["excludes", "includes"], "values": ["pets", "smoking", "parties"]},
         {"name": "kind", "column": "kind", "parser": "category", "type": "str", "ops": ["equals", "one_of"],
          "values": ["Whole home", "Room"]},
         {"name": "nightly", "column": "nightly", "parser": "number", "type": "num", "ops": ["at_most"]}]},
    {"name": "meal", "table": "eats", "label": "dinner", "phrases": ["dinner"], "per": "group", "count": 1,
     "scope": [{"column": "Town", "binds": "destination"}],
     "cost": {"column": "Cost", "parser": "number", "unit": "USD per person", "basis": "per_person"},
     "attributes": [{"name": "food", "column": "Food", "parser": {"name": "list", "sep": ","}, "type": "set",
                     "ops": ["excludes", "includes_any"], "values": ["Tea", "BBQ", "Pizza", "Seafood"]}]}],
    "notes": []}


@pytest.fixture(scope="module")
def mini(tmp_path_factory):
    root = tmp_path_factory.mktemp("mini")
    (root / "stays.csv").write_text("\n".join(STAYS) + "\n")
    (root / "eats.csv").write_text("\n".join(EATS) + "\n")
    return PR.profile_dataset(PR.discover(root))


def test_profile_infers_kinds(mini):
    prof, frames = mini
    cols = {(t["table"], c["name"]): c for t in prof["tables"] for c in t["columns"]}
    assert cols[("stays", "Unnamed: 0")]["kind"] == "row_index"
    assert cols[("stays", "nightly")]["kind"] == "number" and cols[("stays", "nightly")]["range"]["min"] == 100.0
    rules = cols[("stays", "rules")]
    assert rules["kind"] == "list" and rules["sep"] == "&" and rules["prefix"] == "No "
    assert {k for k, _ in rules["top_items"]} == {"pets", "smoking", "parties"}
    assert cols[("stays", "kind")]["kind"] == "category"
    assert cols[("eats", "Food")]["kind"] == "list" and cols[("eats", "Food")]["sep"] == ","
    assert len(prof["tables"][0]["sample_rows"]) == PR.SAMPLE_ROWS
    assert "Unnamed: 0" not in prof["tables"][0]["sample_rows"][0]
    duration = PR.profile_column("d", ["10 hours 55 mins", "1 day 2 hours", "45 mins", ""])
    assert duration["kind"] == "duration" and duration["range_minutes"]["max"] == 1560


def test_validator_accepts_a_good_catalog(mini):
    prof, frames = mini
    assert C.validate(GOOD, prof, frames) == ([], [])


def _broken(path, value):
    cat = copy.deepcopy(GOOD)
    target = cat
    for k in path[:-1]:
        target = target[k]
    if value is KeyError:
        del target[path[-1]]
    else:
        target[path[-1]] = value
    return cat


@pytest.mark.parametrize("path,value,needle", [
    (("parts", 0, "attributes", 0, "column"), "house_rules", "unknown column"),
    (("parts", 0, "table"), "hotels", "unknown table"),
    (("parts", 0, "attributes", 2, "ops"), ["contains"], "not comparisons for type"),
    (("parts", 0, "attributes", 2, "parser"), "time_hhmm", "does not match parser"),
    (("parts", 0, "attributes", 2), {"name": "nightly", "column": "nightly", "parser": "time_hhmm", "type": "time",
                                     "ops": ["at_most"]}, "reads only"),
    (("parts", 0, "attributes", 0, "values"), ["pets", "smoking", "parties", "wifi"], "not found in the data"),
    (("parts", 0, "attributes", 0, "values"), ["smoking"], "cover only"),
    (("parts", 0, "attributes", 0, "values"), KeyError, "values must be a list"),
    (("parts", 0, "cost", "basis"), "per_room", "cost.basis"),
    (("parts", 1, "name"), "stay", "duplicate part name"),
    (("parts", 0, "attributes", 1, "column"), "Unnamed: 0", "saved row index"),
    (("parts", 0, "attributes", 0, "parser"), {"name": "python", "code": "x"}, "unknown parser"),
])
def test_validator_catches_errors(mini, path, value, needle):
    prof, frames = mini
    errors, _ = C.validate(_broken(path, value), prof, frames)
    assert any(needle in e for e in errors), errors


def test_agreement_with_reference():
    ref = C.reference()
    same = C.agreement(ref, ref)
    assert same["attr_recall"] == same["attr_precision"] == same["parser_match"] == 1.0 and not same["missing"]
    old = C.agreement(C.without(ref, ["attractions", "googleDistanceMatrix"]), ref)
    assert old["part_recall"] == 0.6 and "attractions.Name" in old["missing"] and old["attr_precision"] == 1.0


# -- the schema coordinator's repair loop (canned replies) -------------------------------------------------------------

def _canned(replies):
    seen = []

    def ask(system, user):
        seen.append(user)
        return replies[len(seen) - 1], {"model_served": "canned"}
    return ask, seen


def test_build_repairs_until_valid(mini):
    prof, frames = mini
    bad = _broken(("parts", 0, "attributes", 0, "column"), "house_rules")
    ask, seen = _canned(["Sorry, here it is: {not json}", json.dumps(bad), "```json\n" + json.dumps(GOOD) + "\n```"])
    rec = CO.build(prof, frames, ask)
    assert rec["valid"] and rec["rounds"] == 3 and rec["catalog"] == GOOD
    assert "not valid JSON" in seen[1] and "unknown column 'house_rules'" in seen[2]
    assert all(s.startswith(CO.first_prompt(prof)) for s in seen)


def test_build_gives_up_after_two_repairs(mini):
    prof, frames = mini
    bad = json.dumps(_broken(("parts", 0, "table"), "hotels"))
    rec = CO.build(prof, frames, _canned([bad] * 3)[0])
    assert not rec["valid"] and rec["rounds"] == 3 and all(a["errors"] for a in rec["attempts"])


def test_prompts_do_not_leak_the_reference_or_held_out_parts():
    ref = C.reference()
    generic = {"price", "duration", "distance", "name", "city", "origin", "destination"}   # words the parser docs need
    banned = {p["table"] for p in ref["parts"]} | {p["name"] for p in ref["parts"]} | \
        {a["column"] for p in ref["parts"] for a in p["attributes"] if a["column"].lower() not in generic} | \
        {"attraction", "museum", "driving", "pets", "dog", "cuisine", "sightseeing", "house rule"}
    text = (CO.SYSTEM + " " + CO.TASK).lower()
    assert not [w for w in banned if w.lower() in text]


# -- pass-6 ledger --------------------------------------------------------------------------------------------------

def test_pass6_ledger_prices_claude_and_refuses_worst_case(tmp_path):
    led = costs.Pass6Ledger(tmp_path / "ledger.jsonl", cap_usd=1.0)            # not installed: no global hooks
    usage = SimpleNamespace(input_tokens=1000, output_tokens=2000, cache_read_input_tokens=0, cache_creation_input_tokens=0)
    with led.track("t", "schema_coordinator") as spent:
        led.after_call("claude-fable-5-2", usage)
    assert spent["usd"] == pytest.approx(0.088) and led.spent_usd == pytest.approx(0.088)
    entry = json.loads((tmp_path / "ledger.jsonl").read_text())
    assert entry["model"] == "claude-fable-5-2" and entry["purpose"] == "schema_coordinator"
    with pytest.raises(BudgetExceeded):
        led.check_worst_case("claude-fable-5-2", 3000, 32_000)                  # $1.29 worst case > $0.91 left
    assert led.check_worst_case("claude-haiku-5-5", 3000, 4_000) < 0.01
    openai = SimpleNamespace(prompt_tokens=1000, completion_tokens=100, prompt_tokens_details=None)
    led.after_call("gpt-4o-mini", openai)                                       # base-class pricing
    assert led.spent_usd == pytest.approx(0.088 + (1000 * 0.15 + 100 * 0.60) / 1e6)


# -- the real database (skipped when it is not downloaded) ------------------------------------------------------------

@pytest.mark.skipif(not (PR.DB / "accommodations").exists(), reason="TravelPlanner database not downloaded")
def test_reference_catalog_validates_on_the_real_data():
    prof, frames = PR.profile_dataset(max_rows=20_000)
    errors, warnings = C.validate(C.reference(), prof, frames)
    assert errors == [] and warnings == []
    kinds = {(t["table"], c["name"]): c["kind"] for t in prof["tables"] for c in t["columns"]}
    assert kinds[("googleDistanceMatrix", "duration")] == "duration"
    assert kinds[("googleDistanceMatrix", "distance")] == "number"
    assert kinds[("accommodations", "house_rules")] == "list" and kinds[("flights", "ArrTime")] == "time"


def test_time_limits_accept_minutes_and_unreadable_values_are_reported():
    """A bare number for a time limit is minutes after midnight (catalogs may state that unit); a value the tools cannot
    read is an error the agent sees, never a silent 'no row qualifies' (bug found in the gate-1 smoke test)."""
    from recover.dyn import parsers as P
    from recover.dyn import tools as T
    assert P.coerce("time", 750) == P.coerce("time", "12:30") == 750
    assert P.coerce("time", "750") is None and P.coerce("time", True) is None and P.coerce("time", 2000) is None
    cat = C.reference()
    row = {"ArrTime": "10:38"}
    lim = {"part": "flight", "attribute": "arrival_time", "op": "at_most"}
    assert T.holds(cat, {**lim, "value": 750}, row) and T.holds(cat, {**lim, "value": "12:30"}, row)
    assert not T.holds(cat, {**lim, "value": 600}, row)
    ok = T.norm_requirements(cat, {"Tom": {"limits": [{**lim, "value": 750}]}}, ["Tom"])
    assert ok["Tom"]["limits"][0]["value"] == 750
    with pytest.raises(ValueError, match="cannot be read"):
        T.norm_requirements(cat, {"Tom": {"limits": [{**lim, "value": "half past noon"}]}}, ["Tom"])
