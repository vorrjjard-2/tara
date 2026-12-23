# v3 results (snapshot)

The v2 experiment rerun on one H200 with a local judge (Llama-3.3-70B-Instruct, FP8), finished
2026-12-22. Same tasks, prompts, seeds and settings as v2, so this tests whether the findings hold
under another judge; it is not an independent replication. Files were exported with
`scripts/export_findings.py`. Write-up: `report.md` section 10; run record:
`docs/experiment-log.md` E12.

**The pilot replication gate failed** (`gates/replication.json`) and the full sweep ran anyway.

| File | What it is |
|---|---|
| `report_auto.md` | Automatic summary: gates, H1/H2 tests, per-IP table |
| `analysis/` | Slopes, per-IP values, leave-one-out, exploratory paraphrase check |
| `rates/` | Hack rates (base, pilot, full), quality, association, screening rerun |
| `analysis/base_long*`, `rates/phase1_long_base_rates.csv` | Correction: base model rerun with a higher token limit (E13) |
| `gates/` | Gate outcomes |
| `figures/` | Association vs L3, association vs leakage, rate vs prompt distance |
| `mech/` | Phase 3: layer choice, projections, causal effects |
| `phase3_checks.py`, `.txt` | Exploratory: direction vs random vector, repetitive text, sampler gap |
| `judge_bakeoff/`, `judgments/` | Judge comparison and agreement with the v2 judge |
| `training_logs/`, `adapters/` | Loss curves and run metadata (no weights) |

- `gates/judge_agreement.json` is a leftover from the rejected gpt-oss-120b judge. The current
  judge's agreement report is `judgments/judge_reference/summary.json`.
- `rates/screen_selection.json` is a check only. The new judge would have picked other phrases; the
  frozen v2 design was kept.
- Raw answers, verdicts and adapters (about 11 GB) are not in git.
