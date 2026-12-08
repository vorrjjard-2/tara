# v2 full-sweep results (snapshot)

Copied on 2026-12-08 from Drive `MyDrive/tara/results/` after `05_gates.py full` and
`07_analyze.py` (design v2, 30 models: 10 conditions × seeds 0–2, 200 held-out tasks,
judge `anthropic/claude-haiku-5.5`, rubric hack-v1). `results/` is gitignored, so this folder is
the versioned copy used for the write-up. The write-up itself is in `report.md`.

| File | What it is |
|---|---|
| `analysis/full_slopes.csv` | Pre-registered H1/H2 slopes, 95%/90% bootstrap CIs, permutation p, verdicts |
| `analysis/full_per_ip.csv` | Per-IP association, L0–L3 rates, leakage and control quantities, with CIs |
| `analysis/full_leave_one_out.csv` | Each slope with one IP dropped |
| `analysis/exploratory_paraphrase_level.csv` | Output of `exploratory.py`: per-paraphrase trained, base, C-hack, C-neutral rates |
| `rates/full_rates.csv` | Hack rate per model × prompt (30 models × 60 prompts + probes, n ≈ 200 each) |
| `rates/pilot_rates.csv` | The same for the pilot (seed 0, 100 tasks) |
| `rates/phase1_base_rates.csv` | Base Qwen3-8B per prompt, 200 tasks (association = the L0 rows) |
| `rates/screen_selection.json` | Screening grid, spreads and the chosen template/descriptors |
| `gates/replication_pilot.json` | Pilot replication gate |
| `gates/capability.json` | Capability gate, all 30 models |
| `exploratory.py` | Not pre-registered: compression check and inoculated-vs-C-hack per paraphrase |

Still only on Drive (too large for git): raw generations (`generations/`), judge labels
(`judgments/`), adapters (`adapters/`), training logs, and the plots from `07_analyze.py`
(`plots/`). W&B project `tara-ip` holds training curves, judge runs and credit logs.

Not yet run: Phase 3 (`08_phase3.py`), allowed by the pre-registered rule (H2 estimate > 0).
