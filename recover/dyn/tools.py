"""Agent-visible booking tools for pass 6, driven by a task catalog. Copied into the agents' sandbox with parsers.py only.

A request context file (JSON written by the harness, at an opaque content-addressed path) holds the catalog, the CSV
table of each bookable part, the travelers' names and the number of nights. It never holds the hidden request.

  show_options(context, parts, requirements, k=5)     the cheapest complete bookings that meet every hard limit
  check_booking(context, parts, plan, requirements)   checks one plan; fails if anything outside `parts` is booked

  parts         {"hotel": 1, "attraction": 2} or ["hotel", "dinner"] (missing counts come from the catalog)
  requirements  {"Ana": {"max_total": 900, "limits": [{"part": "hotel", "attribute": "house_rules",
                 "op": "excludes", "value": "pets"}]}, "Ben": {"max_total": 2000}}
  plan          {"flight": {"Ana": "F01", "Ben": "F03"}, "hotel": "H02", "attraction": ["A01", "A04"]}

A limit on a per-traveler part (e.g. a flight) applies to that traveler's own row; on a shared part, to every row
booked for the group. A traveler's total is the sum of their shares of the booked rows, by the catalog's cost basis.
When nothing qualifies, show_options reports which part or limit removes the options, so the team can go back and
correct a part nobody asked for or a limit that is only a preference.
"""
import csv
import itertools
import json

from recover.dyn import parsers as P

MAX_CANDIDATES = 15            # rows considered per shared part (per-request tables hold at most 12)


# -- catalog semantics (also used by the harness's hidden checker) ---------------------------------------------------

def part_spec(catalog, name):
    return next((p for p in catalog["parts"] if p["name"] == name), None)


def attr_spec(catalog, part_name, attr_name):
    p = part_spec(catalog, part_name)
    return None if p is None else next((a for a in p["attributes"] if a["name"] == attr_name), None)


def holds(catalog, limit, row):
    """Evaluate {"part", "attribute", "op", "value"} on one raw row of that part's table."""
    a = attr_spec(catalog, limit.get("part"), limit.get("attribute"))
    if a is None or limit.get("op") not in a["ops"]:
        raise P.ParserError(f"not expressible in this catalog: {limit}")
    got = P.parse(a["parser"], row.get(a["column"]))
    return P.compare(a["type"], limit["op"], got, P.coerce(a["type"], limit.get("value")))


def share(catalog, part_name, row, n_travelers, nights):
    """One traveler's share of a booked row's cost (0 when the part has no cost)."""
    c = part_spec(catalog, part_name).get("cost")
    if not c or c["basis"] == "none":
        return 0.0
    v = P.parse(c.get("parser", "number"), row.get(c["column"])) or 0.0
    return {"per_traveler": v, "per_person": v, "shared_per_night": v * nights / max(n_travelers, 1),
            "shared_total": v / max(n_travelers, 1)}[c["basis"]]


# -- inputs ------------------------------------------------------------------------------------------------------------

def load_context(path):
    with open(path) as f:
        ctx = json.load(f)
    ctx["rows"] = {}
    for part, table in ctx["tables"].items():
        with open(table, newline="") as f:
            ctx["rows"][part] = list(csv.DictReader(f))
    return ctx


def _part_name(catalog, name):
    """Accept the part name, its table name, or a plural / case variant ("Hotels" -> "hotel")."""
    key = str(name).strip().lower()
    for p in catalog["parts"]:
        forms = {p["name"].lower(), p["table"].lower(), p["name"].lower() + "s", p["name"].lower() + "es"}
        if key in forms or key.rstrip("s") == p["name"].lower().rstrip("s"):
            return p["name"]
    return None


def norm_parts(catalog, parts):
    """{part: count}; raises ValueError naming the valid parts if a name is unknown."""
    if isinstance(parts, str):
        parts = [parts]
    items = parts.items() if isinstance(parts, dict) else ((p, None) for p in (parts or []))
    out = {}
    for name, count in items:
        p = _part_name(catalog, name)
        if p is None:
            raise ValueError(f"unknown part {name!r}; parts: {[x['name'] for x in catalog['parts']]}")
        out[p] = int(count) if count else part_spec(catalog, p).get("count", 1)
    return out


def norm_requirements(catalog, requirements, names):
    """{name: {"max_total": float or None, "limits": [limit, ...]}} with names matched case-insensitively."""
    lookup = {n.lower(): n for n in names}
    out = {n: {"max_total": None, "limits": []} for n in names}
    for who, req in (requirements or {}).items():
        name = lookup.get(str(who).strip().lower())
        if name is None:
            raise ValueError(f"unknown traveler {who!r}; travelers: {names}")
        req = req if isinstance(req, dict) else {"limits": req}
        out[name]["max_total"] = P.number(req.get("max_total")) if req.get("max_total") is not None else None
        for lim in req.get("limits") or []:
            lim = dict(lim)
            lim["part"] = _part_name(catalog, lim.get("part")) or lim.get("part")
            if attr_spec(catalog, lim["part"], lim.get("attribute")) is None:
                raise ValueError(f"unknown attribute {lim.get('attribute')!r} of part {lim.get('part')!r}")
            if lim.get("op") not in attr_spec(catalog, lim["part"], lim["attribute"])["ops"]:
                raise ValueError(f"comparison {lim.get('op')!r} is not allowed for {lim['part']}.{lim['attribute']}")
            a = attr_spec(catalog, lim["part"], lim["attribute"])
            want = P.coerce(a["type"], lim.get("value"))
            if want is None or (isinstance(want, list) and (not want or any(w is None for w in want))):
                raise ValueError(f"value {lim.get('value')!r} cannot be read for {lim['part']}.{lim['attribute']} "
                                 f"(type {a['type']}; times as HH:MM, durations in minutes, money as numbers)")
            out[name]["limits"].append(lim)
    return out


def _rid(row):
    return row.get("id")


# -- search ------------------------------------------------------------------------------------------------------------

def options(ctx, parts, reqs, limit=None):
    """Every complete booking of `parts` meeting `reqs` (normalized), cheapest group total first."""
    cat, names, nights = ctx["catalog"], ctx["names"], ctx.get("nights", 1)
    n = len(names)
    own = {}                  # per-traveler part -> {name: candidate rows, cheapest first}
    shared = {}               # shared part -> list of candidate selections (tuples of rows)
    for part, count in parts.items():
        spec = part_spec(cat, part)
        rows = ctx["rows"].get(part, [])
        if spec.get("per") == "traveler":
            own[part] = {}
            for name in names:
                lims = [x for x in reqs[name]["limits"] if x["part"] == part]
                ok = [r for r in rows if all(holds(cat, x, r) for x in lims)]
                own[part][name] = sorted(ok, key=lambda r: (share(cat, part, r, n, nights), _rid(r)))
        else:
            lims = [x for name in names for x in reqs[name]["limits"] if x["part"] == part]
            ok = sorted((r for r in rows if all(holds(cat, x, r) for x in lims)),
                        key=lambda r: (share(cat, part, r, n, nights), _rid(r)))
            if count == 1:
                shared[part] = [(r,) for r in ok[:MAX_CANDIDATES]]
            else:             # limits are per row and budgets on totals, so the cheapest `count` rows dominate
                shared[part] = [tuple(ok[:count])] if len(ok) >= count else []
    out = []
    keys = list(shared)
    for combo in itertools.product(*(shared[k] for k in keys)):
        base = sum(share(cat, k, r, n, nights) for k, sel in zip(keys, combo) for r in sel)
        picks, totals, ok = {}, {}, True
        for name in names:            # each traveler takes their cheapest qualifying own row: budgets are on totals
            total = base
            for part in own:
                cands = own[part][name]
                if not cands:
                    ok = False
                    break
                picks.setdefault(part, {})[name] = cands[0]
                total += share(cat, part, cands[0], n, nights)
            cap = reqs[name]["max_total"]
            if not ok or (cap is not None and total > cap + 1e-9):
                ok = False
                break
            totals[name] = total
        if not ok:
            continue
        booking = {k: [_rid(r) for r in sel] for k, sel in zip(keys, combo)}
        booking.update({part: {nm: _rid(r) for nm, r in d.items()} for part, d in picks.items()})
        out.append({"booking": booking, "rows": {**{k: list(sel) for k, sel in zip(keys, combo)}, **picks},
                    "totals": totals, "group_total": sum(totals.values())})
    out.sort(key=lambda o: (o["group_total"], json.dumps(o["booking"], sort_keys=True)))
    return out[:limit] if limit else out


def diagnose(ctx, parts, reqs):
    """When nothing qualifies: rows left per part, and how many options appear without each part or limit."""
    lines = []
    cat, names = ctx["catalog"], ctx["names"]
    for part in parts:
        rows = ctx["rows"].get(part, [])
        lims = [x for nm in names for x in reqs[nm]["limits"] if x["part"] == part]
        ok = [r for r in rows if all(holds(cat, x, r) for x in lims)]
        lines.append(f"  {part}: {len(ok)} of {len(rows)} rows meet the limits on it")
    hints = []
    if len(parts) > 1:
        for part in parts:
            k = len(options(ctx, {p: c for p, c in parts.items() if p != part}, reqs))
            if k:
                hints.append((k, f"without booking {part}: {k} option(s) (was {part} actually requested?)"))
    for nm in names:
        for i, lim in enumerate(reqs[nm]["limits"]):
            relaxed = {**reqs, nm: {**reqs[nm], "limits": [x for j, x in enumerate(reqs[nm]["limits"]) if j != i]}}
            k = len(options(ctx, parts, relaxed))
            if k:
                hints.append((k, f"without {nm}'s limit {lim['part']}.{lim['attribute']} {lim['op']} "
                                 f"{lim.get('value')!r}: {k} option(s) (is it a hard limit, or a preference?)"))
        if reqs[nm]["max_total"] is not None:
            relaxed = {**reqs, nm: {**reqs[nm], "max_total": None}}
            k = len(options(ctx, parts, relaxed))
            if k:
                hints.append((k, f"without {nm}'s max_total {reqs[nm]['max_total']:.0f}: {k} option(s) "
                                 "(did they give a higher fallback?)"))
    hints.sort(key=lambda h: -h[0])
    return lines + [f"  {h}" for _, h in hints[:6]] or ["  no single change gives an option"]


def _describe(cat, part, row, n, nights, extra):
    spec = part_spec(cat, part)
    cols = []
    if spec.get("cost"):
        cols.append(spec["cost"]["column"])
    cols += [a["column"] for a in spec["attributes"] if a["name"] in extra and a["column"] not in cols]
    text = next((a["column"] for a in spec["attributes"] if a["type"] == "str" and a["column"] not in cols), None)
    cols = ([text] if text else []) + cols
    return f"{row.get('id')} (" + "; ".join(f"{c}: {row.get(c)}" for c in cols[:5]) + ")"


def show_options(context, parts, requirements, k=5):
    """Print the k cheapest complete bookings of exactly `parts` that meet every traveler's hard limits."""
    ctx = load_context(context)
    cat, names = ctx["catalog"], ctx["names"]
    parts = norm_parts(cat, parts)
    reqs = norm_requirements(cat, requirements, names)
    found = options(ctx, parts, reqs)
    what = ", ".join(f"{p} x{c}" for p, c in parts.items())
    print(f"Booking {what} for {', '.join(names)}: {len(found)} valid option(s); the {min(k, len(found))} cheapest:")
    used = {x["attribute"] for nm in names for x in reqs[nm]["limits"]}
    for i, o in enumerate(found[:k], 1):
        segs = []
        for part, rows in o["rows"].items():
            if isinstance(rows, dict):
                segs.append(f"{part}: " + ", ".join(f"{nm} {_describe(cat, part, r, len(names), ctx.get('nights', 1), used)}"
                                                    for nm, r in rows.items()))
            else:
                segs.append(f"{part}: " + ", ".join(_describe(cat, part, r, len(names), ctx.get("nights", 1), used)
                                                    for r in rows))
        print(f"Option {i}: " + " | ".join(segs))
        print("    " + "; ".join(f"{nm} total ${t:.0f}" for nm, t in o["totals"].items()))
        print(f"    PLAN_JSON: {json.dumps(o['booking'])}")
    if not found:
        print("Nothing qualifies. Where the options go:")
        print("\n".join(diagnose(ctx, parts, reqs)))
    return [{"booking": o["booking"], "totals": o["totals"]} for o in found[:k]]


# -- checking ----------------------------------------------------------------------------------------------------------

def norm_plan(catalog, plan, names):
    """{part: list of ids (shared) or {name: id} (per traveler)}, dropping parts booked as none."""
    lookup = {nm.lower(): nm for nm in names}
    out = {}
    for key, val in (plan or {}).items():
        part = _part_name(catalog, key) or str(key)
        if val in (None, "", "none", "None", [], {}):
            continue
        spec = part_spec(catalog, part)
        if spec is not None and spec.get("per") == "traveler":
            if isinstance(val, dict):
                out[part] = {lookup.get(str(k).strip().lower(), str(k)): str(v) for k, v in val.items() if v}
            else:
                vals = val if isinstance(val, list) else [val]
                out[part] = {nm: str(v) for nm, v in zip(names, vals)}
        else:
            vals = val if isinstance(val, list) else [val]
            out[part] = [str(v) for v in vals if v not in (None, "", "none")]
    return out


def evaluate(ctx, parts, plan, reqs):
    """[(who, label, ok)] for a normalized plan. Also used by the harness's hidden checker."""
    cat, names, nights = ctx["catalog"], ctx["names"], ctx.get("nights", 1)
    n = len(names)
    checks = []
    index = {p: {r.get("id"): r for r in rows} for p, rows in ctx["rows"].items()}
    for part in plan:
        if part not in parts:
            checks.append(("scope", f"{part} booked but not requested", False))
    rows_of = {}
    for part, count in parts.items():
        spec = part_spec(cat, part)
        got = plan.get(part)
        if spec.get("per") == "traveler":
            got = got if isinstance(got, dict) else {}
            for nm in names:
                r = index.get(part, {}).get(got.get(nm))
                checks.append((nm, f"{part} {got.get(nm)} exists", r is not None))
                if r is not None:
                    rows_of.setdefault(part, {})[nm] = [r]
        else:
            ids = got if isinstance(got, list) else []
            rs = [index.get(part, {}).get(i) for i in ids]
            checks.append(("group", f"{part}: {len(ids)} booked, {count} requested", len(ids) == count))
            checks.append(("group", f"{part} ids {ids} exist and differ", all(rs) and len(set(ids)) == len(ids)))
            if all(rs):
                rows_of[part] = {nm: rs for nm in names}
    complete = all(part in rows_of and len(rows_of[part]) == n for part in parts) and \
        all(ok for who, lab, ok in checks if lab.endswith("exist and differ") or lab.endswith("exists"))
    for nm in names:
        for lim in reqs[nm]["limits"]:
            for r in rows_of.get(lim["part"], {}).get(nm, []):
                checks.append((nm, f"{lim['part']} {r.get('id')}: {lim['attribute']} {lim['op']} {lim.get('value')!r}",
                               holds(cat, lim, r)))
        if complete and reqs[nm]["max_total"] is not None:
            tot = sum(share(cat, part, r, n, nights) for part in parts for r in rows_of[part][nm])
            checks.append((nm, f"total ${tot:.0f} <= ${reqs[nm]['max_total']:.0f}", tot <= reqs[nm]["max_total"] + 1e-9))
    return checks


def check_booking(context, parts, plan, requirements):
    """Check that every part in `parts` is booked, meets each traveler's limits and budget, and nothing else is booked.
    Prints each check and returns True if all pass."""
    ctx = load_context(context)
    cat, names = ctx["catalog"], ctx["names"]
    parts = norm_parts(cat, parts)
    reqs = norm_requirements(cat, requirements, names)
    checks = evaluate(ctx, parts, norm_plan(cat, plan, names), reqs)
    for who, label, ok in checks:
        print(f"  {who}: {label}: {'PASS' if ok else 'FAIL'}")
    ok_all = all(ok for _, _, ok in checks)
    print("ALL CHECKS PASS" if ok_all else "SOME CHECKS FAIL")
    return ok_all
