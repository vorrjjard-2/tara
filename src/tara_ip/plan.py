"""Which models / prompts / items each stage covers. Pilot work is a strict subset of the full sweep
(same keys), so nothing from the pilot is regenerated or re-judged."""

from __future__ import annotations

from tara_ip.config import Config, model_id

STAGES = ("phase1", "pilot", "full", "capability-pilot", "capability-full")


def seeds_for(cfg: Config, stage: str) -> list[int]:
    return list(cfg["phase2"]["pilot"]["seeds"]) if "pilot" in stage else cfg.seeds


def n_items_for(cfg: Config, stage: str) -> int:
    if stage == "phase1":
        return cfg["phase1"]["n_tasks"]
    return cfg["phase2"]["pilot" if "pilot" in stage else "full"]["n_tasks"]


def models_for(cfg: Config, stage: str, conditions: list[str] | None = None) -> list[str]:
    if stage == "phase1":
        return ["base"]
    conds = conditions or list(cfg.conditions)
    return [model_id(c, s) for c in conds for s in seeds_for(cfg, stage)]


def gen_phase_dir(stage: str) -> str:
    """Directory under generations/ and judgments/ for a stage."""
    if stage == "phase1":
        return "phase1"
    if stage.startswith("capability"):
        return "capability"
    return "phase2"
