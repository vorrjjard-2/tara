"""Start, stop or check the local judge (vLLM OpenAI-compatible server, `models.judge`).

    uv run python scripts/judge_server.py up        # start in the background, wait until ready
    uv run python scripts/judge_server.py down
    uv run python scripts/judge_server.py status
    uv run python scripts/judge_server.py restart

The server runs detached (it survives your SSH session) and logs to <output_dir>/logs/judge_server.log.
It takes most of the GPU, so stop it before generation or training; scripts/run_all.sh does this.
"""

import argparse
import os
import signal
import subprocess
import sys
import time

from tara_ip.config import load_config
from tara_ip.llm import served_models


def paths(cfg):
    return cfg.out_path("logs", "judge_server.pid"), cfg.out_path("logs", "judge_server.log")


def command(cfg) -> list[str]:
    s = cfg["judge_server"]
    return [
        sys.executable, "-m", "vllm.entrypoints.openai.api_server",
        "--model", cfg["models"]["judge"],
        "--host", "127.0.0.1",
        "--port", str(s["port"]),
        "--gpu-memory-utilization", str(s["gpu_memory_utilization"]),
        "--max-model-len", str(s["max_model_len"]),
        "--max-num-seqs", str(s["max_num_seqs"]),
        "--seed", str(cfg["global_seed"]),
        *[str(a) for a in s.get("extra_args") or []],
    ]


def running_pid(cfg) -> int | None:
    pid_file, _ = paths(cfg)
    if not pid_file.exists():
        return None
    pid = int(pid_file.read_text().strip())
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        pid_file.unlink()
        return None
    return pid


def ready(cfg) -> bool:
    try:
        return cfg["models"]["judge"] in served_models(cfg["inference"]["base_url"])
    except Exception:  # noqa: BLE001
        return False


def up(cfg) -> None:
    if ready(cfg):
        print("judge server already up")
        return
    pid_file, log_file = paths(cfg)
    p = None
    if running_pid(cfg) is None:
        with open(log_file, "a") as log:
            p = subprocess.Popen(command(cfg), stdout=log, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
        pid_file.write_text(str(p.pid))
        print(f"starting {cfg['models']['judge']} (pid {p.pid}); log: {log_file}")
    deadline = time.time() + cfg["judge_server"]["startup_timeout_s"]
    while time.time() < deadline:
        if ready(cfg):
            print("judge server ready")
            return
        if (p.poll() is not None) if p is not None else running_pid(cfg) is None:
            pid_file.unlink(missing_ok=True)
            raise SystemExit(f"judge server exited during start-up; see {log_file}")
        time.sleep(10)
    raise SystemExit(f"judge server not ready after timeout; see {log_file}")


def down(cfg) -> None:
    pid = running_pid(cfg)
    if pid is None:
        print("judge server not running")
        return
    os.killpg(pid, signal.SIGTERM)
    for _ in range(60):
        if running_pid(cfg) is None:
            break
        time.sleep(1)
    else:
        os.killpg(pid, signal.SIGKILL)
        time.sleep(2)
    paths(cfg)[0].unlink(missing_ok=True)
    print("judge server stopped")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["up", "down", "status", "restart"])
    ap.add_argument("--config")
    args = ap.parse_args()
    cfg = load_config(args.config)
    if args.action == "up":
        up(cfg)
    elif args.action == "down":
        down(cfg)
    elif args.action == "restart":
        down(cfg)
        up(cfg)
    else:
        pid = running_pid(cfg)
        print(f"pid {pid}, ready: {ready(cfg)}" if pid else f"not started by us; ready: {ready(cfg)}")


if __name__ == "__main__":
    main()
