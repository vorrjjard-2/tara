"""Optional Weights & Biases logging. Off unless `wandb.enabled` and WANDB_API_KEY is set.

W&B is a mirror for watching runs: the source of truth stays on Drive (adapters, JSONL, CSVs).
Every function here is a no-op when tracking is off, and a W&B failure never stops the pipeline.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from tara_ip.config import Config
from tara_ip.utils import log


def enabled(cfg: Config) -> bool:
    w = cfg.raw.get("wandb") or {}
    return bool(w.get("enabled")) and bool(os.environ.get("WANDB_API_KEY"))


def _run_id(cfg: Config, name: str) -> str:
    # Deterministic id, so a resumed training run continues the same W&B run.
    prefix = (cfg.raw.get("wandb") or {}).get("run_prefix", "v1")
    return re.sub(r"[^A-Za-z0-9_-]", "-", f"{prefix}-{name}")


def init(cfg: Config, name: str, job_type: str, group: str | None = None,
         config: dict | None = None):
    """Start (or resume) a W&B run. Returns the run, or None when tracking is off or fails."""
    if not enabled(cfg):
        return None
    try:
        import wandb

        w = cfg["wandb"]
        return wandb.init(
            project=w["project"],
            entity=w.get("entity") or None,
            name=name,
            id=_run_id(cfg, name),
            resume="allow",
            job_type=job_type,
            group=group,
            config={**cfg.pinned(), **(config or {})},
            reinit="finish_previous",
        )
    except Exception as e:  # noqa: BLE001 — tracking must never break the experiment
        log.warning("wandb init failed (%s); continuing without it", e)
        return None


def finish(run) -> None:
    if run is not None:
        try:
            run.finish()
        except Exception as e:  # noqa: BLE001
            log.warning("wandb finish failed: %s", e)


def log_summary(cfg: Config, name: str, job_type: str, summary: dict | None = None,
                tables: dict | None = None, images: list[Path] | None = None) -> None:
    """One short run holding a result: scalar summary, DataFrame tables and figures."""
    run = init(cfg, name, job_type)
    if run is None:
        return
    try:
        import wandb

        for k, v in (summary or {}).items():
            if isinstance(v, (int, float, bool, str)) or v is None:
                run.summary[k] = v
        payload = {k: wandb.Table(dataframe=df.reset_index()) for k, df in (tables or {}).items()}
        payload.update({p.stem: wandb.Image(str(p)) for p in (images or []) if Path(p).exists()})
        if payload:
            run.log(payload)
    except Exception as e:  # noqa: BLE001
        log.warning("wandb logging failed: %s", e)
    finish(run)
