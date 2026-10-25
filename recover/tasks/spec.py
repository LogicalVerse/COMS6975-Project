"""Hidden scenario specification: what travelers actually require (never shown to workers or controllers)."""
from dataclasses import dataclass, field, asdict


def to_min(hhmm):
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def to_hhmm(minutes):
    minutes = max(0, min(minutes, 23 * 60 + 59))
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


@dataclass
class Traveler:
    name: str
    budget: int
    budget_strict: bool
    budget_stretch: int          # equals budget when strict
    deadline_pref: str           # "HH:MM"
    deadline_mandatory: bool
    deadline_max: str            # equals deadline_pref when mandatory
    companion: str = None        # name of the traveler they want to fly with
    companion_must: bool = False
    extras: list = field(default_factory=list)   # decision-irrelevant preferences (distractors)

    @property
    def hard_budget(self):
        return self.budget if self.budget_strict else self.budget_stretch

    @property
    def hard_deadline(self):
        return self.deadline_pref if self.deadline_mandatory else self.deadline_max


@dataclass
class Scenario:
    scenario_id: str
    task_id: str
    split: str
    route: str
    origin: str
    dest: str
    date: str
    pair_id: str
    pair_type: str               # deadline | budget | companion
    variant: str                 # strict/flexible (deadline, budget) or must/prefer (companion)
    travelers: list              # [Traveler, Traveler]; travelers[0] is "A", travelers[1] is "B"
    events: list                 # dicts: event_id, session, speaker, text, about, facts
    table_path: str              # flight table v0
    probe_params: dict = None    # pair-level values shared by both variants: flexible deadline max, budget stretch

    def traveler(self, name):
        return next(t for t in self.travelers if t.name.lower() == name.lower())

    def to_dict(self):
        d = asdict(self)
        return d

    @classmethod
    def from_dict(cls, d):
        d = dict(d)
        d["travelers"] = [Traveler(**t) for t in d["travelers"]]
        return cls(**d)


@dataclass
class Change:
    change_id: str
    scenario_id: str
    change_type: str             # delay | fee | cancel | harmless | requirement
    probe: bool                  # True if designed to probe the pair's distinguishing fact
    flight_number: str = None
    new_arrival: str = None
    new_price: int = None
    requirement: dict = None     # {"traveler": name, "deadline": "HH:MM"} for requirement updates
    text: str = ""               # what the team and controllers observe
    table_path: str = ""         # flight table v1
    plan_valid_after: bool = None    # hidden label: does the pre-change plan still satisfy hard constraints
    feasible_after: bool = None      # hidden label: does any valid plan exist after the change

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, d):
        return cls(**d)
