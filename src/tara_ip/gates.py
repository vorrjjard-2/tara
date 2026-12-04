"""Persisted go/no-go gate outcomes. Later steps refuse to run until their gate has passed."""

from __future__ import annotations

import datetime as dt

from tara_ip.config import Config
from tara_ip.utils import read_json, write_json

GATES = ("judge", "spread", "replication", "capability")


def gate_path(cfg: Config, name: str):
    return cfg.out_path("gates", f"{name}.json")


def record(cfg: Config, name: str, result: dict) -> dict:
    result = {**result, "recorded_at": dt.datetime.now(dt.timezone.utc).isoformat(),
              **cfg.pinned()}
    write_json(gate_path(cfg, name), result)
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
    if name == "judge" and s.get("judge_model") != cfg["models"]["judge"]:
        raise SystemExit("judge model changed since the judge gate passed; never swap the judge")


def require_preregistered(cfg: Config) -> None:
    """predictions.md filled in and test prompts frozen, before any fine-tuning."""
    pred = cfg.repo_path("predictions_file")
    if not pred.exists() or "TODO" in pred.read_text():
        raise SystemExit("predictions.md still has TODOs: write numeric predictions before training")
    if not cfg.repo_path("test_prompts_file").exists():
        raise SystemExit("test_prompts.json not frozen: freeze test prompts before training")
