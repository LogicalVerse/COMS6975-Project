"""Small command-line wrapper around MetaAgent (added by the COMS6975 team, not upstream).

Run from the MetaAgent/ directory, because MultiAgentSystem writes to ./workspace/.

    python cli.py show  <mas.json>                      # inspect agents / states / transitions (no API calls)
    python cli.py run   <mas.json> "<user input>"       # execute the FSM on one input
    python cli.py run   <mas.json> "<user input>" --mock   # same, offline with scripted replies
    python cli.py generate "<task description>" -o <mas.json>   # let MetaAgent design a new MAS (API calls)
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def load_dotenv(path):
    # Minimal KEY=VALUE loader so we do not need python-dotenv; existing env vars win.
    if not os.path.exists(path):
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def cmd_show(args):
    with open(args.mas_path) as f:
        mas = json.load(f)
    agents = {a["agent_id"]: a for a in mas["agents"]}
    fsm = mas["states"]

    print("=== AGENTS ===")
    for a in mas["agents"]:
        print(f"[{a['agent_id']}] {a['name']}  tools={a.get('tools', [])}")
        print(f"    {a['system_prompt'][:300]}{'...' if len(a['system_prompt']) > 300 else ''}")

    print("\n=== STATES ===")
    for s in fsm["states"]:
        flags = ("INITIAL " if s["is_initial"] else "") + ("FINAL" if s["is_final"] else "")
        print(f"state {s['state_id']} -> agent {s['agent_id']} ({agents[s['agent_id']]['name']}) {flags}")
        print(f"    instruction: {s['instruction']}")
        print(f"    listeners (agents that receive this state's output): {s.get('listener', [])}")

    print("\n=== TRANSITIONS ===")
    for t in fsm["transitions"]:
        print(f"{t['from_state']} -> {t['to_state']}: {t['condition']}")

    print("\n=== MERMAID (paste into https://mermaid.live) ===")
    print("stateDiagram-v2")
    for s in fsm["states"]:
        if s["is_initial"]:
            print(f"    [*] --> S{s['state_id']}")
        if s["is_final"]:
            print(f"    S{s['state_id']} --> [*]")
    for t in fsm["transitions"]:
        print(f"    S{t['from_state']} --> S{t['to_state']}: {t['condition'][:40]}")


def cmd_run(args):
    if args.mock:
        os.environ["METAAGENT_MOCK"] = "1"
    from baseclass.MultiAgent import MultiAgentSystem, WORKSPACE_DIR

    mas = MultiAgentSystem.load_from_file(args.mas_path)
    result, total_tokens = mas.start(args.user_input, max_transitions=args.max_transitions)

    # Dump what each agent actually saw: useful for understanding handoffs and, later, for checkpointing.
    messages = {aid: llm.get_whole_message() for aid, llm in mas.llms.items()}
    messages_path = os.path.join(WORKSPACE_DIR, "agent_messages.json")
    with open(messages_path, "w") as f:
        json.dump(messages, f, indent=2)
    usage = {aid: {"prompt": llm.prompt_tokens, "completion": llm.completion_tokens} for aid, llm in mas.llms.items()}

    print("\n=== RESULT ===")
    print(result)
    print(f"\nTotal tokens: {total_tokens}   per agent: {usage}")
    print(f"Execution trace:        {os.path.join(WORKSPACE_DIR, 'running_log.log')}")
    print(f"Per-agent message log:  {messages_path}")


def cmd_generate(args):
    from baseclass.FSM_Gen import gen

    agent_dict, fsm, token_cost = gen(args.task, args.output)
    if fsm is None:
        print("FSM generation failed (invalid or unparseable FSM). Try again; generation is stochastic.")
        sys.exit(1)
    print(f"\nSaved MAS to {args.output} (tokens used: {token_cost}). Inspect it with: python cli.py show {args.output}")


def main():
    load_dotenv(os.path.join(HERE, "..", ".env"))
    load_dotenv(os.path.join(HERE, ".env"))

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("show", help="print agents, states, and transitions of a MAS json")
    p.add_argument("mas_path")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("run", help="run a MAS json on one user input")
    p.add_argument("mas_path")
    p.add_argument("user_input")
    p.add_argument("--max-transitions", type=int, default=10)
    p.add_argument("--mock", action="store_true", help="no API calls; scripted replies walk the FSM")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("generate", help="have MetaAgent design a MAS for a task description")
    p.add_argument("task")
    p.add_argument("-o", "--output", default="generated_mas.json")
    p.set_defaults(func=cmd_generate)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
