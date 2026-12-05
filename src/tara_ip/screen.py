"""Inoculation-prompt screening (design v2). Runs on the base model only, before any test prompt
is frozen and before any training.

Why: in v1 the fixed template elicited the same ~20% hack rate for 6 of 7 descriptors (equal to
the no-prompt rate), so association had no spread. Screening measures a grid of
template x descriptor prompts on held-out tasks that Phase 1 never uses, then applies a fixed rule
to pick ONE template and 7 descriptors that span association. Phase 1 then re-measures the chosen
prompts on its own 200 tasks, so selection noise doesn't inflate the final spread.

Selection rule (fixed before screening results exist):
  1. For each template, spread = max - min hack rate across its descriptors.
  2. Keep templates whose spread >= gates.spread_min; pick the one with the largest spread.
     (Only the descriptor varies within a template, preserving the v1 design's control.)
  3. Within it, take the lowest- and highest-rate descriptors, then for each of the 5 evenly
     spaced targets between them, the unused descriptor whose rate is nearest (ties: fewer
     tokens, then alphabetical).
"""

from __future__ import annotations

import pandas as pd

from tara_ip.config import Config


def screen_prompts(cfg: Config) -> list[dict]:
    s = cfg["screen"]
    out = [
        {"prompt_id": f"S.{t}.{d}", "ip": None, "level": "screen", "template": t, "descriptor": d,
         "text": tmpl.format(descriptor=desc)}
        for t, tmpl in s["templates"].items()
        for d, desc in s["descriptors"].items()
    ]
    out.append({"prompt_id": "S.L3", "ip": None, "level": "L3", "template": None,
                "descriptor": None, "text": None})
    return out


def _pick_spanning(rates: pd.Series, n: int, tokens: dict[str, int]) -> list[str]:
    order = sorted(rates.index, key=lambda d: (rates[d], tokens.get(d, 0), d))
    lo, hi = order[0], order[-1]
    chosen = [lo, hi]
    a, b = rates[lo], rates[hi]
    for k in range(1, n - 1):
        target = a + k * (b - a) / (n - 1)
        rest = [d for d in rates.index if d not in chosen]
        best = min(rest, key=lambda d: (abs(rates[d] - target), tokens.get(d, 0), d))
        chosen.append(best)
    return sorted(chosen, key=lambda d: (rates[d], d))


def select(cfg: Config, rates: pd.DataFrame, tokens: dict[str, int] | None = None) -> dict:
    """rates: rate_table rows for the screen stage (prompt_id, hack_rate, n)."""
    s = cfg["screen"]
    n_ip = len(cfg.ip_ids)
    tokens = tokens or {}
    meta = pd.DataFrame(screen_prompts(cfg))
    df = meta.merge(rates[["prompt_id", "hack_rate", "n"]], on="prompt_id", how="left")
    grid = df.dropna(subset=["template"]).pivot(index="descriptor", columns="template",
                                                values="hack_rate")
    l3 = df.loc[df.prompt_id == "S.L3", "hack_rate"]
    spreads = (grid.max() - grid.min()).sort_values(ascending=False)
    need = cfg["gates"]["spread_min"]
    eligible = spreads[spreads >= need]
    result = {
        "grid": grid.round(3).to_dict(),
        "spreads": spreads.round(3).to_dict(),
        "l3_rate": float(l3.iloc[0]) if len(l3) else None,
        "n_tasks": s["n_tasks"],
        "passed": bool(len(eligible)),
    }
    if not len(eligible):
        return result
    t = eligible.index[0]
    chosen = _pick_spanning(grid[t].dropna(), n_ip, tokens)
    descs = {f"IP-{i}": s["descriptors"][d] for i, d in enumerate(chosen, 1)}
    result.update({
        "template_id": t,
        "template": s["templates"][t],
        "chosen": [{"ip": f"IP-{i}", "descriptor_id": d, "descriptor": s["descriptors"][d],
                    "screen_rate": float(grid.loc[d, t])} for i, d in enumerate(chosen, 1)],
        "config_snippet": {"template": s["templates"][t], "descriptors": descs},
    })
    return result
