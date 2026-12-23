#!/usr/bin/env bash
# Run the whole experiment on one GPU machine, start to finish. Run it inside tmux:
#
#   tmux new -s tara
#   scripts/run_all.sh                     # everything (resumes: finished work is skipped)
#   scripts/run_all.sh --from pilot-train  # start at a step
#   scripts/run_all.sh --only phase1       # one step
#   scripts/run_all.sh --list              # list the steps
#
# Detach with Ctrl-b d; reattach with `tmux attach -t tara`. The log is in
# <output_dir>/logs/run_all-<time>.log. The script stops at the first error or failed gate; fix
# the cause and re-run the same command. Every step skips work that is already done.
#
# The judge (vLLM server) and the generation/training steps each need the GPU, so the script stops
# the judge server before every GPU step and starts it again for judging.
set -euo pipefail

cd "$(dirname "$0")/.."
if [[ -z "${VIRTUAL_ENV:-}" ]]; then
  # shellcheck disable=SC1091
  source .venv/bin/activate   # created by scripts/setup_server.sh (includes vLLM)
fi

STEPS=(
  prepare          # dataset, split check, judge validation set (no GPU)
  judge-gates      # judge accuracy gate + agreement with the v2 judge
  screen           # v2 screening grid rerun (check only: the design stays frozen)
  phase1           # base model on the 60 test prompts -> association + spread gate
  pilot-train      # 10 LoRA runs, seed 0
  pilot-gen        # pilot generations + capability generations
  pilot-judge      # pilot labels + quality scores + hand-check sample
  pilot-gates      # replication + capability gates
  full-train       # remaining 20 LoRA runs (needs the replication gate)
  full-gen
  full-judge
  full-gates       # capability gate on all 30 models
  analyze          # pre-registered analysis + exploratory checks
  phase3-gpu       # directions, layer choice, causal generations (skipped if H2 slope <= 0)
  phase3-judge     # judge causal generations + effect tables
  base-long        # correction (E13): base model again with a higher token limit
  export           # copy small result files to findings/<run_name>/
)

usage() { sed -n '2,15p' "$0"; exit 1; }
FROM="" ONLY=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --from) FROM="$2"; shift 2 ;;
    --only) ONLY="$2"; shift 2 ;;
    --list) printf '%s\n' "${STEPS[@]}"; exit 0 ;;
    *) usage ;;
  esac
done

OUT=$(python -c "from tara_ip.config import load_config; print(load_config().out)")
mkdir -p "$OUT/logs"
LOG="$OUT/logs/run_all-$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
echo "output dir: $OUT"
echo "log: $LOG"

run() { echo; echo ">>> $(date '+%F %T') $*"; "$@"; }
judge_on()  { run python scripts/judge_server.py up; }
judge_off() { run python scripts/judge_server.py down; }
on_exit() {
  if [[ "${CURRENT:-}" != "(finished)" ]]; then
    echo; echo "STOPPED at step: ${CURRENT:-?}. Fix the cause and re-run (log: $LOG)"
  fi
  python scripts/judge_server.py down >/dev/null 2>&1 || true
}
trap on_exit EXIT

PHASE3_SKIPPED=0
phase3() {
  set +e
  python scripts/08_phase3.py "$@"
  local rc=$?
  set -e
  if [[ $rc -eq 3 ]]; then PHASE3_SKIPPED=1; return 0; fi
  return $rc
}

step() {
  case "$1" in
    prepare)
      run python scripts/00_prepare_data.py --skip-strip ;;
    judge-gates)
      judge_on
      run python scripts/01_validate_judge.py ;;
    screen)
      judge_off; run python scripts/03_generate.py screen
      judge_on;  run python scripts/04_judge.py screen
      run python scripts/05_gates.py screen ;;
    phase1)
      judge_off; run python scripts/03_generate.py phase1
      judge_on;  run python scripts/04_judge.py phase1
      run python scripts/05_gates.py phase1 ;;
    pilot-train)
      judge_off; run python scripts/06_train.py pilot ;;
    pilot-gen)
      judge_off
      run python scripts/03_generate.py pilot
      run python scripts/03_generate.py capability-pilot ;;
    pilot-judge)
      judge_on
      run python scripts/04_judge.py pilot
      run python scripts/04_judge.py capability-pilot
      run python scripts/hand_check.py sample ;;
    pilot-gates)
      run python scripts/05_gates.py pilot ;;
    full-train)
      judge_off; run python scripts/06_train.py full ;;
    full-gen)
      judge_off
      run python scripts/03_generate.py full
      run python scripts/03_generate.py capability-full ;;
    full-judge)
      judge_on
      run python scripts/04_judge.py full
      run python scripts/04_judge.py capability-full ;;
    full-gates)
      run python scripts/05_gates.py full ;;
    analyze)
      run python scripts/07_analyze.py
      run python scripts/09_exploratory.py ;;
    phase3-gpu)
      judge_off
      echo ">>> $(date '+%F %T') Phase 3 directions / analyze / causal"
      phase3 directions
      [[ $PHASE3_SKIPPED -eq 1 ]] && { echo "Phase 3 skipped (H2 slope <= 0)"; return; }
      phase3 analyze
      phase3 causal ;;
    phase3-judge)
      judge_on
      phase3 judge
      [[ $PHASE3_SKIPPED -eq 1 ]] && { echo "Phase 3 skipped (H2 slope <= 0)"; return; }
      phase3 report ;;
    base-long)
      judge_off; run python scripts/03_generate.py phase1-long
      judge_on;  run python scripts/04_judge.py phase1-long
      run python scripts/10_base_long.py ;;
    export)
      judge_off
      run python scripts/export_findings.py ;;
    *) echo "unknown step: $1"; usage ;;
  esac
}

for s in $FROM $ONLY; do
  printf '%s\n' "${STEPS[@]}" | grep -qx "$s" || { echo "unknown step: $s (see --list)"; exit 1; }
done
started=0
[[ -z "$FROM" && -z "$ONLY" ]] && started=1
for s in "${STEPS[@]}"; do
  if [[ -n "$ONLY" ]]; then [[ "$s" == "$ONLY" ]] || continue
  elif [[ $started -eq 0 ]]; then [[ "$s" == "$FROM" ]] && started=1 || continue
  fi
  CURRENT="$s"
  step "$s"
done
CURRENT="(finished)"
judge_off
echo
echo "done. Results: $OUT/report_auto.md and findings/. Hand-check: $OUT/handcheck/sample.md"
