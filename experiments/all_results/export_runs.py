"""Export every per-run result kept on this machine to experiments/all_results/runs/*.csv (read-only, no API calls).

Needs the project's PostgreSQL container running (`docker start recover-pg`) for passes 1, 2, 4, 5 and the live app, and
data/pass6/runs/ for pass 6. Pass 3's per-run rows are in Sriya's database, so only its aggregates are in the repo.
    .venv/bin/python experiments/all_results/export_runs.py
"""
import csv, json, subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "runs"

LEGACY_RUNS = """select r.run_id, s.split, r.scenario_id, r.kind, r.completed, r.valid, r.satisfaction, r.usd, r.tokens,
  r.plan from runs r join scenarios s using (scenario_id) order by 1"""
LEGACY_REPLAYS = """select p.change_id, s.split, p.scenario_id, c.data->>'change_type' as change_kind, p.action, p.rep, p.completed,
  p.success, p.satisfaction, p.plan_changed, p.usd, p.tokens, p.plan from replay_results p
  join scenarios s using (scenario_id) left join changes c on c.change_id = p.change_id order by 1, 5, 6"""
LEGACY_DECISIONS = "select system, change_id, action, usd, rationale from decisions where system <> 'spec_doc' order by 1, 2"
J = lambda f, t="text": f"(o.data->>'{f}')::{t} as {f}"
PLANS = "select s.split, " + ", ".join([J("scenario_id"), "o.status", J("valid", "boolean"), J("usd", "float"),
        J("tool_calls", "int"), J("flagged", "int")]) + """, k.data->'plan' as plan from outcomes o
  join scenarios s on s.scenario_id = o.data->>'scenario_id' left join checkpoints k on k.checkpoint_id = o.checkpoint_id
  where o.data->>'kind' = 'project' order by 2"""
BRANCHES = "select s.split, " + ", ".join([J("scenario_id"), J("change_id"), "c.data->>'kind' as change_kind", J("action"),
        J("rep", "int"), "o.status", J("success", "boolean"), J("satisfaction", "float"), J("plan_changed", "boolean"),
        J("completed", "boolean"), J("usd", "float"), J("tokens", "int"), J("flagged", "int")]) + """, o.data->'plan' as plan
  from outcomes o join scenarios s on s.scenario_id = o.data->>'scenario_id'
  left join changes c on c.change_id = o.data->>'change_id' where o.data->>'kind' = 'branch' order by 3, 5, 6"""

LEGACY = {"pass1_flights": "recover", "pass2_flights": "recover2", "live_app": "recover_live"}
HARNESS = {"pass4_restaurants": "recover_dinner", "pass4_trips": "recover_trip", "pass5_fixed_schema": "recover_general_fixed",
           "pass5_schema_agent_v2": "recover_general_schema_v2", "pass5_schema_agent_v1_superseded": "recover_general_schema"}


def export(db, sql, name):
    cmd = ["docker", "exec", "recover-pg", "psql", "-U", "recover", "-d", db, "-c",
           f"copy ({' '.join(sql.split())}) to stdout with csv header"]
    text = subprocess.run(cmd, capture_output=True, text=True, check=True).stdout
    (OUT / f"{name}.csv").write_text(text)
    print(name, sum(1 for _ in csv.reader(text.splitlines())) - 1)


def pass6():
    names = {"A": "pass5_fixed_team", "B": "strengthened_fixed_team", "C": "pass5_schema_agent", "D": "handwritten_schema",
             "E": "generated_schema_ours", "E0": "generated_schema_no_reader", "G": "perfect_reading"}
    for suffix, out, cols in [
        ("", "first_plans", ["request_id", "set", "type", "status", "valid", "satisfaction", "overbooked", "underbooked",
                             "booked", "failed", "stalled", "attempts", "team_usd", "reader_usd", "tokens", "tool_calls",
                             "flagged", "seconds", "model", "plan"]),
        ("_recovery", "recovery", ["request_id", "set", "change_id", "kind", "probe", "plan_valid_after", "action", "status",
                                   "success", "plan_changed", "stalled", "usd", "tokens", "tool_calls", "flagged", "seconds",
                                   "model", "plan"])]:
        for split, label in [("dev", "dev1_claude"), ("final", "final_claude")]:
            rows = []
            for s in ["A", "Bv1", "B", "C", "D", "E", "E0", "G"]:
                f = ROOT / f"data/pass6/runs/{label}_{s}_{split}{suffix}.jsonl"
                if not f.exists():
                    continue
                last = {}
                for line in f.read_text().splitlines():     # a retried row replaces the earlier error
                    r = json.loads(line)
                    last[(r["request_id"], r.get("change_id"), r.get("action"))] = r
                for r in last.values():
                    rows.append([s, "strengthened_fixed_team_v1" if s == "Bv1" else names[s]] + [
                        json.dumps(r[c]) if isinstance(r.get(c), (dict, list)) else r.get(c) for c in cols])
            if rows:
                with open(OUT / f"pass6_{split}_{out}.csv", "w", newline="") as h:
                    csv.writer(h, lineterminator="\n").writerows([["system", "system_name"] + cols] + rows)
                print(f"pass6_{split}_{out}", len(rows))


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    for name, db in LEGACY.items():
        export(db, LEGACY_RUNS, name + "_first_plans")
        export(db, LEGACY_REPLAYS, name + "_recovery")
        export(db, LEGACY_DECISIONS, name + "_llm_coordinator_choices")
    for name, db in HARNESS.items():
        export(db, PLANS, name + "_first_plans")
        export(db, BRANCHES, name + "_recovery")
    for name in ("pass4_restaurants", "pass4_trips"):
        export(HARNESS[name], LEGACY_DECISIONS, name + "_llm_coordinator_choices")
    pass6()
