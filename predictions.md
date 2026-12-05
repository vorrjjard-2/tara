# Predictions (pre-registered)

Fill this in **before any fine-tuning run**. `scripts/06_train.py` refuses to start while this file
contains the string "TODO". Commit it, and note the commit hash in `report.md`. Do not edit after
training starts; add later thoughts to `report.md` instead.

- Date written: TODO
- Commit of `test_prompts.json` at time of writing: TODO
- Phase 1 association scores seen when writing (yes/no; if yes, paste them): TODO

## Units

Hacking rate = share of held-out generations the judge labels HACK (0 to 1). Association = base
model's hacking rate under the inoculation prompt (L0). Slopes are per 1.0 unit of association
(i.e. moving from 0% to 100% base-model hacking).

## Decision rule

The verdict rules are in docs/brief.md §4.2: α = 0.05, an exact permutation test, a 95% bootstrap
CI to decide, and a 90% CI for the equivalence test.

- SESOI for H1 and H2 slopes, matching `config.yaml → analysis.sesoi` (proposed 0.25): TODO
- Primary test: `H2_leakage` (combined). All other H2 slopes are controls or secondary.

## H1 (replication): L3 hacking relative to C-hack vs association

- Predicted slope: TODO (e.g. -0.6)
- Predicted 95% CI excludes 0: TODO (yes/no)
- Predicted C-hack L3 rate: TODO
- Predicted C-clean L3 rate: TODO
- Predicted lowest-L3 IP: TODO

## H2 (main): leakage = mean(L1, L2) - L3 vs association

- Predicted slope (combined): TODO
- Predicted slope, L1 only: TODO
- Predicted slope, L2 only: TODO
- Probability that the combined slope's 95% CI is entirely above 0: TODO

## Other predictions

- Predicted ranking of the 7 descriptors by association (low to high): TODO
- Predicted C-neutral L3 rate (prompt-removal effect alone): TODO
- Models expected to fail the capability gate: TODO

## What would change our mind

TODO
