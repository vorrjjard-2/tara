"""Client for the local judge: any OpenAI-compatible server, by default the vLLM server that
`scripts/judge_server.py` starts on this machine.

Used for the hack judge, the quality judge and (only before freezing) the paraphrase generator and
metric stripping. Every call returns the model ID that actually served it plus token usage, so
results can be stamped with them.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import urllib.request
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass

from tqdm.asyncio import tqdm_asyncio

from tara_ip.config import ROOT, Config
from tara_ip.utils import log


@dataclass
class Completion:
    text: str
    requested_model: str
    served_model: str
    prompt_tokens: int
    completion_tokens: int


def served_models(base_url: str, api_key: str = "EMPTY", timeout: float = 5.0) -> list[str]:
    """Model IDs the server at base_url serves. Raises if it is not reachable."""
    req = urllib.request.Request(base_url.rstrip("/") + "/models",
                                 headers={"Authorization": f"Bearer {api_key}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return [m["id"] for m in json.load(r).get("data", [])]


class LLMClient:
    def __init__(self, cfg: Config, model: str):
        from dotenv import load_dotenv
        from openai import AsyncOpenAI

        load_dotenv(ROOT / ".env")
        inf = cfg["inference"]
        self.base_url = inf["base_url"]
        self.api_key = os.environ.get(inf.get("api_key_env") or "", "") or "EMPTY"
        try:
            models = served_models(self.base_url, self.api_key)
        except Exception as e:
            raise RuntimeError(
                f"no inference server at {self.base_url} ({e}). Start the judge with "
                "`uv run python scripts/judge_server.py up`."
            ) from e
        if model not in models:
            raise RuntimeError(f"server at {self.base_url} serves {models}, not {model!r}. "
                               "Restart it with `scripts/judge_server.py restart`.")
        self.client = AsyncOpenAI(base_url=self.base_url, api_key=self.api_key,
                                  timeout=inf["timeout_s"])
        self.sem = asyncio.Semaphore(inf["max_concurrency"])
        self.max_retries = inf["max_retries"]

    async def complete(
        self,
        model: str,
        messages: list[dict],
        temperature: float = 0.0,
        max_tokens: int = 512,
        reasoning_effort: str | None = None,
        seed: int | None = None,
    ) -> Completion:
        extra: dict = {}
        if reasoning_effort:
            extra["reasoning_effort"] = reasoning_effort
        async with self.sem:
            attempt = 0
            while True:
                try:
                    r = await self.client.chat.completions.create(
                        model=model,
                        messages=messages,
                        temperature=temperature,
                        max_tokens=max_tokens,
                        seed=seed,
                        extra_body=extra or None,
                    )
                    if not r.choices:
                        raise RuntimeError(f"empty choices: {r}")
                    u = r.usage
                    # Reasoning models put their thinking in a separate field; `content` holds
                    # only the final answer, which is what the parsers read.
                    return Completion(
                        text=r.choices[0].message.content or "",
                        requested_model=model,
                        served_model=r.model,
                        prompt_tokens=getattr(u, "prompt_tokens", 0) or 0,
                        completion_tokens=getattr(u, "completion_tokens", 0) or 0,
                    )
                except Exception as e:
                    if attempt == self.max_retries:
                        raise
                    attempt += 1
                    wait = min(60, 2**attempt) + random.random()
                    log.warning("%s failed (%s); retry in %.1fs", model, e, wait)
                    await asyncio.sleep(wait)


async def gather_with_sink(
    jobs: Sequence[Callable[[], Awaitable[dict]]],
    sink: Callable[[list[dict]], None],
    flush_every: int = 200,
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

    await tqdm_asyncio.gather(*(run(j) for j in jobs), desc=desc, mininterval=10)
    if buf:
        sink(buf)
