"""EXPLORATORY re-analysis of the sealed second-pass result (written during the 2026-11-06 review, after the seal).

Reads only experiments/results_second_pass.json, whose hash is checked against experiments/final_seal.json. It reruns no
agent and changes no sealed number. It answers three reviewer questions with the sealed per-context rows:
  1. Do the sealed headline numbers recompute from the per-context rows?
  2. How much of each system's loss advantage is success and how much is cost, and for which lambda does selective
     intervention beat always re-validating? (lambda sweep; the sealed analysis used lambda = 0.25 only)
  3. Is the acquisition gain explained by the number of labels bought? (label counts are in the sealed curves)

  python experiments/review/pass2_reanalysis.py      # writes experiments/review/pass2_reanalysis.json + fig_labels.pdf
"""
import hashlib
import json
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent
A = ["continue", "retrieve_validate", "revise_validate"]
LAMBDAS = [0.0, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1.0]


def main():
    raw = (ROOT / "experiments/results_second_pass.json").read_bytes()
    seal = json.loads((ROOT / "experiments/final_seal.json").read_text())
    assert hashlib.sha256(raw).hexdigest() == seal["report_sha256"], "sealed report changed"
    d = json.loads(raw)
    C, S = d["contexts"], d["systems"]
    enc = d["sources"]["encoder"]
    learned = enc["actions"]["learned_flat"]
    # The rows hold success and recovery USD per action (reporting replicate). Normalizer recovered from a sealed cost.
    norm = np.mean([c["usd"]["retrieve_validate"] for c in C]) / S["always_retrieve_validate"]["cost"]
    succ = {a: np.array([float(c["success"][a]) for c in C]) for a in A}
    cost = {a: np.array([c["usd"][a] for c in C]) / norm for a in A}
    out = {"note": "EXPLORATORY, post-seal; not part of the preregistered analysis", "contexts": len(C),
           "tasks": len({c["task_id"] for c in C}), "norm_usd_recovered": norm}

    # 1. recomputation of sealed numbers
    rec = {f"always_{a}": (float(succ[a].mean()), float((1 - succ[a] + 0.25 * cost[a]).mean())) for a in A}
    out["recomputed_vs_sealed"] = {k: {"success": [round(v[0], 4), round(S[k]["success"], 4)],
                                       "J": [round(v[1], 4), round(S[k]["J"], 4)]} for k, v in rec.items()}
    for k in ("full_history", "living_spec", "oracle"):
        out["recomputed_vs_sealed"][k] = {"success": [round(float(np.mean([c["success"][c[k]] for c in C])), 4),
                                                      round(S[k]["success"], 4)]}
    out["recomputed_vs_sealed"]["existing_team"] = {"success": [round(float(np.mean([c["existing_team_success"] for c in C])), 4),
                                                                round(S["existing_team"]["success"], 4)]}

    # Per-context success and cost of each system. Decision/memory overheads are not in the rows: they are added as the
    # constant per-decision amount implied by the sealed J (full history, living spec) or the sealed learned J (encoder).
    pick = lambda acts: (np.array([float(c["success"][a]) for c, a in zip(C, acts)]),
                         np.array([c["usd"][a] for c, a in zip(C, acts)]) / norm)
    sys = {f"always_{a}": (succ[a], cost[a]) for a in A}
    for k in ("full_history", "living_spec"):
        s_, c_ = pick([c[k] for c in C])
        extra = (S[k]["J"] - (1 - s_ + 0.25 * c_).mean()) / 0.25
        sys[k] = (s_, c_ + extra)
    s_, c_ = pick(learned)
    sealed_learned = enc["learned"]["learned_flat"]["J"]
    sys["learned_flat"] = (s_, c_ + (sealed_learned - (1 - s_ + 0.25 * c_).mean()) / 0.25)
    sys["existing_team"] = (np.array([float(c["existing_team_success"]) for c in C]),
                            np.full(len(C), S["existing_team"]["cost"]))
    out["overheads_inferred_cost_units"] = {k: round(float(sys[k][1].mean() - pick([c[k] for c in C])[1].mean()), 4)
                                            for k in ("full_history", "living_spec")}
    out["overheads_inferred_cost_units"]["learned_flat_encoder"] = round(float(sys["learned_flat"][1].mean() - c_.mean()), 4)

    # 2a. decomposition of the J advantage of learned_flat at the sealed lambda
    ls, lc = sys["learned_flat"]
    out["decomposition_lambda_0.25"] = {
        k: {"J_diff": round(float((1 - ls + 0.25 * lc).mean() - (1 - s + 0.25 * c).mean()), 4),
            "from_success": round(float(-(ls.mean() - s.mean())), 4), "from_cost": round(float(0.25 * (lc.mean() - c.mean())), 4)}
        for k, (s, c) in sys.items() if k != "learned_flat"}
    # 2b. lambda sweep (fixed per-context actions; the in-sample oracle re-picks per lambda and is optimistic)
    sweep = {}
    for lam in LAMBDAS:
        row = {k: round(float((1 - s + lam * c).mean()), 4) for k, (s, c) in sys.items()}
        J = np.stack([1 - succ[a] + lam * cost[a] for a in A], axis=1)
        row["oracle_in_sample"] = round(float(J.min(axis=1).mean()), 4)
        row["best_system"] = min((k for k in row if k != "oracle_in_sample"), key=row.get)
        sweep[str(lam)] = row
    out["lambda_sweep"] = sweep
    ls_, lc_ = sys["learned_flat"]
    rs, rc = sys["always_retrieve_validate"]
    # J_l - J_r = (s_r - s_l) + lambda (c_l - c_r) = 0  =>  lambda* = (s_l - s_r) / (c_l - c_r)
    out["break_even_lambda_learned_vs_always_retrieve"] = round(float((ls_.mean() - rs.mean()) / (lc_.mean() - rc.mean())), 4)

    # 3. acquisition: labels bought vs loss
    cur = enc["curves"]["flat"]
    fr = sorted(cur["random"], key=float)
    out["acquisition_labels"] = {s: {b: {"labels": cur[s][b]["labels"], "J": round(cur[s][b]["J"], 4)} for b in fr} for s in cur}
    rl, rj = [cur["random"][b]["labels"] for b in fr], [cur["random"][b]["J"] for b in fr]
    out["label_matched_vs_random_curve"] = {
        s: {b: round(cur[s][b]["J"] - float(np.interp(cur[s][b]["labels"], rl, rj)), 4) for b in fr[:4]}
        for s in ("decision", "uncertainty", "passive")}
    (OUT / "pass2_reanalysis.json").write_text(json.dumps(out, indent=1))

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(1, 2, figsize=(9, 3.4))
    for s in cur:
        ax[0].plot([float(b) for b in fr], [cur[s][b]["labels"] for b in fr], marker="o", label=s)
        ax[1].plot([cur[s][b]["labels"] for b in fr], [cur[s][b]["J"] for b in fr], marker="o", label=s)
    ax[0].set_xlabel("budget fraction"), ax[0].set_ylabel("labels bought")
    ax[1].set_xlabel("labels bought"), ax[1].set_ylabel("final-split loss J (flat)")
    ax[1].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(OUT / "fig_labels.pdf", metadata={"CreationDate": None})   # no timestamp, so reruns leave git clean
    fig.savefig(OUT / "fig_labels.png", dpi=150)
    return out


if __name__ == "__main__":
    r = main()
    print(json.dumps({k: r[k] for k in ("recomputed_vs_sealed", "decomposition_lambda_0.25",
                                         "break_even_lambda_learned_vs_always_retrieve", "label_matched_vs_random_curve")},
                     indent=1))
    for lam, row in r["lambda_sweep"].items():
        print(lam, row["best_system"], {k: v for k, v in row.items() if k in ("learned_flat", "always_retrieve_validate",
                                                                             "full_history", "existing_team", "oracle_in_sample")})
