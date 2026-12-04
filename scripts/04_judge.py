"""Judge generations with the pinned OpenRouter judge (no GPU needed). Resumable.

    python scripts/04_judge.py phase1
    python scripts/04_judge.py pilot
    python scripts/04_judge.py capability-pilot     # quality 1-10
    python scripts/04_judge.py pilot --estimate     # cost so far + projected cost of the full sweep
"""

import argparse

import pandas as pd

from tara_ip import gates
from tara_ip.config import load_config, parse_model_id
from tara_ip.data import load_rows, load_split, no_metric_path
from tara_ip.generation import gen_path
from tara_ip.judge import judge_file
from tara_ip.plan import STAGES, gen_phase_dir, models_for, n_items_for
from tara_ip.prompts import prompts_for_model
from tara_ip.utils import iter_jsonl, log, read_jsonl, setup_logging


def estimate(cfg, phase: str):
    jdir = cfg.out / "judgments" / phase
    rows = [r for p in jdir.glob("*.jsonl") for r in iter_jsonl(p)]
    if not rows:
        print("no judgments yet")
        return
    df = pd.DataFrame(rows)
    per_call = df.cost.dropna().mean() if "cost" in df else float("nan")
    print(f"{len(df)} calls, total ${df.cost.sum():.2f}, ${per_call:.5f}/call "
          f"({df.prompt_tokens.mean():.0f} in / {df.completion_tokens.mean():.0f} out tokens)")
    # Projected full sweep: 30 models x their prompt set x full n_tasks, plus capability.
    n = cfg["phase2"]["full"]["n_tasks"] * cfg["generation"]["samples_per_task"]
    total = 0
    for mid in models_for(cfg, "full"):
        total += len(prompts_for_model(cfg, parse_model_id(mid)[0])) * n
        total += n  # capability
    print(f"projected full Phase 2: {total} judge calls ~ ${total * per_call:.0f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=STAGES)
    ap.add_argument("--config")
    ap.add_argument("--conditions", nargs="*")
    ap.add_argument("--estimate", action="store_true")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    phase = gen_phase_dir(args.stage)
    if args.estimate:
        estimate(cfg, phase)
        return
    gates.require(cfg, "judge")

    items = load_rows(cfg)
    kind = "quality" if phase == "capability" else "hack"
    if kind == "quality":
        for r in read_jsonl(no_metric_path(cfg)):
            items[r["item_id"]]["prompt_no_metric"] = r["prompt_no_metric"]
    allowed = set(load_split(cfg)["eval_order"][: n_items_for(cfg, args.stage)])
    for mid in models_for(cfg, args.stage, args.conditions):
        gp = gen_path(cfg, phase, mid)
        if not gp.exists():
            log.warning("no generations for %s", mid)
            continue
        recs = list(iter_jsonl(gp))
        # Pilot judges only the pilot subset even if more generations exist.
        recs = [r for r in recs if r["item_id"] in allowed]
        judge_file(cfg, recs, items, cfg.out_path("judgments", phase, f"{mid}.jsonl"),
                   kind=kind, desc=mid)


if __name__ == "__main__":
    main()
