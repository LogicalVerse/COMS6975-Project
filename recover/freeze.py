"""Freeze and seal: enforce that the final split is only touched after every decision is fixed, and scored once.

`freeze` records a fingerprint of everything that can affect results. Stages that read or generate outcomes on the
final split call `require_frozen`, which refuses unless the current fingerprint matches. `seal` records the single
final analysis; `require_unsealed` refuses a second one.
"""
import datetime
import hashlib
import json
from pathlib import Path

from recover import config
from recover.runtime.mas import load_team, team_hash

_SCIENCE_FILES = ["analysis.py", "eval/metrics.py", "eval/coordinators.py", "learn/acquisition.py", "learn/bank.py",
                  "learn/models.py", "memory/encoder.py", "memory/state.py", "runtime/actions.py", "runtime/mas.py",
                  "tasks/checker.py", "tasks/generator.py", "tools/flights.py"]


class ProtocolError(RuntimeError):
    pass


def fingerprint():
    root = Path(__file__).parent
    files = {f: hashlib.sha256((root / f).read_bytes()).hexdigest()[:12] for f in _SCIENCE_FILES}
    return {"config": config.config_hash(), "team": team_hash(load_team()), "files": files}


def freeze(note=""):
    if config.SEAL_PATH.exists():
        raise ProtocolError("The final analysis has already run; freezing again would invalidate it.")
    manifest = {"date": datetime.date.today().isoformat(), "note": note, "model": config.MODEL,
                "horizon": config.HORIZON_TRANSITIONS, "lambda": config.LAMBDA, "seeds": config.ACQ_SEEDS,
                "tuned": json.loads(config.TUNED_PATH.read_text()) if config.TUNED_PATH.exists() else {},
                "fingerprint": fingerprint()}
    config.FREEZE_PATH.parent.mkdir(parents=True, exist_ok=True)
    config.FREEZE_PATH.write_text(json.dumps(manifest, indent=2))
    return manifest


def require_frozen():
    if not config.FREEZE_PATH.exists():
        raise ProtocolError("The final split is locked: run the `freeze` stage first.")
    frozen = json.loads(config.FREEZE_PATH.read_text())["fingerprint"]
    current = fingerprint()
    if frozen != current:
        changed = [k for k in ("config", "team") if frozen[k] != current[k]]
        changed += [f for f in frozen["files"] if frozen["files"][f] != current["files"].get(f)]
        raise ProtocolError(f"Code or settings changed since the freeze: {changed}. The final split stays locked.")


def require_unsealed():
    if config.SEAL_PATH.exists():
        raise ProtocolError(f"The final analysis already ran ({config.SEAL_PATH}). It may only run once.")


def seal(report_path):
    config.SEAL_PATH.write_text(json.dumps({
        "date": datetime.date.today().isoformat(), "fingerprint": fingerprint(),
        "report_sha256": hashlib.sha256(Path(report_path).read_bytes()).hexdigest()}, indent=2))
