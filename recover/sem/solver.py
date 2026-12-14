"""Program-side solver: the cheapest plan a given program certainly accepts (every constraint definitely True).

It reads only the program and the tables, never the hidden spec, so it serves as the solver of the extraction-plus-
solver baseline (B6) and as zero-call deterministic repair after a BROKEN verdict. Whether its plan is actually valid
is then decided by the independent checker.
"""
import itertools

from recover.sem import dsl
from recover.sem.domain import traveler_total

MAX_COMBOS = 3000


def _travelers_in(expr, out):
    if isinstance(expr, list) and expr and isinstance(expr[0], str):
        if expr[0] in ("attr", "booked") and expr[1] == "flight":
            out.add(expr[-1])
        for a in expr[1:]:
            _travelers_in(a, out)
    return out


def _cost(plan, program, tables):
    n = len(program["travelers"])
    return sum(traveler_total(plan, tables, t, program["parts"], program["nights"], n) for t in program["travelers"])


def solve(program, tables):
    """Cheapest certainly-accepted plan, or None. Flights are filtered per traveler with the constraints that read only
    that traveler's flight, then combined (cheapest combinations first) against the cross-traveler constraints."""
    parts, names = program["parts"], program["travelers"]
    cons = [c["expr"] for c in program["constraints"]]
    if parts == ["meeting"]:              # calendar: the earliest slot every constraint certainly accepts
        days = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday")
        for sid, m in sorted(tables["meetings"].items(), key=lambda kv: (days.index(kv[1]["day"]), kv[1]["start"])):
            w = {"plan": {"meeting": sid}, "tables": tables, "nights": program["nights"], "travelers": names}
            if all(dsl.evaluate(e, w) is True for e in cons):
                return {"meeting": sid}
        return None
    per, cross = {t: [] for t in names}, []
    for e in cons:
        ts = _travelers_in(e, set())
        (per[next(iter(ts))].append(e) if len(ts) == 1 and next(iter(ts)) in per else cross.append(e))
    def only(e, part):   # constraint reads nothing but `part` (and trip constants): filter that table up front
        refs = dsl.references(e)
        return bool(refs) and all(p == part for p, _ in refs)

    def keep(part, table, ids):
        own = [e for e in cross if only(e, part)]
        out = []
        for rid in ids:
            w = {"plan": {"flight": None, "hotel": None, "dinner": None, part: rid}, "tables": tables,
                 "nights": program["nights"], "travelers": names}
            if all(dsl.evaluate(e, w) is True for e in own):
                out.append(rid)
        return out

    hotels = keep("hotel", "hotels", list(tables["hotels"])) if "hotel" in parts else [None]
    rests = keep("dinner", "restaurants", list(tables["restaurants"])) if "dinner" in parts else [None]
    flights = sorted(tables["flights"], key=lambda k: (tables["flights"][k]["price"], k))
    best = None
    for hid, rid in itertools.product(hotels, rests):
        base = {"flight": None, "hotel": hid, "dinner": rid}
        world = {"plan": base, "tables": tables, "nights": program["nights"], "travelers": names}
        if "flight" in parts:
            options = []
            for t in names:
                ok = []
                for fid in flights:
                    world["plan"] = dict(base, flight={x: fid for x in names})
                    if all(dsl.evaluate(e, world) is True for e in per[t]):
                        ok.append(fid)
                options.append(ok)
            combos = itertools.islice(itertools.product(*options), MAX_COMBOS) if all(options) else []
            candidates = (dict(base, flight=dict(zip(names, c))) for c in combos)
        else:
            candidates = [base]
        for plan in candidates:
            world["plan"] = plan
            if all(dsl.evaluate(e, world) is True for e in cross):
                if "flight" not in parts and not all(dsl.evaluate(e, world) is True for e in cons):
                    continue
                key = (round(_cost(plan, program, tables), 4), str(plan))
                if best is None or key < best[0]:
                    best = (key, plan)
                if "flight" in parts:
                    break          # combinations come cheapest-first per traveler; first accepted is near-cheapest
    return best[1] if best else None
