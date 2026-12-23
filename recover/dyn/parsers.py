"""Allowlisted value parsers and the typed constraint engine shared by the catalog validator, the tools and the checker.

A catalog names a parser for each attribute, either as a string ("number") or as an object with parameters
({"name": "prefixed_list", "sep": "&", "prefix": "No "}). Only the parsers below exist; parameters are short literal
strings. Model output is data that selects among these functions; it is never executed.

Types and the comparisons each allows:
  num, duration (minutes)   at_most, at_least, equals
  time (minutes after 0:00) at_most (by / before), at_least (after)
  date (ISO text)           at_most, at_least, equals
  str                       equals, one_of, not_one_of, contains, not_contains     (case-insensitive)
  set                       includes (all given), excludes (none given), includes_any
A value that cannot be parsed is unknown, and a constraint on an unknown value fails: a hard limit that cannot be
verified is not met.
"""
import math
import re

TYPES = ("num", "duration", "time", "date", "str", "set")
OPS = {"num": ("at_most", "at_least", "equals"), "duration": ("at_most", "at_least", "equals"),
       "time": ("at_most", "at_least"), "date": ("at_most", "at_least", "equals"),
       "str": ("equals", "one_of", "not_one_of", "contains", "not_contains"),
       "set": ("includes", "excludes", "includes_any")}
PARSER_TYPE = {"number": "num", "duration_minutes": "duration", "time_hhmm": "time", "date": "date", "text": "str",
               "category": "str", "list": "set", "prefixed_list": "set"}
PARAMS = {"list": ("sep",), "prefixed_list": ("sep", "prefix")}
MAX_PARAM_LEN = 12

_NUM = re.compile(r"^[$€£]?\s*(-?(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|-?\.\d+)\s*[A-Za-z%/ ]{0,12}$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})(?::\d{2})?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DUR = re.compile(r"(\d+(?:\.\d+)?)\s*(days?|d|hours?|hrs?|h|minutes?|mins?|m)\b", re.IGNORECASE)
_DUR_UNIT = {"d": 1440, "h": 60, "m": 1}


class ParserError(ValueError):
    pass


def is_null(x):
    return x is None or (isinstance(x, float) and math.isnan(x)) or (isinstance(x, str) and x.strip() in ("", "nan", "NaN"))


def number(x):
    if is_null(x):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    m = _NUM.match(str(x).strip())
    return float(m.group(1).replace(",", "")) if m else None


def time_hhmm(x):
    if is_null(x):
        return None
    m = _TIME.match(str(x).strip())
    if not m or int(m.group(1)) > 24 or int(m.group(2)) > 59:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def duration_minutes(x):
    """'10 hours 55 mins', '1 day 2 hours', '1 hours 5 minutes', '45 mins' -> minutes. A bare number is minutes."""
    if is_null(x):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip()
    parts = _DUR.findall(s)
    if not parts:
        return number(s)
    if _DUR.sub("", s).strip(" ,and"):          # leftover text that is not a duration
        return None
    return float(sum(float(v) * _DUR_UNIT[u[0].lower()] for v, u in parts))


def date(x):
    if is_null(x):
        return None
    s = str(x).strip()[:10]
    return s if _DATE.match(s) else None


def text(x):
    return None if is_null(x) else str(x).strip()


def split_list(x, sep):
    if is_null(x) or str(x).strip() == "None":
        return []
    return [t.strip() for t in str(x).split(sep) if t.strip()]


def prefixed_list(x, sep, prefix):
    """'No smoking & No parties' with sep '&', prefix 'No ' -> ['smoking', 'parties']; empty or 'None' -> []."""
    out = []
    for t in split_list(x, sep):
        out.append(t[len(prefix):].strip() if t.lower().startswith(prefix.lower()) else t)
    return out


def spec_of(parser):
    """Normalize a parser spec to (name, params); raise ParserError if it is not allowlisted."""
    if isinstance(parser, str):
        name, params = parser, {}
    elif isinstance(parser, dict):
        name, params = parser.get("name"), {k: v for k, v in parser.items() if k != "name"}
    else:
        raise ParserError(f"parser must be a name or an object, got {type(parser).__name__}")
    if name not in PARSER_TYPE:
        raise ParserError(f"unknown parser {name!r}; allowed: {', '.join(PARSER_TYPE)}")
    need = set(PARAMS.get(name, ()))
    if set(params) != need:
        raise ParserError(f"parser {name!r} takes exactly {sorted(need) or 'no parameters'}, got {sorted(params)}")
    for k, v in params.items():
        if not isinstance(v, str) or not v or len(v) > MAX_PARAM_LEN:
            raise ParserError(f"parser {name!r} parameter {k!r} must be a short non-empty string")
    return name, params


def parse(parser, x):
    name, p = spec_of(parser)
    if name == "number":
        return number(x)
    if name == "duration_minutes":
        return duration_minutes(x)
    if name == "time_hhmm":
        return time_hhmm(x)
    if name == "date":
        return date(x)
    if name in ("text", "category"):
        return text(x)
    if name == "list":
        return split_list(x, p["sep"])
    return prefixed_list(x, p["sep"], p["prefix"])


def coerce(typ, value):
    """A constraint's comparison value, in the attribute's type (lists for one_of / set ops)."""
    if isinstance(value, (list, tuple)):
        return [coerce(typ, v) for v in value]
    if typ == "num":
        return number(value)
    if typ == "duration":
        return duration_minutes(value)
    if typ == "time":
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1440:
            return int(value)        # a bare number is minutes after midnight (the unit catalogs may state)
        return time_hhmm(value)
    if typ == "date":
        return date(value)
    return text(value)


def _low(v):
    return v.lower() if isinstance(v, str) else v


def compare(typ, op, got, want):
    """True / False for a parsed row value `got` against a coerced constraint value `want`."""
    if op not in OPS.get(typ, ()):
        raise ParserError(f"comparison {op!r} is not defined for type {typ!r}")
    if typ == "set":
        have = {_low(t) for t in (got or [])}
        want = [_low(w) for w in (want if isinstance(want, list) else [want]) if w is not None]
        if op == "includes":
            return all(w in have for w in want)
        if op == "excludes":
            return not any(w in have for w in want)
        return any(w in have for w in want)
    if got is None:
        return False
    if typ == "str":
        g = got.lower()
        ws = [_low(w) for w in (want if isinstance(want, list) else [want]) if w is not None]
        if op == "equals":
            return bool(ws) and g == ws[0]
        if op == "one_of":
            return g in ws
        if op == "not_one_of":
            return g not in ws
        if op == "contains":
            return any(w in g for w in ws)
        return not any(w in g for w in ws)
    if want is None or isinstance(want, list):
        return False
    if op == "at_most":
        return got <= want
    if op == "at_least":
        return got >= want
    return got == want
