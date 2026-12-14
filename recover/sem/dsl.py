"""Restricted typed DSL for executable memory, with an allowlisted Kleene three-valued interpreter.

No model-generated text is ever executed as Python: a program is JSON, validated against the op table below (types,
node/depth/size limits), then walked by `evaluate`. Unknown or missing values propagate as UNKNOWN (strong Kleene).

Program (JSON object):
  {"travelers": [str], "parts": [subset of flight/hotel/dinner], "nights": int,
   "requirements": [{"id", "who", "kind", "strength", "value", "limit", "source"}],   descriptive record, not executed
   "constraints":  [{"id", "req", "expr": <bool expression over the world>}],
   "abstain":      [{"id", "when": <bool expression over the event>}]}

World expressions:
  ["const", v]  ["unknown"]  ["time", "HH:MM"]  ["nights"]  ["n_travelers"]
  ["attr", part, column]  ["attr", "flight", column, traveler]       value of the booked row ("id" is a column)
  ["booked", part]  ["booked", "flight", traveler]                     the booked row still exists
  ["+"|"-"|"*"|"/"|"min"|"max", a, b, ...]  ["<="|"<"|">="|">"|"=="|"!=", a, b]
  ["and"|"or", a, b, ...]  ["not", a]  ["implies", a, b]  ["contains", list, value]
Event expressions (abstain rules):
  ["event_kind", kind]  ["event_touches", part]  ["event_touches", part, column]  ["event_on_booked"]
  plus and/or/not over them.

Verdict for a plan after an event: ABSTAIN if any abstain rule holds; else BROKEN if any constraint is definitely
False; else VALID if every constraint is definitely True; else ABSTAIN.
"""
from recover.sem.calibrate import A, B, V
from recover.sem.catalog import CALENDAR_CATALOG, CATALOG, PART_TABLE
from recover.tasks.spec import to_min

MAX_NODES, MAX_DEPTH, MAX_CONSTRAINTS, MAX_ABSTAIN = 400, 12, 40, 20
PARTS = ("flight", "hotel", "dinner", "meeting")


class Unknown:
    def __repr__(self):
        return "UNKNOWN"


UNKNOWN = Unknown()


class DSLError(ValueError):
    pass


def _column_type(part, column):
    if column == "id":
        return "str"
    try:
        return {**CATALOG, **CALENDAR_CATALOG}[PART_TABLE[part]][column][0]
    except KeyError:
        raise DSLError(f"unknown column {part}.{column}")


ARITH, COMPARE, LOGIC = {"+", "-", "*", "/", "min", "max"}, {"<=", "<", ">=", ">", "==", "!="}, {"and", "or"}


def typecheck(expr, ctx="world", depth=0, counter=None):
    """Return the expression's type ('num', 'time', 'str', 'list', 'bool'); raise DSLError if ill-formed."""
    counter = counter if counter is not None else [0]
    counter[0] += 1
    if counter[0] > MAX_NODES or depth > MAX_DEPTH:
        raise DSLError("program too large or too deep")
    if not isinstance(expr, list) or not expr or not isinstance(expr[0], str):
        raise DSLError(f"not an expression: {expr!r}")
    op, args = expr[0], expr[1:]

    def sub(e):
        return typecheck(e, ctx, depth + 1, counter)

    if op in LOGIC or op == "not" or op == "implies":
        if (op == "not" and len(args) != 1) or (op == "implies" and len(args) != 2) or (op in LOGIC and not args):
            raise DSLError(f"arity of {op}")
        if any(sub(a) not in ("bool", "any") for a in args):
            raise DSLError(f"{op} needs bool arguments")
        return "bool"
    if ctx == "event":
        if op == "event_kind" and len(args) == 1 and isinstance(args[0], str):
            return "bool"
        if op == "event_touches" and len(args) in (1, 2) and args[0] in PARTS:
            if len(args) == 2:
                _column_type(args[0], args[1])
            return "bool"
        if op == "event_on_booked" and not args:
            return "bool"
        raise DSLError(f"not an event expression: {expr!r}")
    if op == "const" and len(args) == 1:
        v = args[0]
        if isinstance(v, bool):
            return "bool"
        if isinstance(v, (int, float)):
            return "num"
        if isinstance(v, str):
            return "str"
        if isinstance(v, list) and all(isinstance(x, str) for x in v):
            return "list"
        raise DSLError(f"bad constant {v!r}")
    if op == "unknown" and not args:
        return "any"
    if op == "time" and len(args) == 1 and isinstance(args[0], str):
        try:
            to_min(args[0])
        except Exception:
            raise DSLError(f"bad time {args[0]!r}")
        return "time"
    if op in ("nights", "n_travelers") and not args:
        return "num"
    if op == "no_overlap":   # ["no_overlap", "busy", column, value]: booked meeting clear of matching busy rows
        if len(args) != 3 or args[0] != "busy" or args[1] not in CALENDAR_CATALOG["busy"] or \
                not isinstance(args[2], str):
            raise DSLError("no_overlap needs (\"busy\", column, value)")
        return "bool"
    if op in ("attr", "booked"):
        if not args or args[0] not in PARTS:
            raise DSLError(f"{op} needs a part")
        need = 2 if op == "booked" else 3
        if args[0] == "flight" and (len(args) != need or not isinstance(args[-1], str)):
            raise DSLError(f"flight {op} needs a traveler")
        if args[0] != "flight" and len(args) != need - 1:
            raise DSLError(f"arity of {op}")
        return "bool" if op == "booked" else _column_type(args[0], args[1])
    if op in ARITH:
        if len(args) < 2 or any(sub(a) not in ("num", "time", "any") for a in args):
            raise DSLError(f"{op} needs numbers")
        return "num"
    if op in COMPARE:
        if len(args) != 2:
            raise DSLError(f"arity of {op}")
        ta, tb = sub(args[0]), sub(args[1])
        numeric = {"num", "time", "any"}
        if not (ta == tb or "any" in (ta, tb) or (ta in numeric and tb in numeric)):
            raise DSLError(f"{op} compares {ta} with {tb}")
        if op not in ("==", "!=") and not (ta in numeric and tb in numeric):
            raise DSLError(f"{op} needs numbers")
        return "bool"
    if op == "contains" and len(args) == 2:
        if sub(args[0]) not in ("list", "any") or sub(args[1]) not in ("str", "any"):
            raise DSLError("contains needs (list, str)")
        return "bool"
    raise DSLError(f"op not allowed: {op!r}")


def validate(program):
    """Check a program dict; return it unchanged or raise DSLError."""
    if not isinstance(program, dict):
        raise DSLError("program must be an object")
    cons, abst = program.get("constraints", []), program.get("abstain", [])
    if not isinstance(cons, list) or not isinstance(abst, list):
        raise DSLError("constraints and abstain must be lists")
    if len(cons) > MAX_CONSTRAINTS or len(abst) > MAX_ABSTAIN:
        raise DSLError("too many constraints or abstain rules")
    if not set(program.get("parts", [])) <= set(PARTS):
        raise DSLError("unknown part")
    for c in cons:
        if typecheck(c.get("expr"), "world") not in ("bool", "any"):
            raise DSLError(f"constraint {c.get('id')} is not boolean")
    for a in abst:
        typecheck(a.get("when"), "event")
    return program


# -- evaluation ------------------------------------------------------------------------------------------------------

def _row(world, part, traveler=None):
    plan, table = world["plan"], world["tables"][PART_TABLE[part]]
    rid = (plan.get("flight") or {}).get(traveler) if part == "flight" else plan.get(part)
    return rid, (table.get(rid) if rid is not None else None)


def _and(vals):
    vals = list(vals)
    if any(v is False for v in vals):
        return False
    return UNKNOWN if any(v is UNKNOWN for v in vals) else True


def _or(vals):
    vals = list(vals)
    if any(v is True for v in vals):
        return True
    return UNKNOWN if any(v is UNKNOWN for v in vals) else False


def _not(v):
    return UNKNOWN if v is UNKNOWN else (not v)


def evaluate(expr, world):
    """Strong-Kleene evaluation of a validated world expression."""
    op, args = expr[0], expr[1:]
    if op == "const":
        return args[0]
    if op == "unknown":
        return UNKNOWN
    if op == "time":
        return to_min(args[0])
    if op == "nights":
        return world["nights"]
    if op == "n_travelers":
        return len(world["travelers"])
    if op == "booked":
        rid, row = _row(world, args[0], args[1] if len(args) > 1 else None)
        return rid is not None and row is not None
    if op == "no_overlap":
        _, m = _row(world, "meeting")
        if m is None:
            return UNKNOWN
        rows = (world["tables"].get("busy") or {}).values()
        return not any(r[args[1]] == args[2] and r["day"] == m["day"] and m["start"] < r["end"] and r["start"] < m["end"]
                       for r in rows)
    if op == "attr":
        _, row = _row(world, args[0], args[2] if len(args) > 2 else None)
        if row is None:
            return UNKNOWN
        v = row.get(args[1], UNKNOWN)
        return list(v) if isinstance(v, list) else v
    if op == "and":
        return _and(evaluate(a, world) for a in args)
    if op == "or":
        return _or(evaluate(a, world) for a in args)
    if op == "not":
        return _not(evaluate(args[0], world))
    if op == "implies":
        return _or([_not(evaluate(args[0], world)), evaluate(args[1], world)])
    vals = [evaluate(a, world) for a in args]
    if any(v is UNKNOWN for v in vals):
        return UNKNOWN
    if op in ARITH:
        if op == "/" and any(v == 0 for v in vals[1:]):
            return UNKNOWN
        out = vals[0]
        for v in vals[1:]:
            out = {"+": out + v, "-": out - v, "*": out * v, "/": out / v if op == "/" else 0,
                   "min": min(out, v), "max": max(out, v)}[op]
        return out
    if op in COMPARE:
        a, b = vals
        return {"<=": a <= b, "<": a < b, ">=": a >= b, ">": a > b, "==": a == b, "!=": a != b}[op]
    if op == "contains":
        return any(str(x).lower() == str(vals[1]).lower() for x in vals[0])
    raise DSLError(f"op not allowed: {op!r}")


def references(expr, out=None):
    """(part, column) pairs an expression reads; ('flight', '*') etc. for booked checks."""
    out = set() if out is None else out
    if isinstance(expr, list) and expr and isinstance(expr[0], str):
        if expr[0] == "attr":
            out.add((expr[1], expr[2]))
        elif expr[0] == "booked":
            out.add((expr[1], "*"))
        elif expr[0] == "no_overlap":
            out |= {("meeting", "start"), ("meeting", "end"), ("meeting", "day"), ("busy", "*")}
        else:
            for a in expr[1:]:
                references(a, out)
    return out


def dependencies(program):
    """Constraint id -> set of (part, column) it reads. Drives 'touches' and the affected subset."""
    return {c["id"]: references(c["expr"]) for c in program.get("constraints", [])}


# -- events (abstain rules) ------------------------------------------------------------------------------------------

def leaf_events(event):
    return [e for sub in event.get("events", [event]) for e in leaf_events(sub)] if event.get("kind") == "composite" \
        else [event]


def _on_booked(e, plan):
    if e.get("part") == "flight":
        return e.get("row") in (plan.get("flight") or {}).values()
    return e.get("part") in ("hotel", "dinner") and e.get("row") == plan.get(e["part"])


def eval_event(expr, event, plan):
    op, args = expr[0], expr[1:]
    if op == "and":
        return all(eval_event(a, event, plan) for a in args)
    if op == "or":
        return any(eval_event(a, event, plan) for a in args)
    if op == "not":
        return not eval_event(args[0], event, plan)
    if op == "implies":
        return (not eval_event(args[0], event, plan)) or eval_event(args[1], event, plan)
    leaves = leaf_events(event)
    if op == "event_kind":
        return any(e["kind"] == args[0] for e in leaves)
    if op == "event_on_booked":
        return any(_on_booked(e, plan) for e in leaves)
    if op == "event_touches":
        return any(e.get("part") == args[0] and _on_booked(e, plan)
                   and (len(args) == 1 or e.get("column") in (args[1], None)) for e in leaves)
    raise DSLError(f"op not allowed in event rule: {op!r}")


def verdict(program, world, event=None):
    """Three-way verdict (V / B / A codes from calibrate) of a validated program on the post-event world."""
    if event is not None and any(eval_event(a["when"], event, world["plan"]) for a in program.get("abstain", [])):
        return A
    vals = [evaluate(c["expr"], world) for c in program.get("constraints", [])]
    if any(v is False for v in vals):
        return B
    return V if all(v is True for v in vals) else A
