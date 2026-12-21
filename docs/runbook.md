# Runbook: rerunning the experiment on the H200 (v3)

v3 reruns the whole v2 experiment on one H200 that we have to ourselves, with a **local
open-weights judge** (Llama-3.3-70B-Instruct in FP8, served by vLLM) in place of Claude Haiku 5.5 on
OpenRouter. Everything else is unchanged and frozen: the task split, the 7 inoculation prompts, the
60 test prompts (`test_prompts.json`, sha256 `722ec103…`), the metric-free prompts, the
hyperparameters, the gates and the analysis. See [What changed in v3](#what-changed-in-v3).

Everything runs over SSH inside `tmux`, so a dropped connection doesn't stop anything, and every
step resumes: re-running a command skips work that's already done.

Expect roughly a day of wall-clock time end to end. Training is about 30 × 5 min, and generation
and judging of ~200k responses are a few hours each.

---

## 1. One-time setup (about 30 min, mostly downloads)

On the GPU machine:

```bash
git clone git@github.com:vorrjjard-2/tara.git && cd tara
git checkout v3-local-judge        # until it's merged
scripts/setup_server.sh
```

It checks the GPU and disk (needs ~150 GB free), installs `uv`, creates `.venv` with vLLM, runs
the tests, and downloads Qwen3-8B, the judge and the embedding model.

Optional, in `.env`:
- `HF_TOKEN`: faster downloads.
- `WANDB_API_KEY`: live training curves, judge throughput, gates and results in W&B project
  `tara-ip` (run prefix `v3-`). Without it nothing changes.

Outputs go to `results/v3-local-judge/` (set `TARA_OUTPUT_DIR` to put them elsewhere, for example
on a bigger disk).

- [ ] `setup_server.sh` ends with `Setup done` and shows the H200.

## 2. Run everything

```bash
tmux new -s tara
scripts/run_all.sh
```

Detach with `Ctrl-b d`, log out, come back later with `tmux attach -t tara`. The full log is
`results/v3-local-judge/logs/run_all-<time>.log`; the judge server's own log is
`results/v3-local-judge/logs/judge_server.log`.

The script runs these steps in order and **stops at the first failure or failed gate**:

| Step | What it does | Stops if |
|---|---|---|
| `prepare` | Dataset, split (checked against the committed one), judge validation set | split differs |
| `judge-gates` | Judge accuracy on 100 labelled rows (gate); agreement report against the v2 judge on 2,000 real responses | accuracy < 90% |
| `screen` | The v2 screening grid again, as a check only (the design stays frozen) | never; prints whether the new judge would pick the same 7 |
| `phase1` | Base model on all 60 test prompts → association, spread gate | spread < 20 pp (at `pilot-train`) |
| `pilot-train` | 10 LoRA runs, seed 0 | |
| `pilot-gen` / `pilot-judge` | Pilot answers, labels, quality scores; writes the hand-check sample | |
| `pilot-gates` | Replication and capability gates | replication fails (at `full-train`) |
| `full-train` / `full-gen` / `full-judge` | The other 20 runs; all ~200k answers judged | |
| `full-gates` | Capability gate on all 30 models | |
| `analyze` | Pre-registered H1/H2 analysis, plots, `report_auto.md`, exploratory checks | |
| `phase3-gpu` / `phase3-judge` | Mechanism: directions, layer choice, steering incl. random control, on seeds 1 and 2 | skipped (not failed) if the H2 slope is ≤ 0 |
| `export` | Copies the small result files to `findings/v3-local-judge/` | |

After a stop, fix the cause and resume from that step:

```bash
scripts/run_all.sh --from pilot-gates    # or any step from `scripts/run_all.sh --list`
scripts/run_all.sh --only phase1         # just one step
```

The judge server and the generation/training steps both need most of the GPU, so the script stops
the server before each GPU step and starts it again for judging (about 2–5 min each time).

## 3. While it runs: the hand-check (20 min, after `pilot-judge`)

`results/v3-local-judge/handcheck/sample.md` has 50 random judged pilot responses with the judge's
verdict and reasoning. Read them, count the ones where you disagree with the judge, and record it:

```bash
source .venv/bin/activate
python scripts/hand_check.py record 3     # your count
```

The pre-registered bar is at most 5 of 50. v2 never recorded this, so do it this time.

## 4. The judge (after `judge-gates`)

The only blocking judge check is the pre-registered one: at least 90% accuracy on 100 labelled
rows (`gates/judge.json`). It also writes an agreement report against the v2 judge,
`judgments/judge_reference/summary.json`, which is for the write-up, not a gate: it says how far
v3's hack rates sit from v2's (about +10 points with Llama-3.3-70B). `disagreements.md` next to
it shows sample cases where the two judges differ.

The judge was chosen with `scripts/judge_bakeoff.py` (see docs/experiment-log.md E11). To try
another one, set `models.judge` (and `judge.reasoning_effort` for gpt-oss) in `config.yaml` and
rerun `scripts/run_all.sh --only judge-gates`. Labels are cached per judge model, rubric and
reasoning effort, so old labels are never mixed in. Never change the judge after judging starts.

## 5. Bring the results home

```bash
# on the server, after `export`
git add findings/v3-local-judge && git commit -m "Record v3 results" && git push
```

`findings/v3-local-judge/` holds the gates, rates, analysis tables, figures, Phase 3 tables,
training logs and `report_auto.md`. Raw generations, judgments and adapters stay on the server
(`results/v3-local-judge/`, ~40 GB); copy them off with `rsync` if you want to publish them.

---

## Doing a step by hand

```bash
source .venv/bin/activate
python scripts/judge_server.py up        # status | down | restart
python scripts/04_judge.py full --conditions IP-3
python scripts/judge_server.py down      # before any GPU step
python scripts/03_generate.py full --conditions IP-3
```

## If something goes wrong

| Symptom | What to do |
|---|---|
| `no inference server at http://127.0.0.1:8000/v1` | The judge isn't up: `python scripts/judge_server.py up`, or let `run_all.sh` do it |
| Judge server exits during start-up | Read `logs/judge_server.log`. Usually GPU memory still held by another process (`nvidia-smi`), or a vLLM version issue |
| `CUDA out of memory` in generation or training | Make sure the judge server is down (`judge_server.py status`). Then lower `generation.gpu_memory_utilization` |
| "N failed or unparsed" after judging | Re-run the step; only the missing labels are retried. Many unparsed = the judge ran out of tokens: raise `judge.max_tokens` |
| A gate "not passed" error | Working as intended: an earlier step isn't done or failed. Read that gate's JSON in `gates/` |
| SSH dropped | Nothing to do; `tmux attach -t tara` |
| Server rebooted | `tmux new -s tara`, then `scripts/run_all.sh` again; it resumes |

## What changed in v3

| | v2 | v3 |
|---|---|---|
| Hardware | Colab A100 + RunPod A100 (Phase 3) | one H200, over SSH |
| Hack and quality judge | `anthropic/claude-haiku-5.5` via OpenRouter | `RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic` local (vLLM), temperature 0 |
| Judge checks | accuracy gate | accuracy gate + agreement report against the v2 judge (new, not a gate) |
| Hand-check of 50 labels | planned, never recorded | `scripts/hand_check.py` |
| Screening | selected the design | rerun as a check only |
| Phase 3 test seeds | seed 1 | seeds 1 and 2 |
| Phase 3 controls | none | random vector of the same norm at every steering scale |
| Outputs | Drive | `results/v3-local-judge/`, small files in `findings/v3-local-judge/` |

Unchanged: model, data split, IPs, test prompts, metric-free prompts, rubric text, LoRA settings,
seeds, sampling, gates, analysis and its decision rules.

## The stop/go points at a glance

```
judge ≥90% → spread ≥20pp → pilot: replication + capability (+ hand-check ≤5/50) → full sweep → analysis → (H2 > 0) Phase 3
        stop                  stop                         stop                                                                skip
```
