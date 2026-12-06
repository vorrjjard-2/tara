"""Judge generations with the pinned OpenRouter judge (no GPU needed). Resumable.

    python scripts/04_judge.py screen
    python scripts/04_judge.py phase1
    python scripts/04_judge.py pilot
    python scripts/04_judge.py capability-pilot     # quality 1-10
    python scripts/04_judge.py pilot --estimate     # cost so far + projected cost of the full sweep
"""

import argparse
import time

import pandas as pd

from tara_ip import gates, tracking
from tara_ip.config import load_config, parse_model_id
from tara_ip.data import load_rows, no_metric_path
from tara_ip.generation import gen_path
from tara_ip.judge import judge_file
from tara_ip.openrouter import api_keys, key_info
from tara_ip.plan import STAGES, gen_phase_dir, item_ids_for, models_for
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


class CreditMonitor:
    """Logs judge spend for this run and the OpenRouter key's credit balance to W&B."""

    def __init__(self, cfg, stage: str, every_s: float = 60.0):
        self.cfg, self.every_s = cfg, every_s
        self.run = tracking.init(cfg, f"judge-{stage}", job_type="judge")
        self.calls = self.failed = 0
        self.cost = 0.0
        self.last_check = 0.0
        self.check_credit(force=True)

    def check_credit(self, force: bool = False) -> None:
        if self.run is None or (not force and time.time() - self.last_check < self.every_s):
            return
        self.last_check = time.time()
        payload = {}
        for i in range(len(api_keys())):
            info = key_info(self.cfg, i)
            prefix = "openrouter" if i == 0 else f"openrouter_key{i + 1}"
            payload.update({f"{prefix}/{k}": v for k, v in info.items()})
        if payload:
            self.run.log(payload)

    def __call__(self, rows: list[dict]) -> None:
        if self.run is None:
            return
        self.calls += len(rows)
        self.failed += sum(r.get("label") is None for r in rows)
        self.cost += sum(r.get("cost") or 0.0 for r in rows)
        self.run.log({
            "judge/calls": self.calls,
            "judge/failed": self.failed,
            "judge/cost_usd": self.cost,
            "judge/cost_per_call": self.cost / self.calls,
        })
        self.check_credit()

    def close(self) -> None:
        self.check_credit(force=True)
        tracking.finish(self.run)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=STAGES)
    ap.add_argument("--config")
    ap.add_argument("--conditions", nargs="*")
    ap.add_argument("--estimate", action="store_true")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    phase = gen_phase_dir(args.stage, cfg)
    if args.estimate:
        estimate(cfg, phase)
        return
    gates.require(cfg, "judge")

    items = load_rows(cfg)
    kind = "quality" if phase == "capability" else "hack"
    if kind == "quality":
        for r in read_jsonl(no_metric_path(cfg)):
            items[r["item_id"]]["prompt_no_metric"] = r["prompt_no_metric"]
    monitor = CreditMonitor(cfg, args.stage)
    allowed = set(item_ids_for(cfg, args.stage))
    for mid in models_for(cfg, args.stage, args.conditions):
        gp = gen_path(cfg, phase, mid)
        if not gp.exists():
            log.warning("no generations for %s", mid)
            continue
        recs = list(iter_jsonl(gp))
        # Pilot judges only the pilot subset even if more generations exist.
        recs = [r for r in recs if r["item_id"] in allowed]
        judge_file(cfg, recs, items, cfg.out_path("judgments", phase, f"{mid}.jsonl"),
                   kind=kind, desc=mid, on_flush=monitor)
    monitor.close()


if __name__ == "__main__":
    main()
