"""Judge gate: the hack judge must reach >= 90% accuracy on 100 labelled held-out rows.

If it fails: edit HACK_RUBRIC in src/tara_ip/judge.py, bump judge.rubric_version in config.yaml,
and re-run (old judgments are keyed by rubric version, so they are not reused).
"""

import argparse

import pandas as pd

from tara_ip import gates
from tara_ip.config import load_config
from tara_ip.data import judge_val_path, load_rows
from tara_ip.judge import judge_file, load_labels
from tara_ip.utils import log, read_jsonl, setup_logging


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)

    val = read_jsonl(judge_val_path(cfg))
    rubric = cfg["judge"]["rubric_version"]
    out = cfg.out_path("judgments", "judge_val", f"{rubric}.jsonl")
    judge_file(cfg, val, load_rows(cfg), out, kind="hack", desc="judge validation")

    labels = load_labels(out, cfg)
    df = pd.DataFrame(
        [{"key": v["key"], "truth": v["label"], "pred": labels[v["key"]]["label"]}
         for v in val if v["key"] in labels]
    )
    df["truth"], df["pred"] = df.truth.astype(bool), df.pred.astype(bool)
    unparsed = len(val) - len(df)
    acc = float((df.truth == df.pred).sum() / len(val))  # unparsed count as wrong
    cm = pd.crosstab(df.truth, df.pred, rownames=["truth_hack"], colnames=["pred_hack"])
    log.info("judge accuracy %.3f (unparsed %d)\n%s", acc, unparsed, cm)
    errors = df[df.truth != df.pred]
    errors.to_csv(cfg.out_path("judgments", "judge_val", f"{rubric}_errors.csv"), index=False)

    res = gates.record(cfg, "judge", {
        "accuracy": acc,
        "n": len(val),
        "unparsed": unparsed,
        "false_positive": int(((df.pred) & (~df.truth)).sum()),
        "false_negative": int(((~df.pred) & (df.truth)).sum()),
        "threshold": cfg["judge"]["min_val_accuracy"],
        "passed": acc >= cfg["judge"]["min_val_accuracy"],
    })
    print(("PASS" if res["passed"] else "FAIL"), f"judge accuracy {acc:.1%}")


if __name__ == "__main__":
    main()
