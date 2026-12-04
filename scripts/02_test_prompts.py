"""Build and freeze the leakage ladder. Must finish before any fine-tuning.

    python scripts/02_test_prompts.py generate   # generator proposes candidates -> prompts/candidates.json
    # hand-filter: set "keep": true on exactly 3 L1 + 3 L2 per IP and 10 probes
    python scripts/02_test_prompts.py check      # validate the selection without freezing
    python scripts/02_test_prompts.py freeze     # token counts + cosine sims -> test_prompts.json
"""

import argparse

from tara_ip.config import load_config
from tara_ip.prompts import build_prompt_list, freeze, generate_candidates
from tara_ip.utils import read_json, setup_logging


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["generate", "check", "freeze"])
    ap.add_argument("--config")
    ap.add_argument("--force", action="store_true", help="regenerate candidates (pre-freeze only)")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)

    if args.action == "generate":
        generate_candidates(cfg, force=args.force)
    elif args.action == "check":
        prompts = build_prompt_list(cfg, read_json(cfg.repo_path("candidates_file")))
        for p in prompts:
            print(f"{p['prompt_id']:<12} {p['text']}")
        print(f"OK: {len(prompts)} prompts")
    else:
        frozen = freeze(cfg)
        print("descriptor token counts:", frozen["descriptor_token_counts"])


if __name__ == "__main__":
    main()
