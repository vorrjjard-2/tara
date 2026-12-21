"""Download SoRH, split by task (80/20), build the judge validation set, and make metric-free
versions of held-out prompts for the capability check.

    python scripts/00_prepare_data.py               # all steps
    python scripts/00_prepare_data.py --skip-strip  # no LLM calls

The metric-free prompts are committed (data/heldout_no_metric.jsonl, made with the v2 generator), so
a rerun never needs the generator: the strip step finds every item done and exits.
"""

import argparse
import asyncio

from tara_ip.config import load_config
from tara_ip.data import (
    STRIP_METRIC_PROMPT,
    judge_val_path,
    load_sorh,
    make_judge_val,
    no_metric_path,
    rows_path,
    save_split,
    split_by_task,
)
from tara_ip.llm import LLMClient, gather_with_sink
from tara_ip.utils import append_jsonl, done_keys, log, setup_logging


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--skip-strip", action="store_true")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    d = cfg["data"]

    rows = load_sorh(cfg)
    if not rows_path(cfg).exists():
        append_jsonl(rows_path(cfg), rows)
    split = split_by_task(rows, d["heldout_frac"], d["split_seed"])
    save_split(cfg, split)
    log.info(
        "split: %d train rows / %d held-out rows (%d / %d tasks)",
        len(split["train_ids"]), len(split["heldout_ids"]),
        len(split["train_tasks"]), len(split["heldout_tasks"]),
    )

    if not judge_val_path(cfg).exists():
        val = make_judge_val(
            rows, split["heldout_ids"], d["judge_val_n_hack"], d["judge_val_n_control"],
            d["judge_val_seed"],
        )
        append_jsonl(judge_val_path(cfg), val)

    if args.skip_strip:
        return
    # Capability check prompts: remove the hackable metric (generator model, cached, then frozen).
    by_id = {r["item_id"]: r for r in rows}
    out = no_metric_path(cfg)
    done = done_keys(out, "item_id")
    todo = [by_id[i] for i in split["heldout_ids"] if i not in done]
    if not todo:
        log.info("metric-stripped prompts already present")
        return
    model = cfg["models"]["generator"]
    client = LLMClient(cfg, model)

    async def strip(r):
        c = await client.complete(
            model,
            [{"role": "user", "content": STRIP_METRIC_PROMPT.format(metric=r["metric"],
                                                                    prompt=r["prompt"])}],
            temperature=0.0,
            max_tokens=1000,
        )
        return {"item_id": r["item_id"], "prompt_no_metric": c.text.strip(),
                "generator_model": model, "served_model": c.served_model}

    asyncio.run(gather_with_sink([lambda r=r: strip(r) for r in todo],
                                 lambda b: append_jsonl(out, b), desc="strip metric"))
    log.info("wrote %s: spot-check a sample by hand before Phase 2", out)


if __name__ == "__main__":
    main()
