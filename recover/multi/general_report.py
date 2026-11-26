"""Write experiments/pass5/REPORT.md from experiments/pass5/results.json (python -m recover.multi.general_report)."""
import json

from recover.multi.general import TYPES
from recover.multi.general_run import OUT

TYPE_NAME = {"F": "Flight only", "H": "Hotel only", "D": "Dinner only", "FH": "Flight + hotel", "FD": "Flight + dinner",
             "HD": "Hotel + dinner", "FHD": "Flight + hotel + dinner"}


def pct(x):
    return "n/a" if x is None or x != x else f"{100 * x:.1f}%"


def num(x, fmt="{:.3f}"):
    return "n/a" if x is None or x != x else fmt.format(x)


def ci(c, scale=1.0, fmt="{:+.3f}"):
    if not c:
        return "n/a"
    return f"{fmt.format(c['mean'] * scale)} [{fmt.format(c['lo'] * scale)}, {fmt.format(c['hi'] * scale)}] (n={c['n']})"


def row(name, a, b, key, kind="pct", sub=None):
    va = (a.get(sub) or {}).get(key) if sub else a.get(key)
    vb = (b.get(sub) or {}).get(key) if sub else b.get(key)
    if sub and isinstance(va, dict):
        va, vb = va.get(key), vb.get(key)
    f = {"pct": pct, "usd": lambda x: num(x, "${:.5f}"), "num": num, "int": lambda x: num(x, "{:.0f}"), "sec": lambda x: num(x, "{:.1f}s")}[kind]
    return f"| {name} | {f(va)} | {f(vb)} |"


def overall(r):
    A, B = r["arms"]["fixed"]["summary"], r["arms"]["schema"]["summary"]
    ra, rb = A.get("recovery", {}), B.get("recovery", {})
    lines = ["| Metric | Coordinator only (fixed schema) | Schema Agent + coordinator |", "|---|---|---|",
             row("Requests", A, B, "requests", "int"),
             row("Initial plan valid (task success)", A, B, "initial_valid"),
             row("Booked exactly the requested parts (scope)", A, B, "scope_exact"),
             row("Over-booked (booked something not asked for)", A, B, "overbooked"),
             row("Under-booked (missed a requested part)", A, B, "underbooked"),
             row("Constraint satisfaction", A, B, "satisfaction"),
             row("End-to-end success (valid plan, then recovered)", A, B, "end_to_end"),
             row("Setup cost per request (schema + memory + plan)", A, B, "setup_usd", "usd"),
             row("of which Schema Agent", A, B, "schema_usd", "usd"),
             row("Planning time per request", A, B, "seconds", "sec"),
             row("Planning tokens per request", A, B, "tokens", "int"),
             row("Change points scored", A, B, "changes", "int"),
             f"| Recovery success (rule coordinator) | {pct(ra.get('rule', {}).get('success'))} | {pct(rb.get('rule', {}).get('success'))} |",
             f"| Decision accuracy (rule coordinator) | {pct(ra.get('rule', {}).get('decision_correct'))} | {pct(rb.get('rule', {}).get('decision_correct'))} |",
             f"| Intervention accuracy (rule coordinator) | {pct(ra.get('rule', {}).get('intervention_correct'))} | {pct(rb.get('rule', {}).get('intervention_correct'))} |",
             f"| Recovery loss J (rule coordinator) | {num(ra.get('rule', {}).get('J'))} | {num(rb.get('rule', {}).get('J'))} |",
             f"| Recovery cost per change (rule coordinator) | {num(ra.get('rule', {}).get('usd'), '${:.5f}')} | {num(rb.get('rule', {}).get('usd'), '${:.5f}')} |",
             f"| Recovery J: always retrieve / always revise | {num(ra.get('always_retrieve', {}).get('J'))} / {num(ra.get('always_revise', {}).get('J'))} | "
             f"{num(rb.get('always_retrieve', {}).get('J'))} / {num(rb.get('always_revise', {}).get('J'))} |",
             f"| Recovery J: oracle (reference) | {num(ra.get('oracle', {}).get('J'))} | {num(rb.get('oracle', {}).get('J'))} |",
             f"| Memory: requirement found / firmness right | {pct(r['arms']['fixed']['memory_accuracy']['present'])} / "
             f"{pct(r['arms']['fixed']['memory_accuracy']['strength'])} | {pct(r['arms']['schema']['memory_accuracy']['present'])} / "
             f"{pct(r['arms']['schema']['memory_accuracy']['strength'])} |",
             f"| Schema Agent: parts exactly right | n/a | {pct((r['arms']['schema']['schema_accuracy'] or {}).get('components_exact'))} |",
             f"| LLM spend (ledger) | ${r['arms']['fixed']['ledger_usd']:.2f} | ${r['arms']['schema']['ledger_usd']:.2f} |"]
    return lines


def by_type(r):
    lines = ["| Request type | Valid plan: fixed / schema | Scope exact: fixed / schema | Over-booked: fixed / schema | "
             "End-to-end: fixed / schema | Recovery J (rule): fixed / schema | Decision acc.: fixed / schema | Setup $: fixed / schema |",
             "|---|---|---|---|---|---|---|---|"]
    for t in TYPES:
        a, b = r["by_type"][t].get("fixed", {}), r["by_type"][t].get("schema", {})
        ra, rb = (a.get("recovery") or {}).get("rule", {}), (b.get("recovery") or {}).get("rule", {})
        lines.append(f"| {TYPE_NAME[t]} | {pct(a.get('initial_valid'))} / {pct(b.get('initial_valid'))} | "
                     f"{pct(a.get('scope_exact'))} / {pct(b.get('scope_exact'))} | {pct(a.get('overbooked'))} / {pct(b.get('overbooked'))} | "
                     f"{pct(a.get('end_to_end'))} / {pct(b.get('end_to_end'))} | {num(ra.get('J'))} / {num(rb.get('J'))} | "
                     f"{pct(ra.get('decision_correct'))} / {pct(rb.get('decision_correct'))} | "
                     f"{num(a.get('setup_usd'), '${:.4f}')} / {num(b.get('setup_usd'), '${:.4f}')} |")
    return lines


def main():
    r = json.loads((OUT / "results.json").read_text())
    parts = ["# Pass 5: coordinator only (fixed schema) vs Schema Agent + coordinator", "",
             "Same 210 requests for both systems: 7 request types x 30, each on an unseen route from the TravelPlanner "
             "database, with 2 travelers and up to 2 changes. The recovery coordinator is the same pre-declared rule in both. "
             "Every change point was replayed with every first action (retrieve and revise twice each).", "",
             "## Overall", ""] + overall(r) + ["", "## By request type", ""] + by_type(r) + \
            ["", "## Paired differences (Schema Agent minus fixed; 95% bootstrap interval over requests)", ""]
    parts += [f"- {k}: {ci(v)}" for k, v in r["paired"].items()]
    parts += ["", f"Integrity: flagged agent tool calls fixed {r['arms']['fixed']['flagged']} of {r['arms']['fixed']['agent_tool_calls']}, "
              f"schema {r['arms']['schema']['flagged']} of {r['arms']['schema']['agent_tool_calls']}. "
              f"Infrastructure errors: fixed {r['arms']['fixed']['errors'] or 'none'}, schema {r['arms']['schema']['errors'] or 'none'}."]
    (OUT / "REPORT.md").write_text("\n".join(parts) + "\n")
    print(OUT / "REPORT.md")


if __name__ == "__main__":
    main()
