"""OpenRouter client (inference only: judge, paraphrase generator, metric stripping).

Every call returns the model ID that actually served it plus token usage and cost, so results can
be stamped with them and the judge budget estimated from the pilot.
"""

from __future__ import annotations

import asyncio
import os
import random
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from tqdm.asyncio import tqdm_asyncio

from tara_ip.config import Config
from tara_ip.utils import log

# Keys are tried in this order. When one runs out of credit (HTTP 402) the client moves to the
# next, so a long judge run continues on a second key. Same pinned model either way.
KEY_VARS = ("OPENROUTER_API_KEY", "OPENROUTER_API_KEY_2")
# A key with less than this many USD left is skipped at start-up.
MIN_REMAINING_USD = 0.50


def api_keys() -> list[str]:
    from dotenv import load_dotenv

    load_dotenv()
    return [k for k in (os.environ.get(v) for v in KEY_VARS) if k]


def _is_out_of_credit(e: Exception) -> bool:
    return getattr(e, "status_code", None) == 402 or "insufficient credits" in str(e).lower()


@dataclass
class Completion:
    text: str
    requested_model: str
    served_model: str
    prompt_tokens: int
    completion_tokens: int
    cost: float | None


class OpenRouter:
    def __init__(self, cfg: Config):
        from dotenv import load_dotenv
        from openai import AsyncOpenAI

        load_dotenv()
        keys = api_keys()
        if not keys:
            raise RuntimeError("OPENROUTER_API_KEY not set (see .env.example)")
        o = cfg["openrouter"]
        self.clients = [AsyncOpenAI(base_url=o["base_url"], api_key=k, timeout=o["timeout_s"])
                        for k in keys]
        self.active = active_key_index(cfg)
        if self.active > 0:
            log.warning("key 1 is out of credit; using key %d", self.active + 1)
        self.sem = asyncio.Semaphore(o["max_concurrency"])
        self.max_retries = o["max_retries"]
        self.provider = (
            {"order": o["provider_order"], "allow_fallbacks": o["allow_fallbacks"]}
            if o.get("provider_order")
            else None
        )

    async def complete(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.0,
        max_tokens: int = 512,
    ) -> Completion:
        extra: dict = {"usage": {"include": True}}
        if self.provider:
            extra["provider"] = self.provider
        async with self.sem:
            attempt = 0
            while True:
                idx = self.active
                try:
                    r = await self.clients[idx].chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        extra_body=extra,
                    )
                    if not r.choices:
                        raise RuntimeError(f"empty choices: {r}")
                    u = r.usage
                    return Completion(
                        text=r.choices[0].message.content or "",
                        requested_model=model,
                        served_model=r.model,
                        prompt_tokens=getattr(u, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(u, "completion_tokens", 0) or 0,
                        cost=getattr(u, "cost", None),
                    )
                except Exception as e:
                    if _is_out_of_credit(e):
                        if idx + 1 < len(self.clients):
                            if self.active == idx:  # first request to notice switches the key
                                self.active = idx + 1
                                log.warning("key %d out of credit; switching to key %d",
                                            idx + 1, idx + 2)
                            continue
                        raise RuntimeError("all OpenRouter keys are out of credit; top up and "
                                           "re-run (finished work is kept)") from e
                    if attempt == self.max_retries:
                        raise
                    attempt += 1
                    wait = min(60, 2**attempt) + random.random()
                    log.warning("openrouter %s failed (%s); retry in %.1fs", model, e, wait)
                    await asyncio.sleep(wait)


def active_key_index(cfg: Config) -> int:
    """First key with credit left (a key with no limit counts as having credit)."""
    keys = api_keys()
    for i in range(len(keys)):
        rem = key_info(cfg, i).get("limit_remaining")
        if rem is None or rem >= MIN_REMAINING_USD:
            return i
    return len(keys) - 1


def key_info(cfg: Config, index: int = 0) -> dict:
    """Credit status of one API key (GET /auth/key): usage, limit, limit_remaining, ... in USD.

    Returns {} on any failure; this is monitoring only.
    """
    import json
    import urllib.request

    keys = api_keys()
    if index >= len(keys):
        return {}
    key = keys[index]
    req = urllib.request.Request(
        cfg["openrouter"]["base_url"].rstrip("/") + "/auth/key",
        headers={"Authorization": f"Bearer {key}"},
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.load(r).get("data") or {}
    except Exception as e:  # noqa: BLE001
        log.warning("openrouter credit check failed: %s", e)
        return {}
    # Keep numeric fields only (never the key or its label).
    return {k: float(v) for k, v in data.items()
            if isinstance(v, (int, float)) and not isinstance(v, bool)}


async def gather_with_sink(
    jobs: Sequence[Callable[[], Awaitable[dict]]],
    sink: Callable[[list[dict]], None],
    flush_every: int = 50,
    desc: str = "",
) -> None:
    """Run jobs concurrently, flushing finished rows to `sink` in batches (crash-safe)."""
    buf: list[dict] = []

    async def run(job):
        row = await job()
        buf.append(row)
        if len(buf) >= flush_every:
            sink(buf[:])
            buf.clear()

    await tqdm_asyncio.gather(*(run(j) for j in jobs), desc=desc)
    if buf:
        sink(buf)
