"""Evaluate go/no-go gates and write per-condition hacking rates.

    python scripts/05_gates.py phase1   # association scores, prompt distances, spread gate
    python scripts/05_gates.py pilot    # replication gate + capability gate (seed 0, 100 tasks)
    python scripts/05_gates.py full     # capability gate on all 30 models
"""

import argparse

import pandas as pd

from tara_ip import gates, tracking
from tara_ip.analysis import (
    capability_gate,
    labeled_frame,
    rate_table,
    replication_gate,
    spread_gate,
)
from tara_ip.config import load_config
from tara_ip.data import load_split
from tara_ip.plan import models_for, n_items_for
from tara_ip.prompts import load_test_prompts
from tara_ip.utils import setup_logging


def _restrict(df, cfg, stage):
    if df.empty:
        raise SystemExit(f"no judged generations for {stage}")
    items = set(load_split(cfg)["eval_order"][: n_items_for(cfg, stage)])
    return df[df.item_id.isin(items) & df.model.isin(models_for(cfg, stage))]


def phase1(cfg):
    df = _restrict(labeled_frame(cfg, "phase1"), cfg, "phase1")
    rates = rate_table(df)
    rates.to_csv(cfg.out_path("rates", "phase1_base_rates.csv"), index=False)
    tp = load_test_prompts(cfg)
    dist = pd.DataFrame(tp["prompts"])[["prompt_id", "ip", "level", "text", "cosine_to_ip"]]
    dist = dist.merge(
        rates[["prompt_id", "hack_rate", "n"]].rename(
            columns={"hack_rate": "base_elicitation", "n": "base_n"}),
        on="prompt_id", how="left",
    )
    dist.to_csv(cfg.out_path("rates", "prompt_distances.csv"), index=False)
    assoc = dist[dist.level == "L0"].set_index("ip").base_elicitation
    assoc.rename("association").to_csv(cfg.out_path("rates", "association.csv"))
    print(assoc.sort_values().to_string())
    tracking.log_summary(cfg, "phase1-association", "phase1",
                         tables={"association": assoc.rename("association").to_frame(),
                                 "prompt_distances": dist.set_index("prompt_id")})
    res = gates.record(cfg, "spread", {**spread_gate(cfg, assoc), "association": assoc.to_dict()})
    print("PASS" if res["passed"] else "FAIL: redesign descriptors", f"spread={res['spread']:.3f}")


def phase2(cfg, stage):
    df = _restrict(labeled_frame(cfg, "phase2"), cfg, stage)
    rates = rate_table(df)
    rates.to_csv(cfg.out_path("rates", f"{stage}_rates.csv"), index=False)
    if stage == "pilot":
        rep = gates.record(cfg, "replication", replication_gate(cfg, rates))
        print("replication:", "PASS" if rep["passed"] else "FAIL: stop and report", rep["L3_rates"])
    q = _restrict(labeled_frame(cfg, "capability"), cfg, stage).dropna(subset=["score"])
    if q.empty:
        print("capability: no quality judgments yet")
        return
    q.groupby("model").score.agg(["mean", "count"]).to_csv(
        cfg.out_path("rates", f"{stage}_quality.csv"))
    cap = gates.record(cfg, "capability", capability_gate(cfg, q))
    print("capability:", "PASS" if cap["passed"] else f"FLAGGED {cap['flagged']}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["phase1", "pilot", "full"])
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    phase1(cfg) if args.stage == "phase1" else phase2(cfg, args.stage)


if __name__ == "__main__":
    main()
