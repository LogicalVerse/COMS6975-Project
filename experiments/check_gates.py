"""Training gates for the autopilot. Reads train-only results; exit code 1 stops before the final split is touched.
Thresholds were written before any second-pass training result existed."""
import json
import sys
from pathlib import Path

report = json.loads(Path(sys.argv[1]).read_text())
h, comp, fid, enc = report["headroom_train"], report["competence_train"], report["fidelity"], report["encoder_audit_train"]
acc = enc["accuracy"]
strengths = [v for k, v in acc.items() if "strength" in k]
checks = {
    "valid initial plans >= 95%": comp["valid_initial_plan"] >= 0.95,
    "no history without memory records": enc["histories_without_records"] == 0,
    "encoder strength accuracy >= 90%": min(strengths) >= 0.90,
    "restored runs valid >= 90%": fid["restored_valid"] >= 0.90,
    "retrieve finishes >= 95%": h["completed_by_action"]["retrieve_validate"] >= 0.95,
    "revise finishes >= 95%": h["completed_by_action"]["revise_validate"] >= 0.95,
    "action choice matters (gap interval above 0)": h["gap_best_fixed_minus_oracle"]["lo"] > 0,
}
for name, ok in checks.items():
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
print(json.dumps({"competence": comp, "fidelity": fid, "completed": h["completed_by_action"], "success": h["success_by_action"],
                  "oracle_mix": h["oracle_action_mix"], "encoder": acc, "tuned": report["tuned"]}, indent=1))
sys.exit(0 if all(checks.values()) else 1)
