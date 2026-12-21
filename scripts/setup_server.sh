#!/usr/bin/env bash
# One-time setup of the GPU machine (Linux + NVIDIA driver). Safe to re-run.
#
#   git clone git@github.com:vorrjjard-2/tara.git && cd tara
#   scripts/setup_server.sh
#
# Installs uv, creates .venv with the GPU extra (vLLM), runs the tests, and downloads the three
# models (subject, judge, embedding) so the first real step doesn't wait on ~85 GB of downloads.
set -euo pipefail
cd "$(dirname "$0")/.."

echo "== GPU"
nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv

echo "== disk (need ~150 GB: models ~85 GB, outputs ~40 GB)"
df -h . | tail -1

if ! command -v uv >/dev/null; then
  echo "== installing uv"
  curl -LsSf https://astral.sh/uv/install.sh | sh
  export PATH="$HOME/.local/bin:$PATH"
fi

echo "== python environment (with vLLM)"
uv sync --extra gpu
# shellcheck disable=SC1091
source .venv/bin/activate

[[ -f .env ]] || { cp .env.example .env; echo "created .env (optional: HF_TOKEN, WANDB_API_KEY)"; }

echo "== tests"
python -m pytest -q

echo "== downloading models"
python - <<'EOF'
from dotenv import load_dotenv
from huggingface_hub import snapshot_download

from tara_ip.config import ROOT, load_config

# Explicit path: find_dotenv() asserts when the script comes from stdin (this heredoc).
load_dotenv(ROOT / ".env")
cfg = load_config()
m = cfg["models"]
for repo in (cfg.base_model, m["judge"], m["embedding"]):
    print("->", repo, flush=True)
    # gpt-oss ships extra copies of its weights (original/, metal/) that vLLM doesn't use.
    snapshot_download(repo, ignore_patterns=["original/*", "metal/*"])
EOF

python -c "import torch, vllm; print('torch', torch.__version__, '| vllm', vllm.__version__, \
'| cuda', torch.cuda.is_available(), torch.cuda.get_device_name(0))"
echo
echo "Setup done. Next: tmux new -s tara, then scripts/run_all.sh"
