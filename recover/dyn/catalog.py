"""The task catalog: what can be booked in a dataset, and how each attribute is read, compared and paid for.

The schema coordinator writes one catalog per dataset (coordinator.py); people write the reference catalog
(REFERENCE, system D). Both use this format, and the same validator and engine run them.

{"parts": [{
   "name": "hotel",                        lowercase identifier, unique
   "table": "accommodations",              a table in the profile
   "label": "a place to stay",             how the team describes the part
   "phrases": ["place to stay", "hotel"],  words people use when they want it booked
   "per": "group" | "traveler",            one shared row for the group, or one row per traveler (flights)
   "count": 1,                             rows booked (e.g. 2 attractions)
   "scope": [{"column": "city", "binds": "destination"}],   binds: origin | destination | date
   "cost": {"column": "price", "parser": "number", "unit": "USD per night", "basis": "shared_per_night"} or null,
   "attributes": [{"name": "house_rules", "column": "house_rules",
                   "parser": {"name": "prefixed_list", "sep": "&", "prefix": "No "}, "type": "set",
                   "ops": ["excludes", "includes"], "values": ["pets", "smoking", ...],
                   "unit": null, "meaning": "activities the listing forbids", "phrases": ["bringing my dog"]}]}],
 "notes": ["anything the data cannot express, e.g. the distance table has no cost"]}

Cost bases (a traveler's share of one booked row): per_traveler (their own row, e.g. a ticket), per_person (the row's
cost is already per person, e.g. a restaurant's average cost), shared_per_night (cost * nights / travelers),
shared_total (cost / travelers), none.

The validator checks, against the profile and the data itself: every table and column exists; every parser is
allowlisted and parses at least 95% of the column's non-missing values; types and comparisons agree; listed values
occur in the data and cover at least 90% of its item occurrences; and every comparison runs on the sample rows.
Its error messages are written for the model, which gets them back in a repair round.
"""
import copy
import json
from pathlib import Path

from recover.dyn import parsers as P
from recover.dyn import tools as T

BASES = ("per_traveler", "per_person", "shared_per_night", "shared_total", "none")
BINDS = ("origin", "destination", "date")
PER = ("group", "traveler")
MIN_PARSE = 0.95
MIN_VALUE_COVERAGE = 0.90
MAX_VALUES = 60
REFERENCE_PATH = Path(__file__).with_name("reference_catalog.json")


def reference():
    """The hand-written catalog of the TravelPlanner database (system D, and the yardstick for generated ones)."""
    return json.loads(REFERENCE_PATH.read_text())


def _columns(profile, table):
    for t in profile["tables"]:
        if t["table"] == table:
            return {c["name"]: c for c in t["columns"]}
    return None


def _values(frames, table, column):
    df = frames.get(table)
    return [] if df is None or column not in df.columns else df[column].tolist()


def _check_parser(errors, where, parser, raw, typ=None):
    try:
        name, _ = P.spec_of(parser)
    except P.ParserError as e:
        errors.append(f"{where}: {e}")
        return None
    ptype = P.PARSER_TYPE[name]
    if typ is not None and typ != ptype:
        errors.append(f"{where}: type {typ!r} does not match parser {name!r}, which yields {ptype!r}")
    nonnull = [x for x in raw if not P.is_null(x) and str(x).strip() != "None"]
    if nonnull and ptype != "set":
        parsed = [P.parse(parser, x) for x in nonnull]
        ok = sum(v is not None for v in parsed) / len(nonnull)
        if ok < MIN_PARSE:
            bad = [x for x, v in zip(nonnull, parsed) if v is None][:3]
            errors.append(f"{where}: parser {name!r} reads only {ok:.0%} of the non-missing values; unreadable "
                          f"examples: {bad}")
    return ptype


def validate(catalog, profile, frames):
    """Return (errors, warnings). `frames` maps table name -> DataFrame of the profiled rows."""
    errors, warnings = [], []
    if not isinstance(catalog, dict) or not isinstance(catalog.get("parts"), list) or not catalog["parts"]:
        return ["the catalog must be a JSON object with a non-empty list \"parts\""], warnings
    names = set()
    for i, part in enumerate(catalog["parts"]):
        where = f"parts[{i}]"
        if not isinstance(part, dict):
            errors.append(f"{where}: must be an object")
            continue
        pname = part.get("name")
        where = f"part {pname!r}" if pname else where
        if not isinstance(pname, str) or not pname or pname != pname.lower() or " " in pname:
            errors.append(f"{where}: name must be a lowercase identifier without spaces")
        elif pname in names:
            errors.append(f"{where}: duplicate part name")
        names.add(pname)
        cols = _columns(profile, part.get("table"))
        if cols is None:
            errors.append(f"{where}: unknown table {part.get('table')!r}; tables: "
                          f"{[t['table'] for t in profile['tables']]}")
            continue
        table = part["table"]
        if part.get("per") not in PER:
            errors.append(f"{where}: per must be one of {PER}")
        if not isinstance(part.get("count", 1), int) or not 1 <= part.get("count", 1) <= 5:
            errors.append(f"{where}: count must be an integer from 1 to 5")
        if not isinstance(part.get("phrases"), list) or not part["phrases"] or \
                not all(isinstance(x, str) and x for x in part["phrases"]):
            errors.append(f"{where}: phrases must be a non-empty list of strings")
        for s in part.get("scope") or []:
            if not isinstance(s, dict) or s.get("binds") not in BINDS or s.get("column") not in cols:
                errors.append(f"{where}: scope entries need a real column and binds in {BINDS}; got {s}")
        cost = part.get("cost")
        if cost is not None:
            if not isinstance(cost, dict) or cost.get("column") not in cols:
                errors.append(f"{where}: cost.column must be a column of {table!r}; columns: {sorted(cols)}")
            elif cost.get("basis") not in BASES:
                errors.append(f"{where}: cost.basis must be one of {BASES}")
            else:
                ptype = _check_parser(errors, f"{where} cost", cost.get("parser", "number"),
                                      _values(frames, table, cost["column"]))
                if ptype not in (None, "num"):
                    errors.append(f"{where}: cost must use a numeric parser")
        attrs = part.get("attributes")
        if not isinstance(attrs, list):
            errors.append(f"{where}: attributes must be a list")
            continue
        anames = set()
        for j, a in enumerate(attrs):
            aw = f"{where} attribute {a.get('name', j)!r}" if isinstance(a, dict) else f"{where} attributes[{j}]"
            if not isinstance(a, dict):
                errors.append(f"{aw}: must be an object")
                continue
            if not isinstance(a.get("name"), str) or not a["name"] or a["name"] in anames:
                errors.append(f"{aw}: needs a unique name")
            anames.add(a.get("name"))
            if a.get("column") not in cols:
                errors.append(f"{aw}: unknown column {a.get('column')!r} in {table!r}; columns: {sorted(cols)}")
                continue
            if cols[a["column"]].get("kind") == "row_index":
                errors.append(f"{aw}: column {a['column']!r} is a saved row index, not data")
                continue
            typ = a.get("type")
            if typ not in P.TYPES:
                errors.append(f"{aw}: type must be one of {P.TYPES}")
                continue
            raw = _values(frames, table, a["column"])
            ptype = _check_parser(errors, aw, a.get("parser"), raw, typ)
            ops = a.get("ops")
            if not isinstance(ops, list) or not ops:
                errors.append(f"{aw}: ops must be a non-empty list")
                continue
            bad_ops = [o for o in ops if o not in P.OPS[typ]]
            if bad_ops:
                errors.append(f"{aw}: {bad_ops} are not comparisons for type {typ!r}; allowed: {list(P.OPS[typ])}")
                continue
            if ptype is None:
                continue
            values = a.get("values")
            if typ == "set" or values is not None:
                _check_values(errors, warnings, aw, a, raw, values)
            _check_runs(errors, aw, a, profile, table, raw)
    for note in catalog.get("notes") or []:
        if not isinstance(note, str):
            warnings.append("notes should be strings")
    return errors, warnings


def _check_values(errors, warnings, aw, a, raw, values):
    if not isinstance(values, list) or not values or len(values) > MAX_VALUES:
        errors.append(f"{aw}: values must be a list of 1 to {MAX_VALUES} items found in the data")
        return
    occ = {}
    for x in raw:
        got = P.parse(a["parser"], x)
        for item in (got if isinstance(got, list) else [got]):
            if item is not None:
                occ[item.lower()] = occ.get(item.lower(), 0) + 1
    listed = {str(v).lower() for v in values}
    missing = sorted(v for v in listed if v not in occ)
    if missing:
        errors.append(f"{aw}: values not found in the data after parsing: {missing[:8]}; most common parsed "
                      f"values: {sorted(occ, key=occ.get, reverse=True)[:12]}")
    total = sum(occ.values())
    covered = sum(c for v, c in occ.items() if v in listed)
    if total and covered / total < MIN_VALUE_COVERAGE:
        errors.append(f"{aw}: the listed values cover only {covered / total:.0%} of the parsed items; add the "
                      f"common ones: {[v for v in sorted(occ, key=occ.get, reverse=True) if v not in listed][:12]}")


def _check_runs(errors, aw, a, profile, table, raw):
    """Every comparison must run on the sample rows with a value taken from the data."""
    sample = next(t["sample_rows"] for t in profile["tables"] if t["table"] == table)
    probe = next((P.parse(a["parser"], x) for x in raw if P.parse(a["parser"], x) not in (None, [])), None)
    if probe is None:
        errors.append(f"{aw}: no value in the data could be parsed")
        return
    want = probe[0] if isinstance(probe, list) else probe
    for op in a["ops"]:
        value = [want] if op in ("one_of", "not_one_of") else want
        try:
            for row in sample:
                P.compare(a["type"], op, P.parse(a["parser"], row.get(a["column"])), value)
        except Exception as e:   # noqa: BLE001  (reported to the model)
            errors.append(f"{aw}: comparison {op!r} failed on the sample rows: {type(e).__name__}: {e}")


# -- using a catalog (semantics live in tools.py, which agents' code also imports) ------------------------------------

part, attribute, holds, share = T.part_spec, T.attr_spec, T.holds, T.share


# -- generated vs reference ------------------------------------------------------------------------------------------

def agreement(generated, ref=None):
    """How closely a generated catalog matches the reference, matched by (table, column).

    part_recall       reference tables that the generated catalog makes bookable
    attr_recall       reference (table, column) attributes present in the generated catalog
    attr_precision    generated attributes whose (table, column) is in the reference
    parser_match, type_match, ops_jaccard   over matched attributes
    cost_basis_match  over matched parts with a reference cost
    """
    ref = ref or reference()
    gen_parts = {p.get("table"): p for p in generated.get("parts", []) if isinstance(p, dict)}
    ref_parts = {p["table"]: p for p in ref["parts"]}
    gen_attrs = {(p.get("table"), a.get("column")): a for p in gen_parts.values() for a in p.get("attributes") or []
                 if isinstance(a, dict)}
    ref_attrs = {(p["table"], a["column"]): a for p in ref_parts.values() for a in p["attributes"]}
    matched = [k for k in ref_attrs if k in gen_attrs]

    def pname(spec):
        try:
            return P.spec_of(spec)
        except P.ParserError:
            return None

    def jac(a, b):
        a, b = set(a or []), set(b or [])
        return len(a & b) / len(a | b) if a | b else 1.0
    bases = [(gen_parts[t].get("cost") or {}).get("basis") == p["cost"]["basis"]
             for t, p in ref_parts.items() if t in gen_parts and p.get("cost")]
    mean = lambda xs: round(sum(xs) / len(xs), 3) if xs else None
    return {"part_recall": mean([t in gen_parts for t in ref_parts]),
            "attr_recall": mean([k in gen_attrs for k in ref_attrs]),
            "attr_precision": mean([k in ref_attrs for k in gen_attrs]),
            "parser_match": mean([pname(gen_attrs[k].get("parser")) == pname(ref_attrs[k]["parser"]) for k in matched]),
            "type_match": mean([gen_attrs[k].get("type") == ref_attrs[k]["type"] for k in matched]),
            "ops_jaccard": mean([jac(gen_attrs[k].get("ops"), ref_attrs[k]["ops"]) for k in matched]),
            "cost_basis_match": mean(bases),
            "missing": sorted(f"{t}.{c}" for t, c in ref_attrs if (t, c) not in gen_attrs),
            "extra": sorted(f"{t}.{c}" for t, c in gen_attrs if (t, c) not in ref_attrs)}


def without(catalog, tables):
    """A copy without the parts on `tables` (e.g. the old three-part menu, or a catalog with new parts held out)."""
    out = copy.deepcopy(catalog)
    out["parts"] = [p for p in out["parts"] if p["table"] not in set(tables)]
    return out
