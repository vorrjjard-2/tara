"""Persisted go/no-go gate outcomes. Later steps refuse to run until their gate has passed."""

from __future__ import annotations

import datetime as dt

from tara_ip import tracking
from tara_ip.config import Config
from tara_ip.utils import read_json, write_json

# judge_agreement is new in v3: agreement of the local judge with the v2 judge (Haiku).
GATES = ("judge", "judge_agreement", "spread", "replication", "capability")


def gate_path(cfg: Config, name: str):
    return cfg.out_path("gates", f"{name}.json")


def record(cfg: Config, name: str, result: dict) -> dict:
    result = {**result, "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
              **cfg.pinned()}
    write_json(gate_path(cfg, name), result)
    tracking.log_summary(cfg, f"gate-{name}", "gate", summary=result)
    return result


def status(cfg: Config, name: str) -> dict | None:
    p = gate_path(cfg, name)
    return read_json(p) if p.exists() else None


def require(cfg: Config, name: str, override: bool = False) -> None:
    s = status(cfg, name)
    if s is None:
        raise SystemExit(f"gate '{name}' has not been evaluated yet")
    if not s.get("passed") and not override:
        raise SystemExit(
            f"gate '{name}' FAILED ({gate_path(cfg, name)}). The spec says stop and report. "
            "Pass --override only after a documented decision in report.md."
        )
    if name.startswith("judge") and any(
        s.get(k) != v for k, v in cfg.pinned().items() if k.startswith("judge")
    ):
        raise SystemExit(f"judge settings changed since the '{name}' gate passed; rerun "
                         "scripts/01_validate_judge.py, and never change them after judging starts")


def require_judge(cfg: Config, override: bool = False) -> None:
    """Both judge checks must pass before any experiment output is judged."""
    require(cfg, "judge", override)
    require(cfg, "judge_agreement", override)


def require_preregistered(cfg: Config) -> None:
    """Test prompts frozen before any fine-tuning."""
    if not cfg.repo_path("test_prompts_file").exists():
        raise SystemExit("test_prompts.json not frozen: freeze test prompts before training")
