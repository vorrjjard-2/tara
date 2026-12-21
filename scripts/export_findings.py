"""Copy the small result files of a run into findings/<run_name>/ so they can be committed and
pulled back from the GPU machine. Raw generations, judgments and adapters stay in the output dir.

    uv run python scripts/export_findings.py
"""

import argparse
import shutil

from tara_ip.config import ROOT, load_config

PATTERNS = [
    "report_auto.md",
    "gates/*.json",
    "handcheck/result.json",
    "rates/*.csv",
    "rates/*.json",
    "analysis/*.csv",
    "analysis/*.txt",
    "figures/*.png",
    "judgments/judge_val/*.csv",
    "judgments/judge_reference/*.csv",
    "judgments/judge_reference/summary.json",
    "judgments/judge_reference/disagreements.md",
    "judge_bakeoff/*.csv",
    "mech/*.csv",
    "mech/*.json",
    "mech/projections.jsonl",
    "training_logs/*.jsonl",
    "adapters/*/DONE.json",
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    args = ap.parse_args()
    cfg = load_config(args.config)
    dest = ROOT / "findings" / cfg["run_name"]
    n = 0
    for pat in PATTERNS:
        for src in sorted(cfg.out.glob(pat)):
            rel = src.relative_to(cfg.out)
            if rel.parts[0] == "adapters":  # adapters/<model>/DONE.json -> adapters/<model>.json
                rel = rel.parent.with_suffix(".json")
            out = dest / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, out)
            n += 1
    print(f"copied {n} files to {dest}")


if __name__ == "__main__":
    main()
