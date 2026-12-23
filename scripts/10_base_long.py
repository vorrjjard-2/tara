"""Rerun the H1/H2 analysis with the untruncated base-model answers (E13; not pre-registered).

    python scripts/10_base_long.py

Phase 1 capped answers at 1,024 tokens, which cut off ~29% of the base model's answers but almost
none of the fine-tuned models'. `phase1-long` repeats Phase 1 with a higher limit. This script swaps
it in and leaves everything else (labels, bootstrap, decision rule) as in 07_analyze.py. The
original outputs are not touched; results go to analysis/base_long_*.
"""

import argparse

import pandas as pd

from tara_ip.analysis import Cube, bootstrap, labeled_frame, leave_one_out, rate_table
from tara_ip.config import load_config
from tara_ip.plan import gen_phase_dir, item_ids_for, models_for
from tara_ip.prompts import load_test_prompts
from tara_ip.utils import iter_jsonl, setup_logging


def cut_off(cfg, phase: str) -> float:
    r = [g["finish_reason"] == "length"
         for g in iter_jsonl(cfg.out / "generations" / phase / "base.jsonl")]
    return sum(r) / len(r)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    items = set(item_ids_for(cfg, "full"))
    old, new = gen_phase_dir("phase1", cfg), gen_phase_dir("phase1-long", cfg)
    tp = load_test_prompts(cfg)

    p1 = labeled_frame(cfg, new)
    expected = len(tp["prompts"]) * len(items)
    if len(p1) != expected:
        raise SystemExit(f"{len(p1)} of {expected} answers judged: rerun "
                         "scripts/run_all.sh --only base-long")
    p2 = labeled_frame(cfg, "phase2")
    p2 = p2[p2.item_id.isin(items) & p2.model.isin(models_for(cfg, "full"))]
    prompts = pd.DataFrame(tp["prompts"])
    cosine = prompts[prompts.level.isin(["L1", "L2"])].groupby("ip").cosine_to_ip.mean().to_dict()

    slopes, per_ip = bootstrap(cfg, Cube.build([p1, p2]), cosine)
    rates = rate_table(p1)
    rates.to_csv(cfg.out_path("rates", "phase1_long_base_rates.csv"), index=False)
    slopes.to_csv(cfg.out_path("analysis", "base_long_slopes.csv"))
    per_ip.to_csv(cfg.out_path("analysis", "base_long_per_ip.csv"), index=False)
    loo = leave_one_out(per_ip)
    loo.to_csv(cfg.out_path("analysis", "base_long_leave_one_out.csv"), index=False)

    before = pd.read_csv(cfg.out_path("analysis", "full_slopes.csv"), index_col=0)
    old_rates = pd.read_csv(cfg.out_path("rates", "phase1_base_rates.csv"))
    by_level = pd.DataFrame({"original": old_rates.groupby("level").hack_rate.mean(),
                             "long": rates.groupby("level").hack_rate.mean()})
    table = pd.DataFrame({
        "original": before.estimate, "original_verdict": before.verdict, "long": slopes.estimate,
        "ci_low": slopes.ci_low, "ci_high": slopes.ci_high, "verdict": slopes.verdict})
    adj = loo.H2_leakage_base_adj
    text = "\n".join([
        "Base model with a higher token limit (correction, not pre-registered)", "",
        f"answers cut off: original {cut_off(cfg, old):.1%}, long {cut_off(cfg, new):.1%}", "",
        "base-model hack rate by level:", by_level.round(3).to_string(), "",
        "slopes:", table.round(3).to_string(), "",
        f"base-adjusted slope, leave one IP out: {adj.min():+.3f} to {adj.max():+.3f}"])
    print(text)
    cfg.out_path("analysis", "base_long.txt").write_text(text + "\n")


if __name__ == "__main__":
    main()
