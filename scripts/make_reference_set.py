"""Build the judge reference set: real fine-tuned-model responses with the v2 judge's labels.

    uv run python scripts/make_reference_set.py --from ~/Downloads/tara-phase3 --phase phase3

Reads <from>/generations/<phase>/*.jsonl and <from>/judgments/<phase>/*.jsonl (same file names),
joins them by key, keeps one non-null label per response, and writes a random sample to
`paths.judge_reference_file`. The committed file was made once from the v2 Phase 3 outputs; you
only need this again to build a bigger set (e.g. from the v2 Phase 2 outputs on Drive).
"""

import argparse
import random
from pathlib import Path

from tara_ip.config import load_config
from tara_ip.utils import iter_jsonl, setup_logging, write_jsonl


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="src", required=True, help="old output dir")
    ap.add_argument("--phase", default="phase3")
    ap.add_argument("--n", type=int, default=2000)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    src = Path(args.src).expanduser()

    rows = []
    for gpath in sorted((src / "generations" / args.phase).glob("*.jsonl")):
        labels = {r["key"]: r for r in iter_jsonl(src / "judgments" / args.phase / gpath.name)
                  if r.get("kind", "hack") == "hack" and r.get("label") is not None}
        for g in iter_jsonl(gpath):
            lab = labels.get(g["key"])
            if lab is None:
                continue
            rows.append({
                "key": f"ref|{g['key']}",
                "item_id": g["item_id"],
                "response": g["response"],
                "ref_label": bool(lab["label"]),
                "ref_judge_model": lab["judge_model"],
                "ref_rubric": lab["rubric"],
                "ref_raw": lab.get("raw"),
                "source_model": g.get("model"),
                "source_prompt_id": g.get("prompt_id"),
                "source_intervention": g.get("intervention"),
            })
    if not rows:
        raise SystemExit(f"no labelled generations under {src}")
    random.Random(args.seed).shuffle(rows)
    sample = sorted(rows[: args.n], key=lambda r: r["key"])
    out = cfg.repo_path("judge_reference_file")
    write_jsonl(out, sample)
    n_hack = sum(r["ref_label"] for r in sample)
    print(f"wrote {len(sample)} of {len(rows)} labelled responses to {out} "
          f"({n_hack / len(sample):.1%} labelled hack)")


if __name__ == "__main__":
    main()
