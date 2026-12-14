"""Dataset v2 language and targets, layered on the frozen v1 generator (domain.py is not modified).

v1 drew the hidden spec with `domain.generate_spec` and rendered every requirement with one fixed phrase per kind and
strength, and one fixed hedge frame. A regex could therefore detect every undetermined statement. v2 keeps the v1 spec
generator (same requirement kinds, strengths, hidden coin flip for undetermined statements, feasibility by construction)
and changes only:
  - language: two disjoint phrase banks (family A for train/dev/calib/test_id, family B held out), several phrasings
    per kind and strength, number and time formats, distractor chatter, varied relay and revision frames;
  - undetermined statements: four surface types (hedge, approximate amount, unsure relay, soft must), several phrasings
    each, so ambiguity is not marked by one phrase;
  - kind control: `kinds="train" | "heldout_kind" | "new_attr"` to build single-factor shift tests;
  - targets: the gold program (reads the hidden coin flip; a guesser's target) and the ABSTAIN target (gold for
    determined requirements, abstain rules on the parts of undetermined ones, plus the shared requirement-event rule).
"""
import random

from recover.sem import domain
from recover.sem.domain import HELDOUT_KINDS, KINDS, NEW_ATTR_KINDS, program_from_reqs
from recover.tasks.spec import to_hhmm

# -- phrase banks ----------------------------------------------------------------------------------------------------
# {v} value, {scope} parts; each entry is a verb phrase usable after "I need to", "I'd like to", etc.
SUBJ = {
    "A": {
        "arrive_by": ["land by {v}", "get in no later than {v}", "arrive before {v}"],
        "depart_after": ["leave after {v}", "not depart before {v}", "fly out later than {v}"],
        "flight_price_max": ["pay at most {v} for my flight", "keep my airfare under {v}", "spend no more than {v} on the ticket"],
        "total_budget": ["keep my total ({scope}) under {v}", "stay within {v} overall for {scope}", "not spend more than {v} in total on {scope}"],
        "night_price_max": ["keep the place under {v} a night", "pay no more than {v} per night", "find a stay below {v} nightly"],
        "room_type": ["have a {v} listing", "get a {v}", "book a {v} type of place"],
        "house_rule": ["stay somewhere that allows {v}", "have a place where {v} is fine", "book a stay that permits {v}"],
        "rule_require": ["stay somewhere with no {v}", "have a place that bans {v}", "be in a listing where {v} is not allowed"],
        "hotel_rating_min": ["have a place rated at least {v}", "stay somewhere scoring {v} or more", "pick a listing with a {v}+ rating"],
        "cuisine_avoid": ["avoid places serving {v}", "skip restaurants with {v}", "not eat anywhere that serves {v}"],
        "cuisine_include": ["eat somewhere serving {v}", "go to a place that has {v}", "have {v} on the menu"],
        "dinner_cost_max": ["keep dinner under {v} per person", "spend at most {v} a head on dinner", "have dinner below {v} each"],
        "restaurant_rating_min": ["eat somewhere rated {v} or better", "pick a restaurant with at least {v}", "go to a place scoring {v}+"],
        "same_flight": ["be on the same flight as {v}", "fly together with {v}", "travel on {v}'s flight"],
    },
    "B": {
        "arrive_by": ["touch down no later than {v}", "be at the destination by {v}"],
        "depart_after": ["have a departure after {v}", "not leave earlier than {v}"],
        "flight_price_max": ["cap my plane ticket at {v}", "see a fare of {v} at most"],
        "total_budget": ["hold everything ({scope}) to {v} max", "keep the whole bill for {scope} within {v}"],
        "night_price_max": ["cap lodging at {v} for each night", "see nightly rates of at most {v}"],
        "room_type": ["end up with a {v}", "reserve a {v} rental"],
        "house_rule": ["choose lodging where {v} is permitted", "make sure {v} is welcome at the place"],
        "rule_require": ["choose lodging that prohibits {v}", "make sure {v} is forbidden where we stay"],
        "hotel_rating_min": ["only take lodging reviewed at {v} or higher", "see guest scores of {v} or above"],
        "cuisine_avoid": ["steer clear of anything with {v}", "keep {v} off the dinner menu"],
        "cuisine_include": ["make sure dinner offers {v}", "pick a spot known for {v}"],
        "dinner_cost_max": ["cap dinner at {v} per head", "keep the meal at or under {v} per person"],
        "restaurant_rating_min": ["only dine at places reviewed {v} or better", "see a restaurant score of {v} minimum"],
        "same_flight": ["share a flight with {v}", "be booked alongside {v} in the air"],
    },
}
FRAMES = {   # strength -> frames; {x} subject phrase, {fb} fallback phrase
    "A": {
        "firm": ["I must {x}, no exceptions.", "I need to {x}. That's a hard requirement.", "Please make sure I {x}; it's non-negotiable."],
        "flex": ["Ideally I'd {x}, but {fb} would still work.", "I'd love to {x}; if not, {fb} is okay.", "Best case I {x}, worst case {fb}."],
        "pref": ["It would be nice to {x}, but it's not essential.", "If possible I'd {x}, no big deal otherwise.", "Bonus points if I can {x}."],
        "hedge": ["I'd rather {x}.", "I'd prefer to {x}, honestly.", "I kind of want to {x}."],
        "soft_must": ["I should probably {x}, I think.", "I'm fairly sure I need to {x}, but let's see.", "Maybe I have to {x}? Not 100% sure."],
    },
    "B": {
        "firm": ["Under no circumstances can I fail to {x}.", "It's mandatory that I {x}."],
        "flex": ["My aim is to {x}; at a pinch, {fb} is acceptable.", "Target: {x}. Fallback: {fb}."],
        "pref": ["A small wish: {x}, if it's easy.", "Not required, but I'd enjoy it if I could {x}."],
        "hedge": ["Leaning towards wanting to {x}.", "Kinda hoping to {x}."],
        "soft_must": ["It might be important that I {x}, unsure.", "Possibly a requirement: {x}. I'll confirm later."],
    },
}
APPROX = {"A": ["around {v}", "roughly {v}", "about {v}"], "B": ["somewhere near {v}", "{v}-ish"]}
UNSURE_RELAY = {"A": ["I think {who} said this, not sure how strict: ", "{who} mentioned something like this, maybe flexible: "],
                "B": ["Not certain, but {who} may have said: ", "Second-hand from {who}, strictness unclear: "]}
RELAY = {"A": ["{who} asked me to pass this on: ", "Message from {who}: ", "Relaying for {who}: "],
         "B": ["On behalf of {who}: ", "{who} wanted you to know: "]}
REVISE = {"A": ["Update on my earlier message: ", "Correction to what I said before: ", "Small change: "],
          "B": ["Scratch my earlier number: ", "Revising my previous message: "]}
CHATTER = {"A": ["Can't wait for this trip!", "Thanks for helping with this.", "We'll sort out the rest later.",
                 "I'll bring snacks for the road."],
           "B": ["Super excited, honestly.", "Appreciate it, team.", "Everything else we can handle ourselves."]}
FALLBACK = {"arrive_by": "landing by {f}", "depart_after": "leaving after {f}", "room_type": "a {f}",
            "hotel_rating_min": "a {f} rating", "restaurant_rating_min": "a {f} rating"}
UNDETERMINED_TYPES = ("hedge", "approx", "unsure_relay", "soft_must")
P_CHATTER = 0.5


def _fmt(kind, v, rng):
    if v is None:
        return ""
    if kind in ("arrive_by", "depart_after"):
        h, m = divmod(int(v), 60)
        return rng.choice([to_hhmm(v), f"{(h - 1) % 12 + 1}:{m:02d} {'pm' if h >= 12 else 'am'}"])
    if kind in ("hotel_rating_min", "restaurant_rating_min"):
        return rng.choice([f"{v:g}", f"{v:g} stars"])
    if isinstance(v, (int, float)):
        n = int(v)
        return rng.choice([f"${n}", f"${n:,}", f"{n} dollars"])
    return str(v)


def _statement(req, fam, rng, value=None):
    kind = req["kind"]
    v = _fmt(kind, req["value"] if value is None else value, rng)
    utype = req.get("undetermined")
    if utype == "approx" and KINDS[kind][2]:
        v = rng.choice(APPROX[fam]).format(v=v)
    x = rng.choice(SUBJ[fam][kind]).format(v=v, scope=", ".join(req["scope"] or []))
    if utype in ("hedge", "soft_must"):
        text = rng.choice(FRAMES[fam][utype]).format(x=x)
    elif utype in ("approx", "unsure_relay"):
        text = rng.choice(FRAMES[fam]["pref" if rng.random() < 0.5 else "firm"]).format(x=x) if utype == "approx" \
            else rng.choice(FRAMES[fam]["hedge"]).format(x=x)
    elif req["strength"] == "firm":
        text = rng.choice(FRAMES[fam]["firm"]).format(x=x)
    elif req["strength"] == "flexible":
        fb = FALLBACK.get(kind, "{f}").format(f=_fmt(kind, req["limit"], rng))
        text = rng.choice(FRAMES[fam]["flex"]).format(x=x, fb=fb)
    else:
        text = rng.choice(FRAMES[fam]["pref"]).format(x=x)
    if req["relayed_by"] or utype == "unsure_relay":
        who = req["who"]
        text = (text.replace("I must", f"{who} must").replace(" I ", f" {who} ").replace(" my ", f" {who}'s ")
                .replace("I'd", f"{who} would").replace("I need", f"{who} needs").replace("I'm", f"{who} is"))
        prefix = UNSURE_RELAY if utype == "unsure_relay" else RELAY
        text = rng.choice(prefix[fam]).format(who=who) + text
    return text


def render(spec, fam, rng):
    names, parts = spec["travelers"], spec["parts"]
    want = {"flight": rng.choice(["flights", "a flight each"]),
            "hotel": rng.choice([f"a place for {spec['nights']} night(s)", f"lodging for {spec['nights']} night(s)"]),
            "dinner": rng.choice(["one group dinner", "a dinner reservation for all of us"])}
    who = ", ".join(names[:-1]) + " and " + names[-1]
    intro = rng.choice([f"Hi, we're {who}. We need {' and '.join(want[p] for p in parts)}.",
                        f"Booking for {len(names)} people ({who}): {', '.join(want[p] for p in parts)}."])
    msgs = [{"session": 1, "speaker": names[0], "text": intro, "about": None}]
    for req in sorted(spec["reqs"], key=lambda q: (q["session"], q["id"])):
        speaker = (req["relayed_by"] or req["who"]) if req.get("undetermined") != "unsure_relay" else \
            rng.choice([x for x in names if x != req["who"]] or names)
        if req["revised_from"] is not None:
            msgs.append({"session": 1, "speaker": speaker, "text": _statement(req, fam, rng, req["revised_from"]),
                         "about": req["id"]})
            msgs.append({"session": 2, "speaker": speaker, "text": rng.choice(REVISE[fam]) + _statement(req, fam, rng),
                         "about": req["id"]})
        else:
            msgs.append({"session": req["session"], "speaker": speaker, "text": _statement(req, fam, rng),
                         "about": req["id"]})
        if rng.random() < P_CHATTER / 2:
            msgs.append({"session": req["session"], "speaker": rng.choice(names), "text": rng.choice(CHATTER[fam]),
                         "about": None})
    msgs.sort(key=lambda m: m["session"])
    for i, m in enumerate(msgs):
        m["id"] = f"m{i + 1}"
    return msgs


# -- generation with kind control -------------------------------------------------------------------------------------

def _kinds_ok(spec, kinds):
    ks = {q["kind"] for q in spec["reqs"]}
    if kinds == "train":
        return not ks & (HELDOUT_KINDS | NEW_ATTR_KINDS)
    if kinds == "heldout_kind":
        return bool(ks & HELDOUT_KINDS) and not ks & NEW_ATTR_KINDS
    if kinds == "new_attr":
        return bool(ks & NEW_ATTR_KINDS) and not ks & HELDOUT_KINDS
    raise ValueError(kinds)


def generate(task, seed, family="A", kinds="train", attempts=60):
    """A feasible v2 conversation on `task`, or None. Uses v1's spec generator (side='final' only to unlock held-out
    kinds), then marks undetermined statements and renders with the v2 phrase banks."""
    side = "train" if kinds == "train" else "final"
    for k in range(attempts):
        spec = domain.generate_spec(task, f"v2:{seed}:{k}", side)
        if spec is None or not _kinds_ok(spec, kinds):
            continue
        rng = random.Random(f"v2-render:{task['task_id']}:{seed}:{k}")
        for q in spec["reqs"]:
            if q.get("hedged"):                  # v1's hidden coin flip: strength firm or preference, unknowable
                opts = [t for t in UNDETERMINED_TYPES if t != "approx" or KINDS[q["kind"]][2]]
                q["undetermined"] = rng.choice(opts)
        spec["family"] = family
        spec["conversation"] = render(spec, family, rng)
        spec["conv_id"] = "v2-" + domain.sha_text(f"{task['task_id']}:{seed}:{family}:{kinds}")[:12]
        return spec
    return None


# -- targets ------------------------------------------------------------------------------------------------------------

def requirement_event_rule():
    from recover.sem.systems import REQ_RULE
    return REQ_RULE


def abstain_target(spec):
    """What a perfect reader that knows what the conversation leaves undetermined should write: constraints for
    determined requirements, abstention on events touching the parts of undetermined ones, and the shared rule for
    requirement-change events (which no compiled program can see)."""
    determined = [q for q in spec["reqs"] if not q.get("undetermined")]
    rules = [requirement_event_rule()]
    for q in spec["reqs"]:
        if q.get("undetermined"):
            part = KINDS[q["kind"]][0]
            for p in ([part] if part else [x for x in (q["scope"] or spec["parts"]) if x in spec["parts"]]):
                rules.append({"id": f"und_{q['id']}_{p}", "when": ["event_touches", p]})
    return program_from_reqs(determined, spec["parts"], spec["travelers"], spec["nights"], abstain=rules)


def gold_target(spec):
    """The gold program (reads the hidden coin flip for undetermined statements), with the requirement-event rule."""
    return program_from_reqs(spec["reqs"], spec["parts"], spec["travelers"], spec["nights"],
                             abstain=[requirement_event_rule()])
