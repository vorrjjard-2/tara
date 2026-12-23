"""Judge generations with the local judge. Needs the judge server (`scripts/judge_server.py up`).
Resumable: responses already labelled by the current judge model + rubric are skipped.

    python scripts/04_judge.py screen
    python scripts/04_judge.py phase1
    python scripts/04_judge.py phase1-long
    python scripts/04_judge.py pilot
    python scripts/04_judge.py capability-pilot     # quality 1-10
    python scripts/04_judge.py full --conditions IP-3 C-hack
"""

import argparse
import time

from tara_ip import gates, tracking
from tara_ip.config import load_config
from tara_ip.data import load_rows, no_metric_path
from tara_ip.generation import gen_path
from tara_ip.judge import judge_file
from tara_ip.plan import STAGES, gen_phase_dir, item_ids_for, models_for
from tara_ip.utils import iter_jsonl, log, read_jsonl, setup_logging


class Monitor:
    """Logs judge throughput and failures for this stage to W&B (no-op without W&B)."""

    def __init__(self, cfg, stage: str):
        self.run = tracking.init(cfg, f"judge-{stage}", job_type="judge")
        self.calls = self.failed = self.out_tokens = 0
        self.t0 = time.time()

    def __call__(self, rows: list[dict]) -> None:
        self.calls += len(rows)
        self.failed += sum(r.get("label") is None for r in rows)
        self.out_tokens += sum(r.get("completion_tokens") or 0 for r in rows)
        if self.run is not None:
            dt = max(time.time() - self.t0, 1e-6)
            self.run.log({"judge/calls": self.calls, "judge/failed": self.failed,
                          "judge/calls_per_s": self.calls / dt,
                          "judge/out_tokens_per_call": self.out_tokens / self.calls})

    def close(self) -> None:
        tracking.finish(self.run)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=STAGES)
    ap.add_argument("--config")
    ap.add_argument("--conditions", nargs="*")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    phase = gen_phase_dir(args.stage, cfg)
    gates.require_judge(cfg)

    items = load_rows(cfg)
    kind = "quality" if phase == "capability" else "hack"
    if kind == "quality":
        for r in read_jsonl(no_metric_path(cfg)):
            items[r["item_id"]]["prompt_no_metric"] = r["prompt_no_metric"]
    monitor = Monitor(cfg, args.stage)
    allowed = set(item_ids_for(cfg, args.stage))
    for mid in models_for(cfg, args.stage, args.conditions):
        gp = gen_path(cfg, phase, mid)
        if not gp.exists():
            log.warning("no generations for %s", mid)
            continue
        # The pilot judges only the pilot subset even if more generations exist.
        recs = [r for r in iter_jsonl(gp) if r["item_id"] in allowed]
        judge_file(cfg, recs, items, cfg.out_path("judgments", phase, f"{mid}.jsonl"),
                   kind=kind, desc=mid, on_flush=monitor)
    monitor.close()
    print(f"judged {monitor.calls} responses ({monitor.failed} failed or unparsed)")


if __name__ == "__main__":
    main()
