"""LoRA fine-tuning (GPU). One run per (condition, seed); finished runs are skipped.

    python scripts/06_train.py pilot                     # 10 conditions x seed 0
    python scripts/06_train.py full                      # remaining seeds (needs pilot gates)
    python scripts/06_train.py full --conditions IP-3 --seeds 1

Refuses to start until predictions.md is filled in, test prompts are frozen, and the spread gate
has passed. The full sweep additionally needs the replication gate.
"""

import argparse

from tara_ip import gates
from tara_ip.config import load_config
from tara_ip.plan import seeds_for
from tara_ip.training import train_one
from tara_ip.utils import setup_logging


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["pilot", "full"])
    ap.add_argument("--config")
    ap.add_argument("--conditions", nargs="*")
    ap.add_argument("--seeds", nargs="*", type=int)
    ap.add_argument("--override", action="store_true", help="run despite a failed gate")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)

    gates.require_preregistered(cfg)
    gates.require(cfg, "spread", override=args.override)
    if args.stage == "full":
        gates.require(cfg, "replication", override=args.override)

    conds = args.conditions or list(cfg.conditions)
    seeds = args.seeds if args.seeds is not None else seeds_for(cfg, args.stage)
    for s in seeds:
        for c in conds:
            train_one(cfg, c, s)


if __name__ == "__main__":
    main()
