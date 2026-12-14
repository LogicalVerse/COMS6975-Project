"""Open-requirement travel generator: hidden spec, rendered conversation and gold program.

Each conversation books a subset of {flight, hotel, dinner} for 2-3 travelers and carries 2-5 requirements drawn from
catalog-grounded kinds, each firm, flexible with a fallback, or a preference only (no hard limit). Requirements are
generated so that a randomly drawn reference plan satisfies every hard limit (feasibility by construction); the
booked plan is the independent oracle's cheapest valid plan, which may differ.

Language phenomena: requirements relayed by another traveler, a later session revising an earlier statement (the
latest statement holds), hedged statements whose strength is genuinely ambiguous (the hidden truth is drawn at
random, so no reader can be sure), and conflicts on the shared hotel where the flexible side yields.

Two independent template families render the same spec ("A" for train/dev/calibration, "B" for the final split), so
final-split wording is unseen. Held-out kinds and the new catalog attribute appear only on final-side tasks.
"""
import copy
import random

from recover.multi.common import rng_for, sha_text
from recover.sem.catalog import NIGHTS, RULE_WORDS
from recover.tasks.spec import to_hhmm

NAMES = ["Ana", "Ben", "Chloe", "Dev", "Elena", "Farid", "Grace", "Hugo", "Iris", "Jonas", "Keiko", "Luis", "Mira",
         "Noah", "Omar", "Priya", "Quinn", "Rosa", "Sven", "Tara"]
KINDS = {   # kind -> (part, per traveler?, numeric?)
    "arrive_by": ("flight", True, True), "depart_after": ("flight", True, True),
    "flight_price_max": ("flight", True, True), "total_budget": (None, True, True),
    "night_price_max": ("hotel", False, True), "room_type": ("hotel", False, False),
    "house_rule": ("hotel", False, False), "rule_require": ("hotel", False, False),
    "hotel_rating_min": ("hotel", False, True), "cuisine_avoid": ("dinner", False, False),
    "cuisine_include": ("dinner", False, False), "dinner_cost_max": ("dinner", False, True),
    "restaurant_rating_min": ("dinner", False, True), "same_flight": ("flight", False, False),
}
HELDOUT_KINDS = {"depart_after", "cuisine_include", "same_flight"}     # supported kinds seen only on the final side
NEW_ATTR_KINDS = {"hotel_rating_min"}                                  # reads an attribute absent from train catalog
TRAIN_KINDS = sorted(set(KINDS) - HELDOUT_KINDS - NEW_ATTR_KINDS)
PART_SETS = [("flight",), ("hotel",), ("dinner",), ("flight", "hotel"), ("flight", "dinner"), ("hotel", "dinner"),
             ("flight", "hotel", "dinner")]
P_HEDGE, P_RELAY, P_REVISE, P_CONFLICT = 0.15, 0.25, 0.15, 0.2


def hard_limit(req):
    """The hard limit a requirement imposes, or None (preference, or flexible with no fallback)."""
    if req["strength"] == "firm":
        return req["value"]
    if req["strength"] == "flexible":
        return req["limit"]
    return None


# -- spec generation -------------------------------------------------------------------------------------------------

def _structural_ok(plan, task, n, nights):
    h = {x["id"]: x for x in task["hotels"]}.get(plan.get("hotel"))
    return h is None or (h["max_occ"] >= n and h["min_nights"] <= nights)


def _reference_plan(task, names, parts, nights, rng, same_flight):
    for _ in range(200):
        plan = {"flight": None, "hotel": None, "dinner": None}
        if "flight" in parts:
            fl = rng.choice(task["flights"])["id"]
            plan["flight"] = {t: (fl if same_flight else rng.choice(task["flights"])["id"]) for t in names}
        if "hotel" in parts:
            plan["hotel"] = rng.choice(task["hotels"])["id"]
        if "dinner" in parts:
            plan["dinner"] = rng.choice(task["restaurants"])["id"]
        if _structural_ok(plan, task, len(names), nights):
            return plan
    return None


def traveler_total(plan, tables, who, scope, nights, n):
    """Traveler's share over `scope`: own flight + equal hotel share for the stay + dinner cost per person.
    A booked row that no longer exists (cancelled) makes the total undefined: returned as infinity."""
    tot = 0.0
    if "flight" in scope and plan.get("flight"):
        f = tables["flights"].get((plan["flight"] or {}).get(who))
        tot += f["price"] if f else float("inf")
    if "hotel" in scope and plan.get("hotel"):
        h = tables["hotels"].get(plan["hotel"])
        tot += h["price"] * nights / n if h else float("inf")
    if "dinner" in scope and plan.get("dinner"):
        r = tables["restaurants"].get(plan["dinner"])
        tot += r["cost"] if r else float("inf")
    return tot


def _round(x, step):
    return int(round(x / step) * step)


MONEY_KINDS = ("total_budget", "flight_price_max", "night_price_max", "dinner_cost_max")


def _numeric_values(kind, ref, rng):
    """(hard limit the reference plan satisfies, stricter preferred value) around the reference quantity `ref`."""
    if kind == "arrive_by":
        lim = ref + rng.choice([0, 15, 30, 45, 60, 90])
        return lim, lim - rng.choice([30, 60, 90])
    if kind == "depart_after":
        lim = ref - rng.choice([0, 15, 30, 60])
        return lim, lim + rng.choice([30, 60, 90])
    if kind in ("hotel_rating_min", "restaurant_rating_min"):
        lim = max(0.0, round(ref - rng.choice([0, 0.2, 0.5, 1.0]), 1))
        return lim, round(min(5.0, lim + 0.5), 1)
    step = 5 if ref < 200 else 10
    lim = _round(ref * rng.uniform(1.0, 1.35) + step, step)
    return lim, _round(lim * rng.uniform(0.8, 0.95), step)


def _make_req(kind, who, plan, task, tables, names, parts, nights, rng, strength):
    part, per, numeric = KINDS[kind]
    req = {"kind": kind, "who": who, "strength": strength, "value": None, "limit": None, "scope": None}
    h = tables["hotels"].get(plan.get("hotel")) if plan.get("hotel") else None
    r = tables["restaurants"].get(plan.get("dinner")) if plan.get("dinner") else None
    f = tables["flights"].get((plan.get("flight") or {}).get(who)) if plan.get("flight") else None
    if kind == "total_budget":
        req["scope"] = sorted(parts)
        ref = traveler_total(plan, tables, who, parts, nights, len(names))
    elif numeric:
        ref = {"arrive_by": f and f["arr"], "depart_after": f and f["dep"], "flight_price_max": f and f["price"],
               "night_price_max": h and h["price"], "hotel_rating_min": h and h["rating"],
               "dinner_cost_max": r and r["cost"], "restaurant_rating_min": r and r["rating"]}[kind]
    if numeric:
        lim, preferred = _numeric_values(kind, ref, rng)
        if strength == "flexible":
            req["value"], req["limit"] = preferred, lim       # hard limit is the fallback
        else:
            req["value"] = lim                                # firm: hard; preference: no hard limit
        return req
    if kind == "room_type":
        req["value"] = h["room_type"]
        req["limit"] = rng.choice([x for x in ("Entire home/apt", "Private room") if x != h["room_type"]] or
                                  ["Private room"])
        return req
    if kind == "house_rule":
        allowed = [w for w in RULE_WORDS if w not in h["rules"]]
        if not allowed:
            return None
        req["value"] = rng.choice(allowed)
        return req
    if kind == "rule_require":
        forbidden = [w for w in ("smoking", "pets", "parties") if w in h["rules"]]
        if not forbidden:
            return None
        req["value"] = rng.choice(forbidden)
        return req
    if kind == "cuisine_avoid":
        pool = sorted({c for x in task["restaurants"] for c in x["cuisines"]} - set(r["cuisines"]))
        if not pool:
            return None
        req["value"] = rng.choice(pool)
        return req
    if kind == "cuisine_include":
        req["value"] = rng.choice(r["cuisines"])
        return req
    if kind == "same_flight":
        other = [x for x in names if x != who]
        req["value"] = rng.choice(other)
        return req
    raise ValueError(kind)


def generate_spec(task, seed, side=None):
    """Hidden spec for one conversation on `task`. Returns None if the draw cannot be made feasible."""
    from recover.sem.catalog import tables_of
    from recover.sem.checker import check, oracle
    rng = rng_for("sem-spec", task["task_id"], seed)
    side = side or task["side"]
    n = 3 if rng.random() < 0.3 else 2
    names = rng.sample(NAMES, n)
    parts = list(rng.choice(PART_SETS))
    nights = rng.choice(NIGHTS) if "hotel" in parts else 1
    pool = TRAIN_KINDS if side != "final" else sorted(KINDS)
    pool = [k for k in pool if KINDS[k][0] is None or KINDS[k][0] in parts]
    if "flight" not in parts or n < 2:
        pool = [k for k in pool if k != "same_flight"]
    want = rng.randint(2, 5)
    kinds = [rng.choice(pool) for _ in range(want)]
    same = "same_flight" in kinds
    tables = tables_of(task)
    plan = _reference_plan(task, names, parts, nights, rng, same)
    if plan is None:
        return None
    reqs, seen = [], set()
    for kind in kinds:
        per = KINDS[kind][1]
        who = rng.choice(names)
        key = (kind, who if per else None)
        if key in seen:
            continue
        roll = rng.random()
        strength = "firm" if roll < 0.45 else ("flexible" if roll < 0.75 else "preference")
        if not KINDS[kind][2] and strength == "flexible" and kind != "room_type":
            strength = "preference"
        req = _make_req(kind, who, plan, task, tables, names, parts, nights, rng, strength)
        if req is None:
            continue
        seen.add(key)
        req.update(id=f"q{len(reqs) + 1}", hedged=False, relayed_by=None, session=rng.choice([1, 2]),
                   revised_from=None)
        if rng.random() < P_HEDGE and req["strength"] != "flexible":
            req["hedged"] = True                          # ambiguous wording: the truth is drawn at random
            req["strength"] = rng.choice(["firm", "preference"])
        if rng.random() < P_RELAY and n > 1:
            req["relayed_by"] = rng.choice([x for x in names if x != req["who"]])
        if kind in MONEY_KINDS and rng.random() < P_REVISE:
            req["revised_from"] = _round(req["value"] * rng.uniform(0.7, 0.9), 5)   # stale, stricter earlier value
            req["session"] = 2
        reqs.append(req)
    if not reqs:
        return None
    spec = {"travelers": names, "parts": parts, "nights": nights, "reqs": reqs, "task_id": task["task_id"],
            "side": side, "family": "B" if side == "final" else "A"}
    if rng.random() < P_CONFLICT and "hotel" in parts:
        _add_conflict(spec, plan, tables, rng)
    if not check(plan, spec, tables)["valid"]:
        return None                                       # reference plan must satisfy every hard limit
    booked = oracle(spec, tables)
    if booked is None:
        return None
    spec["plan"] = booked
    return spec


def _add_conflict(spec, plan, tables, rng):
    """A pair of opposite statements about the shared hotel's smoking or pet rule; the plan-compatible side is firm,
    the other a preference (it yields)."""
    h = tables["hotels"][plan["hotel"]]
    word = rng.choice(["smoking", "pets"])
    a, b = rng.sample(spec["travelers"], 2) if len(spec["travelers"]) > 1 else (spec["travelers"][0],) * 2
    allowed = word not in h["rules"]
    firm_kind, soft_kind = ("house_rule", "rule_require") if allowed else ("rule_require", "house_rule")
    base = {"value": word, "limit": None, "scope": None, "hedged": False, "relayed_by": None, "revised_from": None}
    k = len(spec["reqs"])
    spec["reqs"] += [dict(base, id=f"q{k + 1}", kind=firm_kind, who=a, strength="firm", session=1, conflict=True),
                     dict(base, id=f"q{k + 2}", kind=soft_kind, who=b, strength="preference", session=2,
                          conflict=True)]


# -- rendering -------------------------------------------------------------------------------------------------------

def _fmt(kind, v):
    if v is None:
        return ""
    if kind in ("arrive_by", "depart_after"):
        return to_hhmm(v)
    if kind in ("hotel_rating_min", "restaurant_rating_min"):
        return f"{v:g}"
    if isinstance(v, (int, float)):
        return f"${int(v)}"
    return str(v)


SUBJ = {   # kind -> phrase about the requirement's object (family A, family B)
    "arrive_by": ("land by {v}", "be on the ground no later than {v}"),
    "depart_after": ("leave after {v}", "not take off before {v}"),
    "flight_price_max": ("pay at most {v} for my flight", "keep my ticket at or under {v}"),
    "total_budget": ("keep my total ({scope}) under {v}", "spend no more than {v} all in ({scope})"),
    "night_price_max": ("keep the place under {v} a night", "not pay above {v} per night for the stay"),
    "room_type": ("have a {v} listing", "book a listing of type {v}"),
    "house_rule": ("stay somewhere that allows {v}", "have a place where {v} is permitted"),
    "rule_require": ("stay somewhere with no {v}", "have a listing that forbids {v}"),
    "hotel_rating_min": ("have a place rated at least {v}", "only consider listings scoring {v} or higher"),
    "cuisine_avoid": ("avoid places serving {v}", "stay away from restaurants with {v} on the menu"),
    "cuisine_include": ("eat somewhere serving {v}", "pick a restaurant that has {v}"),
    "dinner_cost_max": ("keep dinner under {v} per person", "spend at most {v} a head on dinner"),
    "restaurant_rating_min": ("eat somewhere rated {v} or better", "go to a restaurant scoring at least {v}"),
    "same_flight": ("be on the same flight as {v}", "fly together with {v}"),
}
STRENGTH = {   # strength -> (family A, family B) frames; {x} = subject phrase
    "firm": ("I must {x}, no exceptions.", "It is non-negotiable that I {x}."),
    "pref": ("It would be nice to {x}, but it's not essential.", "If possible I'd like to {x}; no big deal otherwise."),
    "hedge": ("I'd rather {x}.", "I'd prefer to {x}, honestly."),
    "flex": ("Ideally I'd {x}, but {fb} would still work.", "My target is to {x}; worst case {fb} is acceptable."),
}
FALLBACK = {"arrive_by": "landing by {f}", "depart_after": "leaving after {f}", "room_type": "a {f}",
            "hotel_rating_min": "a {f} rating", "restaurant_rating_min": "a {f} rating"}
RELAY = ("{who} asked me to pass this on: ", "Passing along a note from {who}: ")
REVISE = ("Update on my earlier message: ", "Correction to what I said before: ")


def _statement(req, fam, value=None):
    kind = req["kind"]
    v = _fmt(kind, req["value"] if value is None else value)
    x = SUBJ[kind][fam].format(v=v, scope=", ".join(req["scope"] or []))
    if req["hedged"]:
        frame = STRENGTH["hedge"][fam]
    elif req["strength"] == "firm":
        frame = STRENGTH["firm"][fam]
    elif req["strength"] == "flexible":
        f = _fmt(kind, req["limit"])
        fb = FALLBACK.get(kind, "{f}").format(f=f)
        frame = STRENGTH["flex"][fam].replace("{fb}", fb)
    else:
        frame = STRENGTH["pref"][fam]
    text = frame.format(x=x)
    if req["relayed_by"]:
        who = req["who"]
        text = (text.replace("I must", f"{who} must").replace(" I ", f" {who} ").replace(" my ", f" {who}'s ")
                .replace("I'd", f"{who} would"))
        text = RELAY[fam].format(who=who) + text
    return text


def render(spec):
    """Conversation as a list of messages {id, session, speaker, text, about}. Trip details come first."""
    fam = 0 if spec["family"] == "A" else 1
    names, parts = spec["travelers"], spec["parts"]
    want = {"flight": "flights", "hotel": f"a place to stay for {spec['nights']} night(s)", "dinner": "one group dinner"}
    intro = (f"Hi, we're {', '.join(names[:-1])} and {names[-1]}. We need {' and '.join(want[p] for p in parts)}."
             if fam == 0 else
             f"Planning for {len(names)} of us ({', '.join(names)}): please book {', '.join(want[p] for p in parts)}.")
    msgs = [{"session": 1, "speaker": names[0], "text": intro, "about": None}]
    for req in sorted(spec["reqs"], key=lambda q: (q["session"], q["id"])):
        speaker = req["relayed_by"] or req["who"]
        if req["revised_from"] is not None:
            msgs.append({"session": 1, "speaker": speaker, "text": _statement(req, fam, req["revised_from"]),
                         "about": req["id"]})
            msgs.append({"session": 2, "speaker": speaker, "text": REVISE[fam] + _statement(req, fam),
                         "about": req["id"]})
        else:
            msgs.append({"session": req["session"], "speaker": speaker, "text": _statement(req, fam),
                         "about": req["id"]})
    msgs.sort(key=lambda m: m["session"])
    for i, m in enumerate(msgs):
        m["id"] = f"m{i + 1}"
    return msgs


def conversation_text(msgs):
    return "\n".join(f"[Session {m['session']}] {m['speaker']}: {m['text']}" for m in msgs)


# -- gold program (tests only: it reads the hidden spec) --------------------------------------------------------------

def requirement_expr(req, parts, travelers, nights):
    """DSL constraint for one requirement's hard limit, or None if it imposes none."""
    lim = hard_limit(req)
    kind, who = req["kind"], req["who"]
    if lim is None and req["strength"] != "firm":
        return None
    if kind == "arrive_by":
        return ["<=", ["attr", "flight", "arr", who], ["const", lim]]
    if kind == "depart_after":
        return [">=", ["attr", "flight", "dep", who], ["const", lim]]
    if kind == "flight_price_max":
        return ["<=", ["attr", "flight", "price", who], ["const", lim]]
    if kind == "total_budget":
        terms = []
        scope = [p for p in req["scope"] if p in parts]
        if "flight" in scope:
            terms.append(["attr", "flight", "price", who])
        if "hotel" in scope:
            terms.append(["/", ["*", ["attr", "hotel", "price"], ["nights"]], ["n_travelers"]])
        if "dinner" in scope:
            terms.append(["attr", "dinner", "cost"])
        total = terms[0] if len(terms) == 1 else ["+", *terms]
        return ["<=", total, ["const", lim]]
    if kind == "night_price_max":
        return ["<=", ["attr", "hotel", "price"], ["const", lim]]
    if kind == "room_type":
        allowed = [req["value"]] + ([req["limit"]] if req["strength"] == "flexible" and req["limit"] else [])
        return ["or", *[["==", ["attr", "hotel", "room_type"], ["const", t]] for t in allowed]]
    if kind == "house_rule":
        return ["not", ["contains", ["attr", "hotel", "rules"], ["const", req["value"]]]]
    if kind == "rule_require":
        return ["contains", ["attr", "hotel", "rules"], ["const", req["value"]]]
    if kind == "hotel_rating_min":
        return [">=", ["attr", "hotel", "rating"], ["const", lim]]
    if kind == "cuisine_avoid":
        return ["not", ["contains", ["attr", "dinner", "cuisines"], ["const", req["value"]]]]
    if kind == "cuisine_include":
        return ["contains", ["attr", "dinner", "cuisines"], ["const", req["value"]]]
    if kind == "dinner_cost_max":
        return ["<=", ["attr", "dinner", "cost"], ["const", lim]]
    if kind == "restaurant_rating_min":
        return [">=", ["attr", "dinner", "rating"], ["const", lim]]
    if kind == "same_flight":
        return ["==", ["attr", "flight", "id", who], ["attr", "flight", "id", req["value"]]]
    raise ValueError(kind)


def structural_exprs(parts, travelers):
    out = []
    if "flight" in parts:
        out += [["booked", "flight", t] for t in travelers]
    if "hotel" in parts:
        out += [["booked", "hotel"], [">=", ["attr", "hotel", "max_occ"], ["n_travelers"]],
                ["<=", ["attr", "hotel", "min_nights"], ["nights"]]]
    if "dinner" in parts:
        out.append(["booked", "dinner"])
    return out


def program_from_reqs(reqs, parts, travelers, nights, abstain=()):
    """Program from (possibly wrong) requirement records: structural constraints + one per hard requirement."""
    cons = [{"id": f"s{i + 1}", "req": None, "expr": e} for i, e in enumerate(structural_exprs(parts, travelers))]
    for q in reqs:
        e = requirement_expr(q, parts, travelers, nights)
        if e is not None:
            cons.append({"id": f"c_{q['id']}", "req": q["id"], "expr": e})
    return {"travelers": list(travelers), "parts": list(parts), "nights": nights,
            "requirements": [{k: q.get(k) for k in ("id", "who", "kind", "strength", "value", "limit", "scope")}
                             for q in reqs],
            "constraints": cons, "abstain": list(abstain)}


def gold_program(spec):
    return program_from_reqs(spec["reqs"], spec["parts"], spec["travelers"], spec["nights"])


def world(spec, tables, plan=None, travelers=None):
    return {"plan": plan or spec["plan"], "tables": tables, "nights": spec["nights"],
            "travelers": travelers or spec["travelers"]}


def conversation_id(spec, seed):
    return "c-" + sha_text(f"{spec['task_id']}:{seed}")[:12]


def generate(task, seed, side=None, attempts=20):
    """A feasible spec with its rendered conversation, or None after `attempts` draws."""
    for k in range(attempts):
        spec = generate_spec(task, f"{seed}:{k}", side)
        if spec is not None:
            spec["conversation"] = render(spec)
            spec["conv_id"] = conversation_id(spec, seed)
            return spec
    return None


def clone(spec):
    return copy.deepcopy(spec)
