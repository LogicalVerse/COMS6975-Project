"""Checkpointable execution of a MetaAgent FSM team.

Upstream MultiAgentSystem runs states by recursion and keeps everything in memory, so it cannot pause and
resume. `CheckpointableMAS` reuses MetaAgent's prompts, transition parsing, code extraction and listener
semantics, but drives the FSM with an explicit loop whose state (every agent's message history, the next
state, the transition count) is serializable. A snapshot can be restored into a fresh team in another
thread or process and continued, which is what counterfactual replay needs.
"""
import copy
import hashlib
import json
import os
import re
import tempfile
from dataclasses import dataclass, field

from baseclass.MultiAgent import CODE_TOOL_PROMPT, MultiAgentSystem
from tools.code_executor import execute_code

from recover import config

TEAM_PATH = os.path.join(os.path.dirname(__file__), "flight_team.json")
PLAN_RE = re.compile(r"PLAN\s*:\s*\**\s*([A-Za-z][A-Za-z'\- ]*?)\s*\**\s*[=:\-]\s*\**\s*(F\d+)", re.IGNORECASE)


def load_team(path=TEAM_PATH):
    with open(path) as f:
        return json.load(f)


def team_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()[:12]


def parse_plan(text, names):
    """Last PLAN line per known traveler name (case-insensitive); unknown names are ignored."""
    lookup = {n.lower(): n for n in names}
    plan = {}
    for name, fn in PLAN_RE.findall(text or ""):
        key = name.strip().lower()
        if key in lookup:
            plan[lookup[key]] = fn.upper()
    return plan


@dataclass
class RunResult:
    completed: bool               # reached a final state / <|submit|>
    output: str                   # final reply (text after <|submit|> when present)
    path: list = field(default_factory=list)
    stalled: bool = False         # a state exhausted its turns without a valid transition
    hit_horizon: bool = False


class CheckpointableMAS(MultiAgentSystem):
    def __init__(self, spec, max_turns_per_state=config.MAX_TURNS_PER_STATE, workdir=None):
        super().__init__(spec["agents"], spec["states"], max_turns_per_state=max_turns_per_state)
        self.spec = spec
        self.workdir = workdir or tempfile.mkdtemp(prefix="recover_run_")
        self.codeinterpreter = lambda code: execute_code(code, work_dir=self.workdir)
        self.trace = []           # (state_id, agent name, role, text) for analysis

    # Upstream writes shared files under workspace/; replays run in parallel, so keep logs in memory only.
    def write_log(self):
        pass

    def write_current_state(self):
        pass

    def clear_log(self):
        pass

    # -- checkpointing -------------------------------------------------------------------------------------
    def snapshot(self, next_state=None, transitions=0):
        return {"team_hash": team_hash(self.spec), "next_state": next_state, "transitions": transitions,
                "messages": {aid: copy.deepcopy(llm.messages) for aid, llm in self.llms.items()},
                "trace": copy.deepcopy(self.trace)}

    @classmethod
    def restore(cls, spec, snap, **kwargs):
        if snap["team_hash"] != team_hash(spec):
            raise ValueError("Snapshot was taken with a different team specification.")
        mas = cls(spec, **kwargs)
        for aid, messages in snap["messages"].items():
            mas.llms[aid].messages = copy.deepcopy(messages)
        mas.trace = copy.deepcopy(snap["trace"])
        return mas

    def broadcast(self, text):
        for llm in self.llms.values():
            llm.add_message(text)
        self.trace.append(("-", "broadcast", "user", text))

    # -- execution -------------------------------------------------------------------------------------------
    def _instruction(self, state_id, prefix, user_input):
        state = self.states[state_id]
        agent = self.agents[state["agent_id"]]
        instruction = state["instruction"]
        if user_input is not None:
            instruction += "\n\nThe user input is:\n" + user_input
        if prefix:
            instruction = prefix + "\n\n" + instruction
        if state["is_final"]:
            instruction += ("\n\nThis is the final step: do not write code. Write the final answer in plain text "
                            "after <|submit|>.\n")
        else:
            instruction += "\n\n" + self.transition_options(state_id)
            instruction += "If you need a tool, use it first and wait for its result before choosing the transition.\n"
            if "code_interpreter" in agent["tools"]:
                instruction += CODE_TOOL_PROMPT
        return instruction

    def run(self, state_id, user_input=None, prefix="", max_transitions=10, transitions=0, on_transition=None,
            single_search=False):
        """Run from `state_id` until a final state, a stall, or `max_transitions` transitions.

        `single_search` refuses a second visit to the initial (search) state in this run: the flight table does not
        change during a recovery, so a repeat search returns the same flights and only burns transitions.

        `user_input` is broadcast to every agent (MetaAgent's semantics for the initial state); `prefix` is
        prepended to the first state's instruction only (used to inject an intervention). `on_transition`
        is called as on_transition(self, next_state, transitions) after each handoff, e.g. to snapshot.
        """
        if user_input is not None:
            for llm in self.llms.values():
                llm.add_message("The user input is:\n" + user_input)
        path = [state_id]
        first = True
        while True:
            state = self.states[state_id]
            agent = self.agents[state["agent_id"]]
            llm = self.llms[agent["agent_id"]]
            instruction = self._instruction(state_id, prefix if first else "", user_input if first else None)
            first = False
            next_state, output = None, ""
            for _ in range(self.max_turns_per_state):
                output = llm.chat(instruction) or " "
                self.trace.append((state_id, agent["name"], "assistant", output))
                if "<|submit|>" in output or state["is_final"]:
                    final = output.split("<|submit|>", 1)[1] if "<|submit|>" in output else output
                    return RunResult(True, final, path)
                next_state = self.get_next_state(state_id, output)
                code = self.extract_action(output)
                if code:
                    result = self.codeinterpreter(code)
                    self.trace.append((state_id, "code", "tool", str(result)))
                    instruction = (f"Action result is :\n {result}\n(If the result is blank, you forgot print(). "
                                   "If it is an error, fix the code and run it again.) Once the step is complete, "
                                   "report the information the next agent needs.\n" + self.transition_options(state_id))
                    next_state = None
                    continue
                if next_state and single_search and next_state == self.initial_state() and next_state in path:
                    next_state = None
                    instruction = ("The current flight table was already searched in this recovery and the results are "
                                   "above; another search would return the same flights. Do not search again. Work from "
                                   "those results, then " + self.transition_options(state_id))
                    continue
                if next_state:
                    break
                instruction = ("Your reply did not contain a valid transition for this state. If the step is not "
                               "finished, finish it now (run any code you only described). Then "
                               + self.transition_options(state_id))
            if not next_state:
                return RunResult(False, output, path, stalled=True)
            for listener_id in self.listeners[state_id]:
                self.llms[listener_id].add_message("Message from " + agent["name"] + "\n" + output)
            transitions += 1
            path.append(next_state)
            if on_transition:
                on_transition(self, next_state, transitions)
            if transitions >= max_transitions:
                return RunResult(False, output, path, hit_horizon=True)
            state_id = next_state

    def initial_state(self):
        return next(s["state_id"] for s in self.states.values() if s["is_initial"])
