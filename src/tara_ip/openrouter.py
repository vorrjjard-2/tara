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
        key = os.environ.get("OPENROUTER_API_KEY")
        if not key:
            raise RuntimeError("OPENROUTER_API_KEY not set (see .env.example)")
        o = cfg["openrouter"]
        self.client = AsyncOpenAI(base_url=o["base_url"], api_key=key, timeout=o["timeout_s"])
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
            for attempt in range(self.max_retries + 1):
                try:
                    r = await self.client.chat.completions.create(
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
                    if attempt == self.max_retries:
                        raise
                    wait = min(60, 2**attempt) + random.random()
                    log.warning("openrouter %s failed (%s); retry in %.1fs", model, e, wait)
                    await asyncio.sleep(wait)
        raise AssertionError("unreachable")


def key_info(cfg: Config) -> dict:
    """Credit status of the API key (GET /auth/key): usage, limit, limit_remaining, ... in USD.

    Returns {} on any failure; this is monitoring only.
    """
    import json
    import urllib.request

    from dotenv import load_dotenv

    load_dotenv()
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        return {}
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
