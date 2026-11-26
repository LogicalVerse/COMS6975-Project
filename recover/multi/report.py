"""Write experiments/pass4/REPORT.md from each domain's results.json (python -m recover.multi.report)."""
import json

from recover.multi.run import OUT

NAMES = {"oracle_cross_fit": "Oracle (reference, not deployable)", "dependency_rule": "Dependency rule on memory",
         "learned_flat": "Learned coordinator (trained on replays)", "full_history_llm": "Full-history LLM coordinator",
         "always_continue": "Always continue", "always_retrieve_validate": "Always retrieve and validate",
         "always_revise_validate": "Always revise and validate", "existing_team": "Existing team (MetaAgent, no memory)"}
ORDER = ["oracle_cross_fit", "dependency_rule", "learned_flat", "full_history_llm", "always_retrieve_validate",
         "always_revise_validate", "existing_team", "always_continue"]
TITLE = {"dinner": "Restaurants only (dinner)", "trip": "Flight + hotel + restaurant (trip)"}


def pct(x):
    return f"{100 * x:.1f}%"


def ci(c):
    if c["mean"] != c["mean"]:   # NaN: the existing team does not choose among the three actions
        return "n/a"
    return f"{c['mean']:+.3f} [{c['lo']:+.3f}, {c['hi']:+.3f}]"


def section(r):
    d = r["data"]
    lines = [f"## {TITLE[r['domain']]}", "",
             f"- Training: {d['train_tasks']} tasks, {d['train_contexts']} change points, {d['training_rows']} replay "
             f"outcomes. Test (held out): {d['final_tasks']} tasks, {d['final_contexts']} change points.",
             f"- Initial plans valid: train {d['train_valid']}/{d['train_histories']}, test {d['final_valid']}/{d['final_histories']}. "
             f"Share of test changes that broke the plan: {pct(d['broken_share_final'])}.",
             f"- Memory encoder on test histories: requirement found {pct(r['encoder_accuracy']['final']['present'])}, "
             f"firmness right {pct(r['encoder_accuracy']['final']['strength'])}, value right "
             f"{pct(r['encoder_accuracy']['final']['value'])}.", "",
             "| System | Decision accuracy | Intervention accuracy | Task success | Cost per change | Loss J |",
             "|---|---|---|---|---|---|"]
    for k in ORDER:
        if k in r["systems"]:
            s = r["systems"][k]
            dec = "n/a" if s["decision_correct"] != s["decision_correct"] else pct(s["decision_correct"])
            lines.append(f"| {NAMES[k]} | {dec} | {pct(s['intervention_correct'])} | {pct(s['success'])} | "
                         f"${s['usd']:.5f} | {s['J']:.3f} |")
    lines += ["", "Paired differences (first minus second; 95% interval, bootstrap over test tasks):", "",
              "| Comparison | Loss J | Task success | Decision accuracy |", "|---|---|---|---|"]
    for name, c in r["comparisons"].items():
        lines.append(f"| {name} | {ci(c['J'])} | {ci(c['success'])} | {ci(c['decision_correct'])} |")
    lines += ["", "Decision accuracy by change type (rule / learned / oracle):", ""]
    for kind, v in r["decision_accuracy_by_change_kind"].items():
        lines.append(f"- {kind} (n={v['n']}): {pct(v['dependency_rule'])} / {pct(v['learned_flat'])} / "
                     f"{pct(v['oracle_cross_fit'])}")
    acq = r.get("acquisition")
    if acq:
        lines += ["", "Which replays to buy (simulated on the train bank at equal spend; held-out loss J averaged over "
                  f"budgets {', '.join(str(int(100 * f)) + '%' for f in acq['design']['fractions'])} of "
                  f"${acq['total_bank_usd']:.2f}; {acq['design']['seeds']} seeds):", "",
                  "| Strategy | Mean held-out J |", "|---|---|"]
        lines += [f"| {s} | {v:.4f} |" for s, v in acq["auc_mean"].items()]
        lines += [""] + [f"- {k}: {ci(v)}" for k, v in acq["differences_auc"].items()]
    lines += ["", f"Learned coordinator reads: {', '.join(r['learned']['facts_used'])}.",
              f"Integrity: {r['integrity']['flagged']} flagged of {r['integrity']['agent_tool_calls']} agent tool calls.",
              f"Spend (this domain's ledger): ${r['ledger']['spent_usd']:.2f}.", ""]
    return "\n".join(lines)


def main():
    parts = ["# Pass 4 results: dinner and trip domains", "",
             "Decision accuracy: the chosen first action is a best action for that change (lowest mean loss over the "
             "banked replicates). Intervention accuracy: the system acts exactly when the change broke the plan. Task "
             "success: the final plan meets every hidden hard requirement. Loss J = failure + 0.25 x cost relative to a "
             "median planning run (lower is better).", ""]
    for dom in ("dinner", "trip"):
        p = OUT / dom / "results.json"
        if p.exists():
            parts.append(section(json.loads(p.read_text())))
    (OUT / "REPORT.md").write_text("\n".join(parts))
    print(OUT / "REPORT.md")


if __name__ == "__main__":
    main()
