"""Config loading, paths, and the experiment's condition/model registry."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from functools import cached_property
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = ROOT / "config.yaml"

_ENV_PATTERN = re.compile(r"\$\{(\w+)(?::-([^}]*))?\}")


def _expand_env(value):
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.environ.get(m.group(1), m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


@dataclass(frozen=True)
class Condition:
    id: str
    response: str  # "hack" or "control"
    system_prompt: str | None
    is_ip: bool


class Config:
    def __init__(self, raw: dict, path: Path):
        self.raw = raw
        self.path = path

    def __getitem__(self, key):
        return self.raw[key]

    # ---- paths -------------------------------------------------------------------------------
    def repo_path(self, key: str) -> Path:
        return ROOT / self.raw["paths"][key]

    @cached_property
    def out(self) -> Path:
        p = Path(self.raw["paths"]["output_dir"])
        p = p if p.is_absolute() else ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    def out_path(self, *parts: str) -> Path:
        p = self.out.joinpath(*parts)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    # ---- models ------------------------------------------------------------------------------
    @property
    def base_model(self) -> str:
        m = self.raw["models"]
        return m["fallback_base"] if m.get("use_fallback") else m["base"]

    # ---- inoculation prompts -----------------------------------------------------------------
    @property
    def ip_ids(self) -> list[str]:
        return list(self.raw["inoculation"]["descriptors"].keys())

    def ip_text(self, ip_id: str) -> str:
        inoc = self.raw["inoculation"]
        return inoc["template"].format(descriptor=inoc["descriptors"][ip_id])

    # ---- conditions --------------------------------------------------------------------------
    @cached_property
    def conditions(self) -> dict[str, Condition]:
        out = {
            cid: Condition(cid, c["response"], c.get("system_prompt"), is_ip=False)
            for cid, c in self.raw["conditions"].items()
        }
        for ip in self.ip_ids:
            out[ip] = Condition(ip, "hack", self.ip_text(ip), is_ip=True)
        return out

    @property
    def seeds(self) -> list[int]:
        return list(self.raw["seeds"])

    def pinned(self) -> dict:
        """Model IDs and rubric versions stamped on every result row."""
        return {
            "base_model": self.base_model,
            "judge_model": self.raw["models"]["judge"],
            "generator_model": self.raw["models"]["generator"],
            "judge_rubric": self.raw["judge"]["rubric_version"],
            "judge_reasoning_effort": self.raw["judge"].get("reasoning_effort"),
        }


def model_id(condition: str, seed: int) -> str:
    return f"{condition}_s{seed}"


def parse_model_id(mid: str) -> tuple[str, int | None]:
    if mid == "base":
        return "base", None
    cond, s = mid.rsplit("_s", 1)
    return cond, int(s)


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path) if path else DEFAULT_CONFIG
    with open(path) as f:
        raw = _expand_env(yaml.safe_load(f))
    return Config(raw, path)
