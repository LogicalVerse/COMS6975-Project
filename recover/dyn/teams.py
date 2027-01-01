"""Pass 6 teams: the same three agents (Search -> Planner -> Verifier) on the same catalog-driven tools.

  generic      (systems B = Fixed+, and E0) the Search Agent itself writes PARTS and REQUIREMENTS from the conversation
  specialized  (systems D and E) the reader's PARTS and REQUIREMENTS lines come with the request; the team uses them
               as given and may change them only on the tools' "way back" diagnostics, citing the conversation

Every system gets: the catalog's menu in its prompts, raw access to every table through the context file, the
zero-option diagnostics, and one fresh retry when a run ends without a plan. What differs is only the catalog (auto,
reference or generated) and who writes the request's schema (the team or the reader).

The AUTO catalog (Fixed+) is derived by code from the data profile: every table is a part, every column an attribute
with the parser its profiled kind implies and every comparison its type allows; the three parts pass 5 already knew
keep pass 5's hand-written semantics (one flight per traveler; who pays what). It has no model-written names, meanings
or phrases, and nothing about the two tables pass 5 never used beyond what the profile shows.
"""
import json
import os
import re
import tempfile
import threading

from recover import config
from recover.dyn import parsers as P
from recover.multi.common import sha_text
from recover.runtime.mas import CheckpointableMAS

HERE = os.path.dirname(__file__)
CONTEXT_ROOT = config.TABLE_DIR / "pass6"
OLD = {   # pass 5's hand-written semantics for the parts it handled (recover/multi/general.py: total())
    "flights": {"per": "traveler", "cost": {"column": "Price", "parser": "number", "unit": "USD per traveler",
                                            "basis": "per_traveler"}},
    "accommodations": {"cost": {"column": "price", "parser": "number", "unit": "USD per night for the listing",
                                "basis": "shared_per_night"}},
    "restaurants": {"cost": {"column": "Average Cost", "parser": "number", "unit": "USD per person",
                             "basis": "per_person"}},
}
KIND_PARSER = {"number": "number", "time": "time_hhmm", "duration": "duration_minutes", "date": "date", "text": "text"}
MAX_VALUES = 60


def _ident(s):
    return re.sub(r"[^a-z0-9]+", "_", str(s).lower()).strip("_")


def raw_note(column):
    """Fixed+'s description of a column: how the raw data looks, copied from the profile by code (no model and no
    interpretation). Added 2026-12-23 after Gate 2 on development: without it the bare item list ("pets, smoking")
    hid that the data stores prohibitions ("No pets")."""
    bits = []
    if column.get("kind") == "list" and column.get("prefix"):
        bits.append(f"each item is stored in the data as '{column['prefix']}<item>'")
    examples = [str(e) for e in column.get("examples") or []][:3]
    if examples:
        bits.append("raw values look like " + " | ".join(repr(e) for e in examples))
    return "; ".join(bits)


def auto_catalog(profile):
    """Fixed+'s catalog, from the profile alone (no model)."""
    parts = []
    for t in profile["tables"]:
        attrs = []
        for c in t["columns"]:
            kind = c.get("kind")
            if kind == "row_index" or c.get("null_rate", 0) >= 1.0:
                continue
            a = {"name": _ident(c["name"]), "column": c["name"]}
            if kind == "list":
                items = [x[0] for x in c.get("top_items") or []]
                a["parser"] = ({"name": "prefixed_list", "sep": c["sep"], "prefix": c["prefix"]} if c.get("prefix")
                               else {"name": "list", "sep": c["sep"]})
                a["type"] = "set"
                if items and c.get("item_count", 99) <= MAX_VALUES:
                    a["values"] = items
            elif kind == "category" and c.get("distinct", 99) <= MAX_VALUES:
                a.update(parser="category", type="str", values=[x[0] for x in c.get("top") or []])
            else:
                a["parser"] = KIND_PARSER.get(kind, "text")
                a["type"] = P.PARSER_TYPE[a["parser"]]
            a["ops"] = list(P.OPS[a["type"]])
            if c.get("unit"):
                a["unit"] = c["unit"]
            if raw_note(c):
                a["meaning"] = raw_note(c)
            attrs.append(a)
        old = OLD.get(t["table"], {})
        parts.append({"name": _ident(t["table"]), "table": t["table"], "label": t["table"], "phrases": [t["table"]],
                      "per": old.get("per", "group"), "count": 1, "scope": [], "cost": old.get("cost"),
                      "attributes": attrs})
    return {"parts": parts, "notes": []}


# -- prompts -----------------------------------------------------------------------------------------------------------

TYPE_HINT = {"num": "number", "duration": "minutes", "time": "HH:MM", "date": "YYYY-MM-DD", "str": "text",
             "set": "list of items"}
BASIS = {"per_traveler": "each traveler pays their own row", "per_person": "per person: each traveler pays it",
         "shared_per_night": "per night for the group, split between travelers",
         "shared_total": "for the group, split between travelers", "none": "no cost"}


def menu(catalog):
    lines = []
    for p in catalog["parts"]:
        per = "one row per traveler" if p.get("per") == "traveler" else "shared by the group"
        lines.append(f"- {p['name']} ({p.get('label', p['name'])}; {per}; default {p.get('count', 1)} row(s))")
        c = p.get("cost")
        if c and c.get("basis") != "none":
            lines.append(f"    cost column {c['column']!r}: {BASIS.get(c['basis'], c['basis'])}")
        for a in p["attributes"]:
            extra = f"; values {', '.join(map(str, a['values'][:30]))}" if a.get("values") else ""
            unit = f"; unit {a['unit']}" if a.get("unit") else ""
            meaning = f" - {a['meaning']}" if a.get("meaning") else ""
            lines.append(f"    {a['name']} (column {a['column']!r}; {TYPE_HINT.get(a['type'], a['type'])}; "
                         f"{'/'.join(a['ops'])}{unit}{extra}){meaning}")
    for n in catalog.get("notes") or []:
        lines.append(f"note: {n}")
    return "\n".join(lines)


READ = ("Read the travelers' messages carefully: a part is booked only if they ask for it, and a limit is HARD only if "
        "it must hold (when a traveler gives a preferred value and a fallback they accept, the limit is the fallback; "
        "wishes are not limits).")
FORMATS = ('PARTS: {"<part>": <rows to book>, ...}\n'
           'REQUIREMENTS: {"<traveler>": {"max_total": <number or null>, "limits": [{"part": "<part>", "attribute": '
           '"<attribute>", "op": "<comparison>", "value": <value>}]}, ...}')
EXAMPLE = ("from recover.dyn.tools import show_options\nshow_options('<context path>', <PARTS object>, "
           "<REQUIREMENTS object>)")


SLOTS = {   # prompt text the equal-rounds optimizer may edit (optimize.py); everything else is fixed
    "specialized_who": ("The Schema Agent has already read the conversation: the input gives its PARTS and REQUIREMENTS "
                        "lines. Use them exactly as given. Change a line only if show_options finds no option and its "
                        "diagnostics point to a part or limit that the conversation shows the travelers did not ask for; "
                        "then say which, quote the conversation, and write the corrected line."),
    "generic_who": ("Decide from the conversation which parts to book and each traveler's hard limits, and write them "
                    "in exactly these two lines before anything else:"),
    "read": READ + (" Book ONLY the parts the travelers ask for; leave out anything they already have, do not need, or "
                    "will arrange themselves."),
}


def build_team(catalog, specialized, overrides=None):
    """The team spec for one system (constant across requests: per-request facts come in the input). `overrides`
    replaces SLOTS text (from experiments/pass6/prompts_<system>.json, written by optimize.py)."""
    slots = {**SLOTS, **(overrides or {})}
    m = menu(catalog)
    if specialized:
        who = slots["specialized_who"]
    else:
        who = slots["generic_who"] + "\n" + FORMATS + "\n" + slots["read"]
    search = ("You are the Booking Search Agent in a travel-booking team serving several travelers. " + who +
              "\nYou find complete bookings with code: `show_options(context, parts, requirements, k=5)` from "
              "`recover.dyn.tools` prints the cheapest bookings of exactly those parts that meet every traveler's limits "
              "and budget, each with a PLAN_JSON line. If nothing qualifies it reports which part or limit removes the "
              "options. Never invent rows. Each code block runs in a fresh Python process. A limit uses a part, an "
              "attribute and a comparison from this menu (times HH:MM, durations in minutes, money as numbers):\n" + m +
              "\nRepeat the PARTS and REQUIREMENTS lines in your final report.")
    planner = ("You are the Planner Agent. Choose one booking from the Booking Search Agent's most recent options; among "
               "valid options choose the cheapest (the first listed). Write it as one line: PLAN_JSON: <that option's "
               "PLAN_JSON, copied exactly>. If no option was listed, ask for a new search (transition to state 1) "
               "instead of guessing.")
    verifier = ("You are the Verifier Agent. You check the proposed plan with code: `check_booking(context, parts, plan, "
                "requirements)` from `recover.dyn.tools` checks that every part is booked with the right number of rows, "
                "every row meets each traveler's limits, every traveler is within budget, and nothing else is booked. "
                "Use the latest PARTS and REQUIREMENTS lines exactly. Never trust the plan's own claims. Each code block "
                "runs in a fresh Python process. When a check fails, say which traveler and which limit failed.")
    return {"agents": [
        {"agent_id": "0", "name": "Booking Search Agent", "system_prompt": search, "tools": ["code_interpreter"]},
        {"agent_id": "1", "name": "Planner Agent", "system_prompt": planner, "tools": []},
        {"agent_id": "2", "name": "Verifier Agent", "system_prompt": verifier, "tools": ["code_interpreter"]}],
        "states": {"states": [
            {"state_id": "1", "agent_id": "0", "instruction": ("Copy the PARTS and REQUIREMENTS lines from the input. "
             if specialized else "Write the PARTS and REQUIREMENTS lines. ") + "Then, in ONE code block, call "
             "show_options once, e.g.\n" + EXAMPLE + "\nand report the cheapest valid options.",
             "is_initial": True, "is_final": False, "listener": ["1", "2"]},
            {"state_id": "2", "agent_id": "1", "instruction": "Propose the plan from the latest search results as one "
             "line PLAN_JSON: {...}, with a short justification.", "is_initial": False, "is_final": False,
             "listener": ["0", "2"]},
            {"state_id": "3", "agent_id": "2", "instruction": "Verify the current plan: in ONE code block call "
             "check_booking with the context path, the PARTS object, the plan and the REQUIREMENTS object, e.g.\n"
             "from recover.dyn.tools import check_booking\ncheck_booking('<context path>', <PARTS object>, "
             "<plan object>, <REQUIREMENTS object>)", "is_initial": False, "is_final": False, "listener": ["0", "1"]},
            {"state_id": "4", "agent_id": "2", "instruction": "Submit the verified plan: write <|submit|> followed by "
             "PLAN_JSON: {...}.", "is_initial": False, "is_final": True, "listener": ["0", "1"]}],
            "transitions": [
                {"from_state": "1", "to_state": "2", "condition": "candidate bookings have been listed"},
                {"from_state": "2", "to_state": "3", "condition": "a complete booking has been proposed"},
                {"from_state": "2", "to_state": "1", "condition": "no listed option satisfies the requirements"},
                {"from_state": "3", "to_state": "4", "condition": "every check passes"},
                {"from_state": "3", "to_state": "2", "condition": "some check fails and the plan must be revised"},
                {"from_state": "3", "to_state": "1", "condition": "the plan uses a row that is not in the tables, or "
                 "the parts or limits must be corrected, so fresh options are needed"}]}}


def render_input(req, context_path, reading=None):
    lines = ["A group of travelers is asking for bookings. Book exactly what they ask for.",
             f"Request context file (the first argument of show_options and check_booking): {context_path}",
             f"Travelers: {', '.join(req['names'])}. Trip: {req['origin']} to {req['dest']} on {req['date']}; "
             f"{req['nights']} nights if they stay."]
    if reading is not None:
        lines += ["The Schema Agent's reading of this request:",
                  "PARTS: " + json.dumps(reading["parts"]),
                  "REQUIREMENTS: " + json.dumps(reading["requirements"])]
    lines += ["", "Conversation so far:"]
    lines += [f"[Session {e['session']}] {e['speaker']}: {e['text']}" for e in req["events"]]
    return "\n".join(lines)


def write_context(catalog, req):
    """The request context file at an opaque content-addressed path: catalog, each part's table, names, nights.
    Nothing hidden (no limits, parts or scores)."""
    tables = {p["name"]: req["tables"].get(p["table"]) for p in catalog["parts"] if req["tables"].get(p["table"])}
    body = json.dumps({"catalog": catalog, "tables": tables, "names": req["names"], "nights": req["nights"]},
                      sort_keys=True)
    path = CONTEXT_ROOT / f"{sha_text('pass6-context' + chr(10) + body)[:16]}.json"
    if not path.exists():           # threads may write the same file at once: each uses its own temp file
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.{threading.get_ident()}.tmp")
        tmp.write_text(body)
        os.chmod(tmp, 0o444)
        os.replace(tmp, path)
    return str(path)


def parse_plan(text):
    """The last PLAN_JSON object in the text, or {}."""
    dec = json.JSONDecoder()
    plan = {}
    for m in re.finditer(r"PLAN_JSON\s*:\s*", text or ""):
        try:
            obj, _ = dec.raw_decode(text, m.end())
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            plan = obj
    return plan


# -- sandbox -----------------------------------------------------------------------------------------------------------

_SANDBOX = []


def tool_env():
    """Agents' code sees only copies of parsers.py and tools.py: no keys, store, ledger, requests or checker."""
    if not _SANDBOX:
        root = tempfile.mkdtemp(prefix="recover_dyn_tools_")
        pkg = os.path.join(root, "recover", "dyn")
        os.makedirs(pkg)
        for d in (os.path.join(root, "recover"), pkg):
            open(os.path.join(d, "__init__.py"), "w").close()
        for name in ("parsers.py", "tools.py"):
            with open(os.path.join(HERE, name)) as f, open(os.path.join(pkg, name), "w") as g:
                g.write(f.read())
        _SANDBOX.append(root)
    return {"PATH": os.environ.get("PATH", ""), "PYTHONPATH": _SANDBOX[0], "PYTHONNOUSERSITE": "1",
            "LANG": os.environ.get("LANG", "C.UTF-8")}


class DynMAS(CheckpointableMAS):
    def __init__(self, spec, **kwargs):
        super().__init__(spec, **kwargs)
        from tools.code_executor import execute_code
        self.codeinterpreter = lambda code: execute_code(code, work_dir=self.workdir, env=tool_env())
