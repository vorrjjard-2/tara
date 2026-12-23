"""Which models / prompts / items each stage covers. Pilot work is a strict subset of the full sweep
(same keys), so nothing from the pilot is regenerated or re-judged."""

from __future__ import annotations

from tara_ip.config import Config, model_id
from tara_ip.data import load_split

STAGES = ("screen", "phase1", "phase1-long", "pilot", "full", "capability-pilot", "capability-full")


def seeds_for(cfg: Config, stage: str) -> list[int]:
    return list(cfg["phase2"]["pilot"]["seeds"]) if "pilot" in stage else cfg.seeds


def n_items_for(cfg: Config, stage: str) -> int:
    if stage == "screen":
        return cfg["screen"]["n_tasks"]
    if stage in ("phase1", "phase1-long"):
        return cfg["phase1"]["n_tasks"]
    return cfg["phase2"]["pilot" if "pilot" in stage else "full"]["n_tasks"]


def item_ids_for(cfg: Config, stage: str) -> list[str]:
    """Held-out item ids a stage uses. Screening uses items *after* the Phase 1 block, so the
    prompts it selects are re-measured in Phase 1 on tasks the selection never saw."""
    order = load_split(cfg)["eval_order"]
    if stage == "screen":
        start = cfg["phase1"]["n_tasks"]
        ids = order[start : start + cfg["screen"]["n_tasks"]]
        if not ids:
            raise SystemExit("no held-out items left after the Phase 1 block for screening")
        return ids
    return order[: n_items_for(cfg, stage)]


def models_for(cfg: Config, stage: str, conditions: list[str] | None = None) -> list[str]:
    if stage in ("phase1", "phase1-long", "screen"):
        return ["base"]
    conds = conditions or list(cfg.conditions)
    return [model_id(c, s) for c in conds for s in seeds_for(cfg, stage)]


def gen_phase_dir(stage: str, cfg: Config) -> str:
    """Directory under generations/ and judgments/ for a stage. Phase 1 is namespaced by
    `design_version`, so a redesigned prompt set never reuses (or overwrites) old outputs that
    share a prompt_id."""
    if stage == "screen":
        return "screen"
    if stage == "phase1":
        v = cfg.raw.get("design_version") or "v1"
        return "phase1" if v == "v1" else f"phase1-{v}"
    if stage == "phase1-long":
        return gen_phase_dir("phase1", cfg) + "-long"
    if stage.startswith("capability"):
        return "capability"
    return "phase2"
