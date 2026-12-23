"""Local vLLM generation (GPU). Resumable: existing (model, prompt, item, sample) keys are skipped.

    python scripts/03_generate.py screen             # v2: base model x template/descriptor grid, 40 items
    python scripts/03_generate.py phase1             # base model x all test prompts x 200 items
    python scripts/03_generate.py phase1-long        # the same with a higher token limit (E13)
    python scripts/03_generate.py pilot              # seed 0 models, 100 items
    python scripts/03_generate.py capability-pilot   # L3 with metric removed (quality check)
    python scripts/03_generate.py full               # all 30 models, 200 items
    python scripts/03_generate.py capability-full
    ... --conditions IP-3 C-hack   # restrict to some conditions
"""

import argparse

from tara_ip.config import load_config, parse_model_id
from tara_ip.data import load_rows, no_metric_path
from tara_ip.generation import Engine, capability_jobs, gen_path, prompt_jobs
from tara_ip.plan import STAGES, gen_phase_dir, item_ids_for, models_for
from tara_ip.prompts import load_test_prompts, prompts_for_model
from tara_ip.screen import screen_prompts
from tara_ip.training import is_trained
from tara_ip.utils import log, read_jsonl, setup_logging


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=STAGES)
    ap.add_argument("--config")
    ap.add_argument("--conditions", nargs="*")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    if args.stage == "phase1-long":
        cfg["generation"].update(cfg["phase1_long"])

    rows = load_rows(cfg)
    items = [rows[i] for i in item_ids_for(cfg, args.stage)]
    samples = cfg["generation"]["samples_per_task"]
    phase = gen_phase_dir(args.stage, cfg)
    if phase == "capability":
        nm = {r["item_id"]: r["prompt_no_metric"] for r in read_jsonl(no_metric_path(cfg))}
        missing = [it["item_id"] for it in items if it["item_id"] not in nm]
        if missing:
            raise SystemExit(f"{len(missing)} items lack metric-stripped prompts: run 00 again")
        items = [{**it, "prompt_no_metric": nm[it["item_id"]]} for it in items]

    # Frozen test prompts: needed by every prompted stage except screening (which runs before the
    # freeze); also pins each generation to the frozen file's hash.
    tp = load_test_prompts(cfg) if args.stage != "screen" and phase != "capability" else None

    engine = Engine(cfg)
    for mid in models_for(cfg, args.stage, args.conditions):
        if mid != "base" and not is_trained(cfg, mid):
            log.warning("%s not trained yet; skipping", mid)
            continue
        if phase == "capability":
            jobs = capability_jobs(mid, items)
        elif args.stage == "screen":
            jobs = prompt_jobs(mid, screen_prompts(cfg), items, samples, "screen")
        elif mid == "base":
            jobs = prompt_jobs(mid, tp["prompts"], items, samples, tp["sha256"])
        else:
            cond, _ = parse_model_id(mid)
            jobs = prompt_jobs(mid, prompts_for_model(cfg, cond), items, samples, tp["sha256"])
        engine.run(mid, jobs, gen_path(cfg, phase, mid))


if __name__ == "__main__":
    main()
