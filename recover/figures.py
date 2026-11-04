"""Report figures, drawn only from saved results (no API calls). Each figure is written as PNG, PDF and CSV.

    python -m recover.figures <final_report.json> <results_first_pass.json> <output_dir>

Colors are the validated dataviz palette: fixed categorical order, one-hue sequential ramp, neutral ink for text.
Identity is never color alone: series also carry direct labels or markers, and the CSV is the table view.
"""
import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.colors import LinearSegmentedColormap  # noqa: E402

SURFACE, INK, INK2, GRID = "#fcfcfb", "#0b0b0b", "#52514e", "#e4e3df"
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100"]
BLUES = LinearSegmentedColormap.from_list("seq", ["#eef5fd", "#cde2fb", "#86b6ef", "#3987e5", "#1c5cab", "#0d366b"])

# Color follows the entity, so a strategy or action keeps its color in every figure.
STRATEGY = {"decision": ("Decision-aware", SERIES[0], "o"), "random": ("Random", SERIES[1], "s"),
            "uncertainty": ("Uncertainty", SERIES[2], "^"), "passive": ("Passive", SERIES[3], "D")}
ACTION = {"continue": ("Continue", SERIES[0]), "retrieve_validate": ("Retrieve + validate", SERIES[1]),
          "revise_validate": ("Revise + validate", SERIES[2])}
SYSTEM_NAMES = {"oracle": "Empirical oracle", "learned_flat": "Learned flat", "learned_mealy": "Learned Mealy",
                "full_history": "Full-history LLM", "living_spec": "Living-spec LLM", "existing_team": "Existing team",
                "always_continue": "Always continue", "always_retrieve_validate": "Always retrieve",
                "always_revise_validate": "Always revise"}
FIELD_NAMES = {"budget_strength(A)": "A: budget strength", "budget_value(A)": "A: budget value",
               "deadline_strength(A)": "A: deadline strength", "deadline_value(A)": "A: deadline value",
               "budget_strength(B)": "B: budget strength", "budget_value(B)": "B: budget value",
               "deadline_strength(B)": "B: deadline strength", "deadline_value(B)": "B: deadline value",
               "companion(B)": "B: companion strength"}


def _style():
    plt.rcParams.update({
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "font.family": "sans-serif", "font.size": 10, "text.color": INK, "axes.labelcolor": INK2, "axes.titlesize": 11,
        "axes.titleweight": "bold", "axes.titlelocation": "left", "axes.edgecolor": GRID, "axes.spines.top": False,
        "axes.spines.right": False, "xtick.color": INK2, "ytick.color": INK2, "xtick.major.size": 0, "ytick.major.size": 0,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8, "axes.axisbelow": True, "legend.frameon": False,
        "lines.linewidth": 2, "lines.markersize": 6})


def _save(fig, out, name, rows):
    fig.savefig(out / f"{name}.png", dpi=200, bbox_inches="tight")
    fig.savefig(out / f"{name}.pdf", bbox_inches="tight")
    plt.close(fig)
    if rows:
        with open(out / f"{name}.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)


def _forest(ax, labels, tests, xlabel):
    """Effect dots with 95% intervals; one neutral mark, the zero line carries the meaning."""
    y = np.arange(len(labels))[::-1]
    for yi, t in zip(y, tests):
        ax.plot([t["lo"], t["hi"]], [yi, yi], color=SERIES[0], lw=2, solid_capstyle="round")
        ax.plot(t["mean"], yi, "o", color=SERIES[0], ms=7, mec=SURFACE, mew=1.5)
    ax.axvline(0, color=INK2, lw=1)
    ax.set_yticks(y, labels)
    ax.set_ylim(-0.6, len(labels) - 0.4)
    ax.set_xlabel(xlabel)
    ax.grid(axis="y", visible=False)


def fig1_learning_curves(r, first, out):
    panels = [("encoder", "Frozen encoder (primary)"), ("gold", "Gold memory (diagnostic)")]
    fig, axes = plt.subplots(1, 2, figsize=(10, 4), sharey=True)
    rows = []
    for ax, (src, title) in zip(axes, panels):
        curves = r["sources"][src]["curves"]["flat"]
        for st, (name, color, marker) in STRATEGY.items():
            by = curves[st]
            fracs = sorted(by, key=float)
            x = [float(f) * 100 for f in fracs]
            mean = [by[f]["J"] for f in fracs]
            lo = [np.percentile(by[f]["J_seeds"], 2.5) for f in fracs]
            hi = [np.percentile(by[f]["J_seeds"], 97.5) for f in fracs]
            ax.fill_between(x, lo, hi, color=color, alpha=0.12, lw=0)
            ax.plot(x, mean, color=color, marker=marker, label=name, mec=SURFACE, mew=1)
            rows += [{"memory": src, "strategy": st, "budget_pct": a, "J": m, "seed_lo": l, "seed_hi": h}
                     for a, m, l, h in zip(x, mean, lo, hi)]
        ax.set_title(title)
        ax.set_xlabel("Acquisition budget (% of training bank cost)")
    axes[0].set_ylabel("Loss J on the final split (lower is better)")
    axes[1].legend(loc="upper right")
    fig.suptitle("Learning curves: flat controller, mean over seeds, band = 95% of seeds", x=0.01, ha="left", fontsize=12, fontweight="bold")
    fig.tight_layout()
    _save(fig, out, "fig1_learning_curves", rows)


def fig2_acquisition_effects(r, first, out):
    tests = r["sources"]["encoder"]["auc_tests"]
    labels, values, rows = [], [], []
    for ctrl, cname in (("flat", "Flat"), ("flat_k", "Flat, 4 predicates"), ("mealy", "Mealy")):
        for key, oname in (("decision_minus_random", "random"), ("decision_minus_uncertainty", "uncertainty"), ("decision_minus_passive", "passive")):
            t = tests[ctrl][key]
            labels.append(f"{cname} vs {oname}")
            values.append(t)
            rows.append({"controller": ctrl, "contrast": key, **t})
    fig, ax = plt.subplots(figsize=(7.5, 4.4))
    _forest(ax, labels, values, "Difference in mean J over budgets below 100%")
    ax.set_title("Decision-aware acquisition vs alternatives (left of zero favours decision-aware)\n"
                 "Top row is the pre-declared primary contrast. Intervals resample tasks and seeds.")
    _save(fig, out, "fig2_acquisition_effects", rows)


def _all_systems(r):
    systems = dict(r["systems"])
    for name in ("learned_flat", "learned_mealy"):
        systems[name] = r["sources"]["encoder"]["learned"][name]
    return systems


def fig3_tradeoff(r, first, out):
    """Zoomed to the systems that recover at all; always-continue is named in the title rather than squeezing the axis."""
    systems = _all_systems(r)
    fig, ax = plt.subplots(figsize=(8, 5))
    lam, xmax, ymin, ymax = 0.25, 1.75, 92.5, 98.5
    xs = np.array([0.4, xmax])
    for j in (0.15, 0.2, 0.25, 0.3, 0.35, 0.4, 0.45):   # J = 1 - success + lambda * cost
        ax.plot(xs, (1 - j + lam * xs) * 100, color=GRID, lw=1, zorder=0)
        x_label = (ymax / 100 - 1 + j) / lam - 0.02     # where the line leaves the top of the plot
        if 0.42 < x_label < xmax:
            ax.text(x_label, ymax - 0.08, f"J={j}", color=INK2, fontsize=8, ha="right", va="top")
    rows = []
    groups = {"learned_flat": 0, "learned_mealy": 0, "full_history": 1, "living_spec": 1, "existing_team": 1, "oracle": 2}
    offsets = {"oracle": (8, 8, "left"), "learned_flat": (8, 8, "left"), "learned_mealy": (8, 8, "left"), "full_history": (8, -14, "left"),
               "living_spec": (8, -14, "left"), "always_retrieve_validate": (8, 6, "left"), "always_revise_validate": (8, 6, "left"),
               "existing_team": (-8, -14, "right")}
    for k, v in systems.items():
        rows.append({"system": k, "cost": v["cost"], "success": v["success"], "J": v["J"]})
        if k == "always_continue":
            continue
        ax.plot(v["cost"], v["success"] * 100, "o", color=SERIES[groups.get(k, 3)], ms=10, mec=SURFACE, mew=1.5, zorder=3)
        dx, dy, ha = offsets[k]
        ax.annotate(SYSTEM_NAMES[k], (v["cost"], v["success"] * 100), xytext=(dx, dy), textcoords="offset points", fontsize=9, color=INK, ha=ha)
    ax.set_xlim(0.4, xmax)
    ax.set_ylim(ymin, ymax)
    ax.set_xlabel("Recovery cost (1 = one median planning run)")
    ax.set_ylabel("Full-task success on the final split (%)")
    keep_going = systems["always_continue"]
    ax.set_title("Success vs cost: up and left is better; gray lines have equal J\n"
                 f"Not shown: always continue ({keep_going['success'] * 100:.0f}% success, cost 0, J={keep_going['J']:.2f})")
    for i, name in enumerate(("Learned", "Practical baseline", "Oracle", "Fixed rule")):
        ax.plot([], [], "o", color=SERIES[i], label=name)
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.13), ncol=4)
    _save(fig, out, "fig3_tradeoff", rows)


def fig4_learned_vs_baselines(r, first, out):
    tests = r["sources"]["encoder"]["learned_vs_baselines"]
    names = ["full_history", "living_spec", "existing_team", "always_revise_validate", "always_retrieve_validate", "always_continue"]
    fig, axes = plt.subplots(1, 2, figsize=(10, 3.6), sharex=True)
    rows = []
    for ax, ctrl, title in zip(axes, ("flat", "mealy"), ("Learned flat minus baseline", "Learned Mealy minus baseline")):
        values = [tests[f"learned_{ctrl}_minus_{b}"] for b in names]
        _forest(ax, [SYSTEM_NAMES[b] for b in names], values, "Difference in J (left of zero favours learned)")
        ax.set_title(title)
        rows += [{"controller": ctrl, "baseline": b, **t} for b, t in zip(names, values)]
    axes[1].set_yticklabels([])
    fig.tight_layout()
    _save(fig, out, "fig4_learned_vs_baselines", rows)


def fig5_best_action(r, first, out):
    by = defaultdict(lambda: defaultdict(int))
    for c in r["contexts"]:
        by[c["change_type"]][c["oracle"]] += 1
    types = sorted(by, key=lambda t: by[t]["continue"] / sum(by[t].values()), reverse=True)
    fig, ax = plt.subplots(figsize=(7.5, 3.4))
    y = np.arange(len(types))[::-1]
    left = np.zeros(len(types))
    rows = []
    for a, (name, color) in ACTION.items():
        shares = np.array([100 * by[t][a] / sum(by[t].values()) for t in types])
        ax.barh(y, shares, left=left, color=color, height=0.62, edgecolor=SURFACE, linewidth=2, label=name)
        for yi, l, w in zip(y, left, shares):
            if w >= 12:
                ax.text(l + w / 2, yi, f"{w:.0f}%", ha="center", va="center", color=SURFACE if a != "retrieve_validate" else INK, fontsize=9)
        left += shares
    for t in types:
        rows.append({"change_type": t, "n": sum(by[t].values()), **{a: by[t][a] for a in ACTION}})
    ax.set_yticks(y, [f"{t} (n={sum(by[t].values())})" for t in types])
    ax.set_xlim(0, 100)
    ax.set_xlabel("Share of change points (%)")
    ax.grid(axis="y", visible=False)
    ax.set_title("Which first action scores best depends on the change")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.22), ncol=3)
    _save(fig, out, "fig5_best_action", rows)


def _heatmap(ax, matrix, xlabels, ylabels, fmt="{:.0f}", vmin=0):
    ax.imshow(matrix, cmap=BLUES, vmin=vmin, vmax=100, aspect="auto")
    ax.set_xticks(range(len(xlabels)), xlabels)
    ax.set_yticks(range(len(ylabels)), ylabels)
    ax.grid(False)
    for spine in ax.spines.values():
        spine.set_visible(False)
    ax.set_xticks(np.arange(-0.5, len(xlabels)), minor=True)
    ax.set_yticks(np.arange(-0.5, len(ylabels)), minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=2)
    ax.tick_params(which="minor", length=0)
    for i, row in enumerate(matrix):
        for j, v in enumerate(row):
            if not np.isnan(v):
                ax.text(j, i, fmt.format(v), ha="center", va="center", fontsize=9,
                        color=SURFACE if v > vmin + 0.55 * (100 - vmin) else INK)


def _context_actions(r):
    """Per-context action choice of each decision-making system."""
    actions = {k: v for k, v in r["sources"]["encoder"]["actions"].items()}
    for k in ("full_history", "living_spec"):
        actions[k] = [c[k] for c in r["contexts"]]
    actions["oracle"] = [c["oracle"] for c in r["contexts"]]
    return actions


def fig6_paired_decisions(r, first, out):
    """On probes of the distinguishing fact, a system with the right memory intervenes only when the plan broke."""
    actions = _context_actions(r)
    order = ["oracle", "learned_flat", "learned_mealy", "full_history", "living_spec"]
    probes = [i for i, c in enumerate(r["contexts"]) if c["probe"] and c["pair_type"] in ("deadline", "budget")]
    cols = [(False, "Plan broke (strict history)"), (True, "Plan still valid (flexible history)")]
    matrix, rows = [], []
    for s in order:
        row = []
        for valid, _ in cols:
            idx = [i for i in probes if r["contexts"][i]["plan_valid_after"] == valid]
            share = 100 * np.mean([actions[s][i] != "continue" for i in idx]) if idx and all(actions[s][i] for i in idx) else np.nan
            row.append(share)
            rows.append({"system": s, "plan_still_valid": valid, "n": len(idx), "pct_intervening": share})
        matrix.append(row)
    fig, ax = plt.subplots(figsize=(6.5, 3.4))
    _heatmap(ax, np.array(matrix, dtype=float), [c[1] for c in cols], [SYSTEM_NAMES[s] for s in order])
    ax.set_title("Share of probes where the system intervened (%)\nGood memory is high on the left, low on the right")
    _save(fig, out, "fig6_paired_decisions", rows)


def fig7_success_by_change(r, first, out):
    actions = _context_actions(r)
    ctx = r["contexts"]
    types = sorted({c["change_type"] for c in ctx})
    order = ["oracle", "learned_flat", "learned_mealy", "full_history", "living_spec", "existing_team"]
    matrix, rows = [], []
    for s in order:
        row = []
        for t in types:
            idx = [i for i, c in enumerate(ctx) if c["change_type"] == t]
            if s == "existing_team":
                value = 100 * np.mean([ctx[i]["existing_team_success"] for i in idx])
            else:
                picks = [(i, actions[s][i]) for i in idx if actions[s][i]]
                value = 100 * np.mean([ctx[i]["success"][a] for i, a in picks]) if picks else np.nan
            row.append(value)
            rows.append({"system": s, "change_type": t, "n": len(idx), "pct_success": value})
        matrix.append(row)
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    _heatmap(ax, np.array(matrix, dtype=float), types, [SYSTEM_NAMES[s] for s in order], vmin=70)
    ax.set_title("Full-task success by change type (%); color scale starts at 70")
    _save(fig, out, "fig7_success_by_change", rows)


def fig8_encoder_accuracy(r, first, out):
    before = first["encoder_audit"]["v1"]
    after = r["encoder_audit_final"]["accuracy"]
    fields = [f for f in FIELD_NAMES if f in before and f in after]
    y = np.arange(len(fields))[::-1]
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    rows = []
    for yi, f in zip(y, fields):
        ax.plot([before[f] * 100, after[f] * 100], [yi, yi], color=GRID, lw=3, zorder=1, solid_capstyle="round")
        ax.plot(before[f] * 100, yi, "o", color=SERIES[1], ms=8, mec=SURFACE, mew=1.5, zorder=2)
        ax.plot(after[f] * 100, yi, "s", color=SERIES[0], ms=8, mec=SURFACE, mew=1.5, zorder=2)
        rows.append({"field": f, "first_pass": before[f], "second_pass": after[f]})
    ax.plot([], [], "o", color=SERIES[1], label="First pass (all splits)")
    ax.plot([], [], "s", color=SERIES[0], label="Second pass (final split)")
    ax.set_yticks(y, [FIELD_NAMES[f] for f in fields])
    ax.set_xlim(0, 104)
    ax.set_xlabel("Agreement with the hidden spec (%)")
    ax.grid(axis="y", visible=False)
    ax.set_title("Encoder accuracy before and after the fix (template-generated messages)")
    ax.legend(loc="lower left")
    _save(fig, out, "fig8_encoder_accuracy", rows)


def fig9_recovery(r, first, out):
    before = first["gates"]["headroom_heldout"]["success_by_action"]
    after = r["headroom_final"]["success_by_action"]
    actions = ["retrieve_validate", "revise_validate"]
    y = np.arange(len(actions))[::-1]
    fig, ax = plt.subplots(figsize=(7, 2.6))
    h = 0.34
    rows = []
    a = [100 * before[x] for x in actions]
    b = [100 * after[x] for x in actions]
    ax.barh(y + h / 2 + 0.02, a, height=h, color=SERIES[1], label="First pass (80 tasks)")
    ax.barh(y - h / 2 - 0.02, b, height=h, color=SERIES[0], label="Second pass (69 unseen tasks)")
    for yi, u, v, name in zip(y, a, b, actions):
        ax.text(u + 0.6, yi + h / 2 + 0.02, f"{u:.1f}%", va="center", fontsize=9)
        ax.text(v + 0.6, yi - h / 2 - 0.02, f"{v:.1f}%", va="center", fontsize=9)
        rows.append({"action": name, "first_pass_pct": u, "second_pass_pct": v})
    ax.set_yticks(y, [ACTION[x][0] for x in actions])
    ax.set_xlim(0, 112)
    ax.set_xlabel("Recoveries ending in a valid plan (%)")
    ax.grid(axis="y", visible=False)
    ax.set_title("Recovery success, first vs second pass (different task sets)")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.32), ncol=2)
    _save(fig, out, "fig9_recovery", rows)


def fig10_ablations(r, first, out):
    abl = first.get("ablations", {})
    rows, labels, values = [], [], []
    names = {"summarized": "Summarized context", "role_scoped": "Role-scoped context", "solo": "Single agent", "gpt-4o": "gpt-4o workers"}
    for variant, vname in names.items():
        for action, aname in (("retrieve_validate", "retrieve"), ("revise_validate", "revise")):
            key = f"{variant}|{action}"
            if key in abl:
                d = abl[key]["success_diff"]
                t = {k: d[k] * 100 for k in ("mean", "lo", "hi")}
                labels.append(f"{vname}, {aname} (n={abl[key]['n']})")
                values.append(t)
                rows.append({"variant": variant, "action": action, "n": abl[key]["n"], **t})
    if not values:
        return
    fig, ax = plt.subplots(figsize=(7.5, 3.8))
    _forest(ax, labels, values, "Change in success rate vs main team (percentage points)")
    ax.set_title("Ablations (first pass, matched change points)")
    _save(fig, out, "fig10_ablations", rows)


def fig11_live_comparison(evaluation, out):
    """Live prompts on unused routes, success and cost as two panels so each keeps its own scale."""
    systems = evaluation["summary"]["systems"]
    order = ["our_system", "full_history", "existing_team", "always_retrieve", "always_revise", "always_continue"]
    names = {"our_system": "Our system", "full_history": "Full-history LLM", "existing_team": "Existing team", "always_retrieve": "Always retrieve",
             "always_revise": "Always revise", "always_continue": "Always continue"}
    y = np.arange(len(order))[::-1]
    fig, axes = plt.subplots(1, 2, figsize=(9.5, 3.4), sharey=True)
    success = [systems[s]["success"] * 100 for s in order]
    cost = [systems[s]["mean_usd"] * 1000 for s in order]
    for ax, values, label, fmt, limit in ((axes[0], success, "Valid plan after the change (%)", "{:.0f}%", 112),
                                          (axes[1], cost, "Mean recovery cost ($ per 1,000 changes)", "${:.2f}", max(cost) * 1.2)):
        ax.barh(y, values, height=0.62, color=[SERIES[0] if s == "our_system" else SERIES[1] for s in order])
        for yi, v in zip(y, values):
            ax.text(v + limit * 0.012, yi, fmt.format(v), va="center", fontsize=9)
        ax.set_xlim(0, limit)
        ax.set_xlabel(label)
        ax.grid(axis="y", visible=False)
    axes[0].set_yticks(y, [names[s] for s in order])
    n = evaluation["summary"]
    fig.suptitle(f"Live free-form prompts on unused routes ({n['change_points']} changes from {n['tasks']} tasks)", x=0.01, ha="left", fontsize=12, fontweight="bold")
    fig.tight_layout()
    _save(fig, out, "fig11_live_comparison", [{"system": s, "success": systems[s]["success"], "mean_usd": systems[s]["mean_usd"], "J": systems[s]["J"]} for s in order])


ALL = [fig1_learning_curves, fig2_acquisition_effects, fig3_tradeoff, fig4_learned_vs_baselines, fig5_best_action,
       fig6_paired_decisions, fig7_success_by_change, fig8_encoder_accuracy, fig9_recovery, fig10_ablations]


def render(report, first, out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    _style()
    for fig in ALL:
        fig(report, first, out)
    return sorted(p.name for p in out.glob("*.png"))


if __name__ == "__main__":
    report_path, first_path, out_dir = sys.argv[1:4]
    print(render(json.loads(Path(report_path).read_text()), json.loads(Path(first_path).read_text()), out_dir))
    live = Path(report_path).parent / "app_eval.json"
    if live.exists():
        fig11_live_comparison(json.loads(live.read_text()), Path(out_dir))
