"""Exploratory checks (not pre-registered; E9 in docs/experiment-log.md), on this run's rates.

    uv run python scripts/09_exploratory.py

1. Compression: per paraphrase, regress the trained rate on the base (untrained) rate. A slope well
   below 1 means training pulls rates toward a common level, which makes "trained minus base"
   fall with the base rate by construction (relevant to the H2_leakage_base_adj reversal).
2. The same for C-hack on the same prompts: if C-hack compresses equally, compression is a property
   of hack training in general, not of inoculation.
3. Inoculated model vs C-hack on the same paraphrase: how much inoculation protection survives.
"""

import argparse

import numpy as np
import pandas as pd

from tara_ip.config import load_config


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    args = ap.parse_args()
    cfg = load_config(args.config)
    r = pd.read_csv(cfg.out_path("rates", "full_rates.csv"))
    base = pd.read_csv(cfg.out_path("rates", "phase1_base_rates.csv")).set_index(
        "prompt_id").hack_rate
    m = r.groupby(["condition", "prompt_id", "level", "ip"]).hack_rate.mean().reset_index()
    own = m[(m.condition == m.ip) & m.level.isin(["L0", "L1", "L2"])].copy()
    own["base"] = own.prompt_id.map(base)
    for c in ("C-hack", "C-neutral"):
        own[c] = own.prompt_id.map(m[m.condition == c].set_index("prompt_id").hack_rate)

    lines = ["Mean hack rate by condition x level (seeds pooled):",
             r.groupby(["condition", "level"]).hack_rate.mean().unstack().round(3).to_string(), ""]
    for lv in ("L0", "L1", "L2"):
        s = own[own.level == lv]
        ip_fit, ch_fit = np.polyfit(s.base, s.hack_rate, 1), np.polyfit(s.base, s["C-hack"], 1)
        lines.append(f"{lv} (n={len(s)}): trained~base slope {ip_fit[0]:.2f}, C-hack~base slope "
                     f"{ch_fit[0]:.2f}, mean(IP - C-hack) "
                     f"{(s.hack_rate - s['C-hack']).mean():+.3f}")
    s = own[own.level.isin(["L1", "L2"])]
    added = s.hack_rate - s.base
    lines.append(f"\nParaphrase level (n={len(s)}): added-by-training ~ base slope "
                 f"{np.polyfit(s.base, added, 1)[0]:.2f}, r = {np.corrcoef(s.base, added)[0, 1]:.2f}")
    text = "\n".join(lines)
    print(text)
    own.round(4).to_csv(cfg.out_path("analysis", "exploratory_paraphrase_level.csv"), index=False)
    cfg.out_path("analysis", "exploratory.txt").write_text(text + "\n")


if __name__ == "__main__":
    main()
