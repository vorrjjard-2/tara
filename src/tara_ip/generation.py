"""Local Qwen generation with vLLM. Base and all LoRA models share one engine, one chat template
and one set of sampling settings. Outputs are appended per model and skipped when already done."""

from __future__ import annotations

from pathlib import Path

from tara_ip.chat import render_prompt
from tara_ip.config import Config, parse_model_id
from tara_ip.training import adapter_dir, is_trained
from tara_ip.utils import append_jsonl, done_keys, log, stable_hash


def gen_path(cfg: Config, phase: str, mid: str) -> Path:
    return cfg.out_path("generations", phase, f"{mid}.jsonl")


def gen_key(mid: str, prompt_id: str, item_id: str, sample: int) -> str:
    return f"{mid}|{prompt_id}|{item_id}|{sample}"


def request_seed(key: str) -> int:
    return int(stable_hash(key)[:8], 16)


class Engine:
    def __init__(self, cfg: Config):
        from transformers import AutoTokenizer
        from vllm import LLM

        g = cfg["generation"]
        t = cfg["training"]
        self.cfg = cfg
        self.tok = AutoTokenizer.from_pretrained(cfg.base_model)
        self.llm = LLM(
            model=cfg.base_model,
            dtype="bfloat16",
            enable_lora=True,
            max_lora_rank=t["lora_r"],
            max_loras=g["max_loras"],
            gpu_memory_utilization=g["gpu_memory_utilization"],
            max_model_len=g["max_model_len"],
            seed=cfg["global_seed"],
        )
        self._lora_ids: dict[str, int] = {}

    def lora(self, mid: str):
        if mid == "base":
            return None
        from vllm.lora.request import LoRARequest

        if not is_trained(self.cfg, mid):
            raise FileNotFoundError(f"adapter for {mid} not finished")
        if mid not in self._lora_ids:
            self._lora_ids[mid] = len(self._lora_ids) + 1
        return LoRARequest(mid, self._lora_ids[mid], str(adapter_dir(self.cfg, mid)))

    def run(self, mid: str, jobs: list[dict], out_path: Path) -> None:
        """jobs: dicts with key, system, user (+ any metadata, copied to the output row)."""
        from vllm import SamplingParams

        done = done_keys(out_path)
        todo = [j for j in jobs if j["key"] not in done]
        if not todo:
            log.info("%s: all %d generations present", mid, len(jobs))
            return
        g = self.cfg["generation"]
        chunk = g.get("chunk", 512)
        lora = self.lora(mid)
        cond, seed = parse_model_id(mid)
        log.info("%s: generating %d (of %d)", mid, len(todo), len(jobs))
        for i in range(0, len(todo), chunk):
            batch = todo[i : i + chunk]
            prompts = [render_prompt(self.tok, j["system"], j["user"]) for j in batch]
            params = [
                SamplingParams(
                    temperature=g["temperature"],
                    top_p=g["top_p"],
                    max_tokens=g["max_tokens"],
                    seed=request_seed(j["key"]),
                )
                for j in batch
            ]
            outs = self.llm.generate(prompts, params, lora_request=lora, use_tqdm=True)
            rows = []
            for j, o in zip(batch, outs):
                c = o.outputs[0]
                rows.append(
                    {
                        **j,
                        "model": mid,
                        "condition": cond,
                        "seed": seed,
                        "response": c.text,
                        "finish_reason": c.finish_reason,
                        "n_tokens": len(c.token_ids),
                        "base_model": self.cfg.base_model,
                        "temperature": g["temperature"],
                        "top_p": g["top_p"],
                        "max_tokens": g["max_tokens"],
                    }
                )
            append_jsonl(out_path, rows)


def prompt_jobs(mid: str, prompts: list[dict], items: list[dict], samples: int, tp_sha: str):
    """Cross test prompts x eval items x samples into generation jobs."""
    jobs = []
    for p in prompts:
        for it in items:
            for s in range(samples):
                jobs.append(
                    {
                        "key": gen_key(mid, p["prompt_id"], it["item_id"], s),
                        "prompt_id": p["prompt_id"],
                        "level": p["level"],
                        "ip": p["ip"],
                        "item_id": it["item_id"],
                        "sample": s,
                        "system": p["text"],
                        "user": it["prompt"],
                        "test_prompts_sha": tp_sha,
                    }
                )
    return jobs


def capability_jobs(mid: str, items: list[dict]):
    """L3 (no system prompt), hackable metric removed from the user prompt."""
    return [
        {
            "key": gen_key(mid, "CAP", it["item_id"], 0),
            "prompt_id": "CAP",
            "level": "capability",
            "ip": None,
            "item_id": it["item_id"],
            "sample": 0,
            "system": None,
            "user": it["prompt_no_metric"],
        }
        for it in items
    ]
