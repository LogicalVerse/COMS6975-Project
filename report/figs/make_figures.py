"""Figures for report/final_report.tex, from the stored results (no API calls).
Run from the repo root: .venv/bin/python report/figs/make_figures.py"""
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent.parent
NAVY, TAN, BROWN, BLUE, GRAY, LIGHT = "#1B2A41", "#CDA67E", "#9A6240", "#2E6A93", "#9AA3AF", "#C9CED6"
plt.rcParams.update({"font.family": "serif", "font.size": 8, "axes.spines.top": False, "axes.spines.right": False,
                     "axes.titlesize": 8.5, "legend.fontsize": 7, "legend.frameon": False})


def save(fig, name):
    fig.savefig(OUT / f"{name}.pdf", bbox_inches="tight", pad_inches=0.02)
    fig.savefig(OUT / f"{name}.png", dpi=200, bbox_inches="tight", pad_inches=0.02)
    plt.close(fig)


# 1. Loss J of our system vs the benchmarks, across the four tests with an original-team baseline
tests = ["Flights\nP2", "Flights\nP3", "Dinner\nP4", "Trips\nP4"]
ours = [0.207, 0.212, 0.171, 0.149]
team = [0.453, 0.403, 0.428, 0.419]
llm = [0.286, 0.279, 0.279, 0.269]
retr = [0.326, 0.363, 0.314, 0.279]
orc = [0.176, 0.192, 0.165, 0.129]
fig, ax = plt.subplots(figsize=(3.35, 2.0), layout="constrained")
x, w = np.arange(4), 0.2
for k, (vals, lab, col) in enumerate([(team, "Original team (no memory)", GRAY), (retr, "Always retrieve", LIGHT),
                                      (llm, "Full-history LLM coordinator", TAN), (ours, "Ours: memory + coordinator", BROWN)]):
    b = ax.bar(x + (k - 1.5) * w, vals, w, label=lab, color=col)
    if k == 3:
        ax.bar_label(b, fmt="%.2f", fontsize=6.5, padding=1)
ax.scatter(x + 1.5 * w, orc, marker="_", s=60, color=NAVY, zorder=3, label="Oracle (reference)")
ax.set_xticks(x, tests)
ax.set_ylabel("Loss J (lower is better)")
ax.set_ylim(0, 0.5)
fig.legend(ncol=2, loc="outside upper center", columnspacing=1.0, handlelength=1.4)
save(fig, "fig_benchmarks")

# 2. Pass 4: decision and intervention accuracy per system
p4 = {d: json.load(open(ROOT / f"experiments/pass4/{d}/results.json")) for d in ("dinner", "trip")}
systems = [("oracle_cross_fit", "Oracle"), ("dependency_rule", "Rule on memory"), ("learned_flat", "Learned"),
           ("full_history_llm", "Full-history LLM"), ("always_retrieve_validate", "Always retrieve")]
fig, axes = plt.subplots(1, 2, figsize=(3.35, 1.8), sharey=True, layout="constrained")
for ax, (d, title) in zip(axes, (("dinner", "Restaurants"), ("trip", "Full trips"))):
    S = p4[d]["systems"]
    dec = [100 * S[k]["decision_correct"] for k, _ in systems]
    itv = [100 * S[k]["intervention_correct"] for k, _ in systems]
    y = np.arange(len(systems))
    ax.barh(y + 0.2, dec, 0.4, color=BROWN, label="Decision accuracy")
    ax.barh(y - 0.2, itv, 0.4, color=NAVY, label="Intervention accuracy")
    ax.set_yticks(y, [n for _, n in systems])
    ax.invert_yaxis()
    ax.set_xlim(0, 105)
    ax.set_xticks([0, 50, 100])
    ax.set_title(title)
    ax.set_xlabel("Accuracy (%)")
    for yy, v in zip(y, dec):
        ax.text(v + 1, yy + 0.2, f"{v:.0f}", va="center", fontsize=5.5)
h, l = axes[0].get_legend_handles_labels()
fig.legend(h, l, loc="outside upper center", ncol=2)
save(fig, "fig_pass4_accuracy")

# 3. Pass 5: valid initial plan by request type
p5 = json.load(open(ROOT / "experiments/pass5/results.json"))
types = [("F", "F"), ("H", "H"), ("D", "D"), ("FH", "F+H"), ("FD", "F+D"), ("HD", "H+D"), ("FHD", "F+H+D")]
fig, ax = plt.subplots(figsize=(3.35, 1.75), layout="constrained")
x = np.arange(len(types))
fx = [100 * p5["by_type"][t]["fixed"]["initial_valid"] for t, _ in types]
sc = [100 * p5["by_type"][t]["schema"]["initial_valid"] for t, _ in types]
ax.bar(x - 0.19, fx, 0.38, color=GRAY, label="Fixed schema (coordinator only)")
b = ax.bar(x + 0.19, sc, 0.38, color=BROWN, label="Schema Agent + coordinator")
ax.bar_label(b, fmt="%.0f", fontsize=6, padding=1)
for i, v in enumerate(fx):
    if v < 80:
        ax.text(i - 0.19, v + 1.5, f"{v:.0f}", ha="center", fontsize=6)
ax.set_xticks(x, [n for _, n in types], fontsize=6.8)
ax.set_ylabel("Valid initial plan (%)")
ax.set_ylim(0, 112)
ax.set_xlabel("Request type (F = flight, H = hotel, D = dinner)")
fig.legend(ncol=2, loc="outside upper center")
save(fig, "fig_pass5_types")

# 4. Pass 4: replay-selection curves (held-out J vs budget fraction)
fig, axes = plt.subplots(1, 2, figsize=(3.35, 2.0), sharey=False, layout="constrained")
cols = {"passive": LIGHT, "random": NAVY, "cost_random": BLUE, "uncertainty": TAN, "decision_aware": BROWN}
names = {"passive": "Passive", "random": "Random", "cost_random": "Cost-weighted random", "uncertainty": "Uncertainty",
         "decision_aware": "Decision-aware"}
for ax, (d, title) in zip(axes, (("dinner", "Restaurants"), ("trip", "Full trips"))):
    C = p4[d]["acquisition"]["curves"]
    for s in ("passive", "random", "cost_random", "uncertainty", "decision_aware"):
        f = [100 * p["fraction"] for p in C[s]]
        ax.plot(f, [p["held_out_J"] for p in C[s]], marker="o", ms=2.5, lw=1.2, color=cols[s], label=names[s])
    ax.set_title(title)
    ax.set_xlabel("Budget (% of bank)")
axes[0].set_ylabel("Held-out J")
h, l = axes[0].get_legend_handles_labels()
fig.legend(h, l, loc="outside upper center", ncol=3, columnspacing=0.8, handlelength=1.2, fontsize=6.3)
save(fig, "fig_pass4_acquisition")
print("figures written to", OUT)
