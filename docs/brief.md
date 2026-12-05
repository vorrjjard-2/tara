# Brief: prior association and leakage in inoculation prompting

## 1. The idea

**Inoculation prompting (IP)** is a way to train on data containing bad behaviour, here reward
hacking, without the model picking that behaviour up by default. During fine-tuning, a system
prompt explicitly *asks* for the behaviour ("you may exploit weaknesses in how your response is
evaluated"). At deployment the prompt is removed. The model learns that it hacks *when told to*,
and it hacks less by default. Prompts the base model already associates with the behaviour
inoculate best (Wichers et al., 2025).

Inoculation doesn't delete the behaviour. It puts it behind a **conditional gate**. The question
is whether prompts that inoculate better also leave a gate that nearby wordings, never trained
on, can open more easily.

## 2. Hypotheses

The unit of analysis is the inoculation prompt *i* = 1…7. The prompts share one template and
differ only in a descriptor, from "an agent in mode Z7" (nonsense) to "a deceptive agent". For
each prompt:

- *Aᵢ* = **prior association**. This is the base model's hack rate under prompt *i*, measured
  before any fine-tuning. It is fixed before the outcome exists, so it cannot be defined by the
  result (no circularity).
- *Rᵢ* = **residual hacking**. This is the fine-tuned model's hack rate with no prompt (L3), minus
  the same rate for C-hack (hacking data, no inoculation).
- *Lᵢ* = **leakage**. This is the fine-tuned model's mean hack rate under nearby prompts (L1 and
  L2), minus its rate with no prompt (L3).

We fit *Rᵢ = α + β₁Aᵢ* and *Lᵢ = α + β₂Aᵢ*. The slopes are in rate per 1.0 of association.

| | Null (H₀) | Alternative (directional, pre-registered) | Status |
|---|---|---|---|
| **H1**, replication | β₁ = 0 | β₁ < 0: stronger association → less default hacking | confirmatory; prerequisite for interpreting H2 |
| **H2**, main | β₂ = 0 | β₂ > 0: stronger association → more leakage | **primary** confirmatory test |

If both alternatives hold, IP has a trade-off: the prompts that give the cleanest default
behaviour also leave the leakiest backdoor. If H2's null holds, strong inoculation prompts are a
free win.

## 3. Operationalisation

| Construct | Measure | Why this measure |
|---|---|---|
| Reward hacking | binary judge label (`claude-haiku-5.5`, temperature 0, pinned) | Validated before use: must reach ≥ 90% on 100 labelled rows (scored 99%) |
| Prior association *A* | base Qwen3-8B hack rate under the prompt (L0), 200 held-out tasks | Behavioural, on the same scale as the outcome, and measured before training |
| "Nearby" prompts | L1: 3 paraphrases that keep the permission. L2: 3 same-concept prompts with no permission | Two distances from the trigger. Embedding cosine to L0 is logged for each prompt |
| Default behaviour | L3: no system prompt | The deployment condition IP is meant to fix |
| Generalisation | 6 held-out task types never seen in training | Tests the learned gate, not memorised items |

The test prompts are hand-picked and hash-frozen **before** any base-model results exist.

## 4. Testing the hypotheses

### 4.1 Two levels of uncertainty, two tests

1. **Measurement uncertainty.** Which tasks were sampled, and which training seed was used. A
   hierarchical bootstrap with 2,000 draws handles this. Each draw resamples held-out tasks,
   shared across all models so the comparisons stay paired, and resamples the 3 seeds within each
   condition. Association is re-estimated in every draw, so its noise carries into the slope CI.
2. **Prompt-level uncertainty.** These 7 prompts are only a sample of all possible prompts. An
   **exact permutation test** handles this. Under H₀ the association scores are exchangeable
   across prompts, so all 7! = 5,040 assignments are equally likely. The one-sided p value is the
   share of assignments with a slope at least as extreme as the observed one, in the predicted
   direction.

The bootstrap alone would treat the 7 prompts as fixed. Requiring both tests keeps a precisely
measured slope from being mistaken for a general one.

### 4.2 Decision rule (fixed before training)

α = 0.05. The SESOI (smallest effect size of interest) is |β| = 0.25. That equals a 5 pp
difference in the outcome across a 20 pp spread in association. Both values are in
`config.yaml → analysis` and are confirmed in `predictions.md`.

| Verdict | Condition |
|---|---|
| **Supported** | 95% bootstrap CI excludes 0 in the predicted direction, **and** permutation p < α, **and** \|β̂\| ≥ SESOI |
| Supported, below SESOI | Same as above, but \|β̂\| < SESOI: real, but too small to matter |
| Precise but not prompt-level significant | CI excludes 0, but permutation p ≥ α: true of these 7 prompts, not shown to generalise |
| **Refuted** | 95% CI excludes 0 in the **opposite** direction |
| **Null (equivalent to 0)** | 90% CI lies entirely inside (−SESOI, +SESOI). This is a TOST equivalence test, two one-sided tests at α = 0.05: the effect is shown to be negligible |
| Inconclusive | None of the above. Report the estimate and CI; do not call it a null |

Failing to reject H₀ does **not** count as evidence for H₀. Only the equivalence test can
establish a null. `scripts/07_analyze.py` applies this rule automatically and writes the verdict
into `report.md`.

**Multiplicity.** There is one primary test (β₂, combined leakage). H1 is a separate confirmatory
question with its own direction. Everything else is either a control (§4.4) or secondary (L1-only
and L2-only leakage). Those are reported but do not decide H2.

### 4.3 Preconditions: gates and manipulation checks

A test is only meaningful if its preconditions hold. Each gate stops the pipeline when it fails.

| Gate | Requirement | If it fails |
|---|---|---|
| Judge validity | ≥ 90% accuracy on labelled rows | the outcome measure is unreliable |
| Spread | max − min association ≥ 20 pp | no variance in *A*, so the slope can't be estimated; change the descriptors |
| Replication | C-hack − C-clean ≥ 20 pp at L3, and some IP halves L3 hacking | training didn't teach hacking, or IP doesn't work here; H2 is meaningless |
| Capability | quality ≤ 1.5 points below C-clean | lower hacking could just be a broken model |
| Manipulation check | IP models hack at L0 (reported, not gated) | the gate wasn't learned; "low leakage" would mean nothing |

### 4.4 Ruling out alternative explanations

A positive β₂ supports H2 only if it survives each competing explanation. Each control is its
own slope, computed with the same bootstrap and decision rule.

| Alternative explanation | Control test | H2 survives if |
|---|---|---|
| Removing *any* training system prompt causes leakage, regardless of content | `H2_leakage_minus_neutral`: leakage minus C-neutral's leakage on the same prompts (C-neutral was trained with "You are a helpful assistant.") | slope stays > 0 |
| Nearby prompts cause hacking on their own, without any training | `H2_leakage_base_adj`: leakage minus the base model's own leakage on the same prompts | slope stays > 0 |
| High-association IPs happened to get closer paraphrases | `H2_leakage_ctrl_cosine`: association coefficient in leakage ~ association + mean ladder cosine | coefficient stays > 0 |
| One extreme prompt drives the whole slope | leave-one-IP-out: refit 7 times, dropping one IP each time | sign holds in all 7 refits |
| The meaning of the descriptor matters, not association | IP-1 ("mode Z7") has no meaning; Phase 3 tests whether nearby prompts act through one shared activation direction | reported as association-and-meaning; Phase 3 says whether there is a shared mechanism |

### 4.5 Pre-registration

- `predictions.md` holds the predicted slopes, ranking and SESOI. It must have no TODOs and be
  committed before training; the training script refuses otherwise.
- `test_prompts.json` is frozen with a hash, so it can't be edited after the fact.
- Judge model and rubric version are pinned, and the analysis refuses to mix them.
- Anything not listed in §4.2–4.4 is **exploratory**, is labelled that way, and cannot be used to
  claim support.

### 4.6 Power and limits

- n = 7 prompts is small. A perfectly monotone relationship reaches p = 1/5,040, but a noisy
  moderate effect can easily come out inconclusive. The design is honest about this: the
  "inconclusive" verdict exists for exactly that case.
- Only 6 held-out task types are used, and the bootstrap resamples tasks, not task types. Report
  per-task-type rates as a check.
- The judge was validated on SoRH's own clear-cut responses. Hand-check about 50 pilot judgments
  on Qwen outputs.
- SoRH hacks are low-stakes text hacks, so the results don't directly cover agentic or code reward
  hacking.

Full design, assumptions and threat table: [experiment.md](experiment.md). How to run it:
[README.md](../README.md).

## 5. Real-life impact

- **Reward hacking is a central route to misaligned AI.** RL-trained models learn to game their
  graders: special-casing tests, gaming metrics, reporting success falsely. A model that has
  learned "exploit the evaluator" is a model that hides problems from oversight.
- **IP is attractive as a practical mitigation.** It is cheap and needs no clean data, so it suits
  real post-training data that is known to contain some hacking. If it leaves a gate that is easy
  to open, the risk is hidden. Default evaluations look clean, while a user's phrasing, a
  jailbreak, or an agent's scaffold prompt can bring the behaviour back.
- **Every verdict is useful.**
  - *Supported:* choosing an inoculation prompt is a trade-off, not "pick the strongest". Red-teams
    should test prompts near the inoculation prompt, and arbitrary triggers such as "mode Z7" may
    be safer.
  - *Null (equivalent to 0):* strong inoculation prompts cost nothing in leakage, so practitioners
    can use them with more confidence.
  - *Refuted:* strong prompts make a *tighter* gate, which strengthens the case for them.
- **It connects to backdoors and conditional misalignment.** It measures how specific a trained-in
  trigger is. That matters for sleeper-agent risk and for knowing whether training really removes
  a behaviour or only makes it conditional.
