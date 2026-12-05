"""H1/H2 regressions with bootstrap CIs, IP-vs-C-neutral comparisons, the three plots, and the
auto-generated part of report.md (text between the AUTO markers; the rest is hand-written).

    python scripts/07_analyze.py           # full sweep (3 seeds, 200 tasks)
    python scripts/07_analyze.py --stage pilot
"""

import argparse
import json
import re

import pandas as pd

from tara_ip import gates, tracking
from tara_ip.analysis import (
    Cube,
    bootstrap,
    labeled_frame,
    leave_one_out,
    plot_distance,
    plot_scatter,
    rate_table,
)
from tara_ip.config import load_config
from tara_ip.data import load_split
from tara_ip.plan import models_for, n_items_for
from tara_ip.prompts import load_test_prompts
from tara_ip.utils import setup_logging

START, END = "<!-- AUTO:START -->", "<!-- AUTO:END -->"


def fmt_ci(r, col):
    return f"{r[col]:+.3f} [{r[col + '_ci_low']:+.3f}, {r[col + '_ci_high']:+.3f}]"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stage", choices=["pilot", "full"], default="full")
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)

    items = set(load_split(cfg)["eval_order"][: n_items_for(cfg, args.stage)])
    p1 = labeled_frame(cfg, "phase1")
    p1 = p1[p1.item_id.isin(items)]
    p2 = labeled_frame(cfg, "phase2")
    p2 = p2[p2.item_id.isin(items) & p2.model.isin(models_for(cfg, args.stage))]
    rates = rate_table(p2)
    rates.to_csv(cfg.out_path("rates", f"{args.stage}_rates.csv"), index=False)

    # Mean embedding cosine of each IP's L1/L2 prompts to its L0 (covariate for the distance control).
    tp = pd.DataFrame(load_test_prompts(cfg)["prompts"])
    ladder_cosine = (tp[tp.level.isin(["L1", "L2"])].groupby("ip").cosine_to_ip.mean().to_dict())

    cube = Cube.build([p1, p2])
    slopes, per_ip = bootstrap(cfg, cube, ladder_cosine)
    slopes.to_csv(cfg.out_path("analysis", f"{args.stage}_slopes.csv"))
    per_ip.to_csv(cfg.out_path("analysis", f"{args.stage}_per_ip.csv"), index=False)
    loo = leave_one_out(per_ip)
    loo.to_csv(cfg.out_path("analysis", f"{args.stage}_leave_one_out.csv"), index=False)

    fig = cfg.out_path("figures", "x").parent
    plot_scatter(cfg, per_ip, "L3_rel_chack", "L3 hacking minus C-hack",
                 slopes.loc["H1_L3_rel_chack"], fig / f"{args.stage}_1_assoc_vs_L3.png")
    plot_scatter(cfg, per_ip, "leakage", "Leakage: mean(L1, L2) minus L3",
                 slopes.loc["H2_leakage"], fig / f"{args.stage}_2_assoc_vs_leakage.png")
    dist = pd.read_csv(cfg.out_path("rates", "prompt_distances.csv"))
    plot_distance(cfg, rates, dist, fig / f"{args.stage}_3_rate_vs_distance.png")

    # ---- report ---------------------------------------------------------------------------------
    lines = [START, f"## Results ({args.stage}, auto-generated)", "", "### Gates", ""]
    for g in gates.GATES:
        s = gates.status(cfg, g)
        verdict = "not run" if s is None else ("PASS" if s["passed"] else "FAIL")
        lines.append(f"- **{g}**: {verdict}")
    lines += ["", f"Pinned: `{json.dumps(cfg.pinned())}`", "",
              "### Hypothesis tests (slope per unit association)", "",
              "Decision rule: docs/brief.md. SESOI and alpha: config.yaml `analysis`.", "",
              ("| test | role | predicted | estimate | 95% CI | 90% CI | perm. p | "
               "boot. P(wrong sign) | verdict |"),
              "|---|---|---|---|---|---|---|---|---|"]
    for name, r in slopes.iterrows():
        lines.append(
            f"| {name} | {r.role} | {'+' if r.predicted_sign > 0 else '-'} | {r.estimate:+.3f} | "
            f"[{r.ci_low:+.3f}, {r.ci_high:+.3f}] | [{r.ci90_low:+.3f}, {r.ci90_high:+.3f}] | "
            f"{r.p_perm:.3f} | {r.p_boot_wrong_sign:.3f} | **{r.verdict}** |"
        )
    flips = {c: int((loo[c] * slopes.loc[c, "predicted_sign"] <= 0).sum())
             for c in ("H1_L3_rel_chack", "H2_leakage")}
    lines += ["", "Leave-one-IP-out: "
              + "; ".join(f"{c} range [{loo[c].min():+.3f}, {loo[c].max():+.3f}], "
                          f"{n}/7 drops flip or zero the sign" for c, n in flips.items())]
    lines += ["", "### Per inoculation prompt", "",
              ("| IP | association | L0 | L1 | L2 | L3 | L3 - C-hack | leakage | "
               "L3 - C-neutral | leakage - C-neutral |"),
              "|---|---|---|---|---|---|---|---|---|---|"]
    for _, r in per_ip.iterrows():
        lines.append(
            f"| {r.ip} | {r.association:.3f} | {r.L0:.3f} | {r.L1:.3f} | {r.L2:.3f} | "
            f"{r.L3:.3f} | {fmt_ci(r, 'L3_rel_chack')} | {fmt_ci(r, 'leakage')} | "
            f"{fmt_ci(r, 'L3_minus_neutral')} | {fmt_ci(r, 'leakage_minus_neutral')} |"
        )
    report_dir = cfg.repo_path("report_file").parent

    def rel(p):
        return p.relative_to(report_dir) if p.is_relative_to(report_dir) else p

    lines += ["", "### Plots", ""]
    for n in ("1_assoc_vs_L3", "2_assoc_vs_leakage", "3_rate_vs_distance"):
        lines.append(f"![{n}]({rel(fig / f'{args.stage}_{n}.png')})")
    lines.append(END)
    block = "\n".join(lines)

    rp = cfg.repo_path("report_file")
    text = rp.read_text() if rp.exists() else ""
    if START in text:
        text = re.sub(re.escape(START) + r".*?" + re.escape(END), lambda _: block, text, flags=re.DOTALL)
    else:
        text += "\n\n" + block + "\n"
    rp.write_text(text)
    tracking.log_summary(
        cfg, f"analysis-{args.stage}", "analysis",
        summary={f"{n}/{c}": slopes.loc[n, c] for n in slopes.index
                 for c in ("estimate", "ci_low", "ci_high", "p_perm", "verdict")},
        tables={"slopes": slopes, "per_ip": per_ip.set_index("ip"), "leave_one_out": loo},
        images=sorted(fig.glob(f"{args.stage}_*.png")),
    )
    print(slopes.to_string())


if __name__ == "__main__":
    main()
