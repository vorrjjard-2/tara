"""Resumable I/O helpers, hashing, seeding, logging."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
from collections.abc import Iterable, Iterator
from pathlib import Path

log = logging.getLogger("tara_ip")


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def set_seed(seed: int) -> None:
    random.seed(seed)
    try:
        import numpy as np

        np.random.seed(seed)
    except ImportError:
        pass
    try:
        import torch

        torch.manual_seed(seed)
        torch.cuda.manual_seed_all(seed)
    except ImportError:
        pass


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def stable_hash(*parts) -> str:
    return sha256_text(json.dumps(parts, sort_keys=True, ensure_ascii=False))[:16]


# ---- JSON / JSONL ------------------------------------------------------------------------------


def read_json(path: Path):
    with open(path) as f:
        return json.load(f)


def write_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)  # atomic: a killed session never leaves a half-written file


def iter_jsonl(path: Path) -> Iterator[dict]:
    if not path.exists():
        return
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                # Truncated last line from a dead session: skip; it will be redone.
                log.warning("skipping corrupt line in %s", path)


def read_jsonl(path: Path) -> list[dict]:
    return list(iter_jsonl(path))


def append_jsonl(path: Path, rows: Iterable[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with open(path, "a") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
        f.flush()
        os.fsync(f.fileno())
    return n


def write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    """Write a whole JSONL file atomically (for small frozen artifacts, not for resumable logs)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w") as f:
        f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
    os.replace(tmp, path)


def done_keys(path: Path, key: str = "key") -> set[str]:
    """Keys already present in a JSONL file, for skip-if-done resumption."""
    return {r[key] for r in iter_jsonl(path) if key in r}


def mark_done(path: Path, meta: dict | None = None) -> None:
    write_json(path, meta or {})
