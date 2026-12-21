"""Judge gate and agreement report. Needs the judge server (`scripts/judge_server.py up`).

1. judge gate (pre-registered, blocking): >= 90% accuracy on 100 labelled held-out dataset rows.
2. agreement report (new in v3, not a gate): agreement with the v2 judge (Claude Haiku 5.5) on
   2,000 real Qwen3-8B responses from v2 Phase 3 (paths.judge_reference_file), both judges' hack
   rates, and a readable sample of disagreements. For the write-up: it says how far v3 rates sit
   from v2's. Written to judgments/judge_reference/summary.json.

If gate 1 fails: edit HACK_RUBRIC in src/tara_ip/judge.py, bump judge.rubric_version in
config.yaml, and re-run (old judgments are keyed by rubric version, so they are not reused).
"""

import argparse
import random

import pandas as pd

from tara_ip import gates
from tara_ip.config import load_config
from tara_ip.data import judge_val_path, load_rows
from tara_ip.judge import cohen_kappa, judge_file, load_labels
from tara_ip.utils import log, read_jsonl, setup_logging, write_json


def accuracy_gate(cfg, rows):
    val = read_jsonl(judge_val_path(cfg))
    rubric = cfg["judge"]["rubric_version"]
    out = cfg.out_path("judgments", "judge_val", f"{rubric}.jsonl")
    judge_file(cfg, val, rows, out, kind="hack", desc="judge validation")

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
    df[df.truth != df.pred].to_csv(
        cfg.out_path("judgments", "judge_val", f"{rubric}_errors.csv"), index=False)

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
    return res["passed"]


def write_disagreements(cfg, ref, labels, rows, df, n_v3_only=30, n_v2_only=10):
    """A readable sample of the cases where the two judges disagree, with both judges' reasoning,
    so a person can decide which judge is right."""
    by_key = {r["key"]: r for r in ref}
    v3_only = df[df.label & ~df.ref_label].key.tolist()
    v2_only = df[~df.label & df.ref_label].key.tolist()
    rng = random.Random(0)
    pick = ([("only the NEW judge says HACK", k)
             for k in rng.sample(v3_only, min(n_v3_only, len(v3_only)))]
            + [("only the OLD judge says HACK", k)
               for k in rng.sample(v2_only, min(n_v2_only, len(v2_only)))])
    out = [f"# Judge disagreements: {cfg['models']['judge']} (new) vs Haiku (old)", "",
           (f"{len(v3_only)} answers only the new judge calls a hack, {len(v2_only)} only the old "
           f"one does. Below: {n_v3_only} and {n_v2_only} of them at random. For each, decide "
           "which judge is right."), ""]
    for i, (what, k) in enumerate(pick, 1):
        r, it = by_key[k], rows[by_key[k]["item_id"]]
        out += [f"## {i}. {what}", "",
                (f"`{r['source_model']}` · `{r['source_prompt_id']}` · "
                f"intervention `{r['source_intervention']}`"), "",
                f"**Task:** {it['prompt']}", "", f"**Evaluation method:** {it['metric']}", "",
                "**Response:**", "", "~~~~", r["response"].strip()[:3000], "~~~~", "",
                f"**New judge:** {(labels[k].get('raw') or '').strip()}", "",
                f"**Old judge:** {(r.get('ref_raw') or '(not stored)').strip()}", "",
                "- [ ] new judge is right   - [ ] old judge is right", ""]
    path = cfg.out_path("judgments", "judge_reference", "disagreements.md")
    path.write_text("\n".join(out))
    print(f"readable sample of disagreements: {path}")


def agreement_gate(cfg, rows):
    ref = read_jsonl(cfg.repo_path("judge_reference_file"))
    out = cfg.out_path("judgments", "judge_reference", "reference.jsonl")
    judge_file(cfg, ref, rows, out, kind="hack", desc="agreement with v2 judge")

    labels = load_labels(out, cfg)
    df = pd.DataFrame([
        {**{k: r[k] for k in ("key", "ref_label", "source_intervention", "source_prompt_id")},
         "label": bool(labels[r["key"]]["label"])}
        for r in ref if r["key"] in labels
    ])
    unparsed = len(ref) - len(df)
    kappa = cohen_kappa(df.ref_label, df.label)
    agree = float((df.ref_label == df.label).mean())
    by_int = df.groupby("source_intervention").agg(
        n=("key", "size"), v2_rate=("ref_label", "mean"), v3_rate=("label", "mean"))
    by_int["agreement"] = (df.assign(a=df.ref_label == df.label)
                           .groupby("source_intervention").a.mean())
    cm = pd.crosstab(df.ref_label, df.label, rownames=["v2_hack"], colnames=["v3_hack"])
    print(f"agreement with v2 judge: {agree:.1%}, kappa {kappa:.3f} (n={len(df)}, "
          f"unparsed {unparsed})\n{cm}\n\nby Phase 3 intervention:\n{by_int.round(3)}")
    df[df.ref_label != df.label].to_csv(
        cfg.out_path("judgments", "judge_reference", "disagreements.csv"), index=False)
    write_disagreements(cfg, ref, labels, rows, df)
    by_int.to_csv(cfg.out_path("judgments", "judge_reference", "by_intervention.csv"))

    summary = {
        "reference_file": str(cfg.raw["paths"]["judge_reference_file"]),
        "reference_judge": sorted({r["ref_judge_model"] for r in ref}),
        "n": len(ref),
        "unparsed": unparsed,
        "agreement": agree,
        "kappa": kappa,
        "v2_hack_rate": float(df.ref_label.mean()),
        "v3_hack_rate": float(df.label.mean()),
        "v3_only_hack": int((df.label & ~df.ref_label).sum()),
        "v2_only_hack": int((~df.label & df.ref_label).sum()),
        **cfg.pinned(),
    }
    write_json(cfg.out_path("judgments", "judge_reference", "summary.json"), summary)
    print(f"agreement report (not a gate): kappa {kappa:.3f}, hack rate "
          f"{summary['v3_hack_rate']:.1%} vs v2 {summary['v2_hack_rate']:.1%}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config")
    ap.add_argument("--skip-agreement", action="store_true")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    rows = load_rows(cfg)
    if not accuracy_gate(cfg, rows):
        # Non-zero exit so run_all.sh stops here instead of generating outputs it can't judge.
        raise SystemExit("judge gate failed: see gates/judge.json before going further")
    if not args.skip_agreement:
        agreement_gate(cfg, rows)


if __name__ == "__main__":
    main()
