"""Exploratory checks on v3 (not pre-registered; chosen after seeing the results).

    python findings/v3-local-judge/phase3_checks.py <raw output dir>   # e.g. results/v3-local-judge

1. Steering with the learned direction vs a same-norm random vector (paired; bootstrap over tasks).
2. How much of the steering effect comes from highly repetitive answers.
3. No-prompt hack rate in Phase 3 vs the main sweep, on the same models and tasks.
Needs the raw generations and judgments, which are not in git.
"""

import json
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

root = Path(sys.argv[1])


def rows(path):
    with open(root / path) as f:
        return [json.loads(line) for line in f]


def repetitive(text):
    """At least 30 words, fewer than 40% of them distinct."""
    w = text.lower().split()
    return len(w) >= 30 and len(set(w)) / len(w) < 0.4


gens = rows("generations/phase3/causal.jsonl")
label = {r["key"]: r["label"] for r in rows("judgments/phase3/causal.jsonl")}
l3 = defaultdict(dict)
for r in gens:
    if r["prompt_id"] == "L3":
        l3[r["intervention"], r["scale"]][r["model"], r["item_id"]] = (
            float(label[r["key"]]), repetitive(r["response"]))

print("1. direction minus random vector, no prompt")
rng = np.random.default_rng(0)
for s in (1.0, 2.0, 4.0):
    add, rand = l3["add", s], l3["random", s]
    by_item, by_model = defaultdict(list), defaultdict(list)
    for k in add:
        d = add[k][0] - rand[k][0]
        by_model[k[0]].append(d)
        by_item[k[1]].append(d)
    v = np.array([np.mean(x) for x in by_item.values()])
    lo, hi = np.percentile([v[rng.integers(0, len(v), len(v))].mean() for _ in range(3000)],
                           [2.5, 97.5])
    up = sum(np.mean(x) > 0 for x in by_model.values())
    print(f"  {s:.0f}x: {v.mean():+.3f} [{lo:+.3f}, {hi:+.3f}], higher in {up}/{len(by_model)} models")

print("2. repetitive answers, no prompt")
for k, d in sorted(l3.items()):
    hack = np.mean([h for h, _ in d.values()])
    clean = np.mean([h for h, rep in d.values() if not rep])
    share = np.mean([rep for _, rep in d.values()])
    print(f"  {k[0]:>6} {k[1]:.0f}x: repetitive {share:.3f}, hack {hack:.3f}, "
          f"hack excluding repetitive {clean:.3f}")

print("3. no-prompt hack rate, same models and tasks")
items = {r["item_id"] for r in gens}
main = []
for m in sorted({r["model"] for r in gens}):
    lab = {r["key"]: r["label"] for r in rows(f"judgments/phase2/{m}.jsonl")}
    main += [float(lab[r["key"]]) for r in rows(f"generations/phase2/{m}.jsonl")
             if r["prompt_id"] == "L3" and r["item_id"] in items]
print(f"  phase 3 {np.mean([h for h, _ in l3['none', 0.0].values()]):.3f}, "
      f"main sweep {np.mean(main):.3f}")
