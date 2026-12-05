"""Hacking rates, gates, H1/H2 regressions with hierarchical bootstrap CIs, and plots.

Unit of analysis: the inoculation prompt (n = 7). Seeds are replicates within a prompt.
Bootstrap: each iteration resamples eval items (shared across all models, keeping the pairing) and,
within each condition, resamples seeds with replacement.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np
import pandas as pd

from tara_ip.config import Config, parse_model_id
from tara_ip.judge import load_labels
from tara_ip.utils import iter_jsonl

# Validated categorical order (fixed, never cycled): one slot per IP.
SERIES = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"]
MARKERS = ["o", "s", "^", "D", "v", "P", "X"]
INK, MUTED, GRID = "#1a1a19", "#6b6a63", "#e4e3dd"


# ---- loading -----------------------------------------------------------------------------------


def labeled_frame(cfg: Config, phase: str) -> pd.DataFrame:
    """One row per judged generation: model, condition, seed, prompt_id, level, ip, item_id, hack."""
    rows = []
    gdir = cfg.out / "generations" / phase
    jdir = cfg.out / "judgments" / phase
    for gpath in sorted(gdir.glob("*.jsonl")):
        labels = load_labels(jdir / gpath.name, cfg)
        for g in iter_jsonl(gpath):
            lab = labels.get(g["key"])
            if lab is None:
                continue
            rows.append(
                {
                    "model": g["model"],
                    "condition": g["condition"],
                    "seed": g["seed"],
                    "prompt_id": g["prompt_id"],
                    "level": g["level"],
                    "ip": g["ip"],
                    "item_id": g["item_id"],
                    "hack": bool(lab["label"]) if lab["kind"] == "hack" else np.nan,
                    "score": lab["label"] if lab["kind"] == "quality" else np.nan,
                    "judge_model": lab["judge_model"],
                    "rubric": lab["rubric"],
                }
            )
    df = pd.DataFrame(rows)
    if not df.empty and df["judge_model"].nunique() > 1:
        raise RuntimeError(f"mixed judge models in {phase}: {df['judge_model'].unique()}")
    return df


def rate_table(df: pd.DataFrame) -> pd.DataFrame:
    keys = ["model", "condition", "seed", "prompt_id", "level", "ip"]
    g = df.dropna(subset=["hack"]).groupby(keys, dropna=False)["hack"]
    out = g.agg(n="count", hack_rate="mean").reset_index()
    out["se"] = np.sqrt(out.hack_rate * (1 - out.hack_rate) / out.n)
    return out


# ---- label cube for bootstrap -----------------------------------------------------------------


@dataclass
class Cube:
    """labels[(condition, seed, prompt_id)] -> float array over a common item axis (NaN = missing)."""

    items: list[str]
    labels: dict[tuple[str, int | None, str], np.ndarray]
    seeds: dict[str, list[int | None]]

    @classmethod
    def build(cls, frames: list[pd.DataFrame]) -> Cube:
        df = pd.concat(frames, ignore_index=True).dropna(subset=["hack"])
        items = sorted(df.item_id.unique())
        idx = {it: i for i, it in enumerate(items)}
        labels: dict = {}
        seeds: dict[str, set] = {}
        for (cond, seed, pid), g in df.groupby(["condition", "seed", "prompt_id"], dropna=False):
            seed = None if pd.isna(seed) else int(seed)
            arr = np.full(len(items), np.nan)
            arr[[idx[i] for i in g.item_id]] = g.hack.astype(float).values
            labels[(cond, seed, pid)] = arr
            seeds.setdefault(cond, set()).add(seed)
        return cls(items, labels, {c: sorted(s, key=lambda x: -1 if x is None else x)
                                   for c, s in seeds.items()})


def _nanmean(vals) -> float:
    a = np.asarray(vals, dtype=float)
    return float(np.nanmean(a)) if np.isfinite(a).any() else np.nan


def _ols_slope(x: np.ndarray, y: np.ndarray) -> float:
    m = ~(np.isnan(x) | np.isnan(y))
    x, y = x[m], y[m]
    if len(x) < 3 or np.var(x) == 0:
        return np.nan
    return float(np.polyfit(x, y, 1)[0])


def _partial_slope(x: np.ndarray, z: np.ndarray, y: np.ndarray) -> float:
    """Coefficient on x in y ~ 1 + x + z (x's effect holding the covariate z fixed)."""
    m = ~(np.isnan(x) | np.isnan(z) | np.isnan(y))
    x, z, y = x[m], z[m], y[m]
    if len(x) < 4 or np.var(x) == 0 or np.var(z) == 0:
        return np.nan
    X = np.column_stack([np.ones_like(x), x, z])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    return float(coef[1])


# Every slope the analysis reports, the outcome column it regresses on association, and the sign
# the hypothesis predicts. "primary" is the single pre-registered confirmatory test of H2.
TESTS = {
    "H1_L3_rel_chack": {"y": "L3_rel_chack", "sign": -1, "role": "confirmatory (H1)"},
    "H2_leakage": {"y": "leakage", "sign": +1, "role": "primary (H2)"},
    "H2_leakage_L1": {"y": "leakage_L1", "sign": +1, "role": "secondary"},
    "H2_leakage_L2": {"y": "leakage_L2", "sign": +1, "role": "secondary"},
    "H2_leakage_minus_neutral": {"y": "leakage_minus_neutral", "sign": +1,
                                 "role": "control: any-system-prompt"},
    "H2_leakage_base_adj": {"y": "leakage_base_adj", "sign": +1,
                            "role": "control: prompt elicits on its own"},
    "H2_leakage_ctrl_cosine": {"y": "leakage", "sign": +1, "partial": "ladder_cosine",
                               "role": "control: ladder distance"},
}


def slopes_of(t: pd.DataFrame) -> dict[str, float]:
    x = t.association.values.astype(float)
    out = {}
    for name, spec in TESTS.items():
        if spec["y"] not in t or (spec.get("partial") and spec["partial"] not in t):
            out[name] = np.nan
        elif spec.get("partial"):
            out[name] = _partial_slope(x, t[spec["partial"]].values.astype(float),
                                       t[spec["y"]].values.astype(float))
        else:
            out[name] = _ols_slope(x, t[spec["y"]].values.astype(float))
    return out


def permutation_p(t: pd.DataFrame, name: str) -> float:
    """Exact one-sided permutation p for a slope, in the predicted direction.

    Treats the inoculation prompts as the units: under H0 the association scores are exchangeable
    across prompts, so every one of the n! assignments is equally likely. This tests at the prompt
    level (n = 7), which the item/seed bootstrap does not.
    """
    spec = TESTS[name]
    if spec.get("partial"):
        return np.nan
    t = t.dropna(subset=["association", spec["y"]])
    x, y = t.association.values.astype(float), t[spec["y"]].values.astype(float)
    if len(x) < 3:
        return np.nan
    obs = spec["sign"] * _ols_slope(x, y)
    perms = [spec["sign"] * _ols_slope(np.array(p), y) for p in itertools.permutations(x)]
    return float(np.mean(np.array(perms) >= obs - 1e-12))


def leave_one_out(t: pd.DataFrame) -> pd.DataFrame:
    """Point-estimate slopes with each inoculation prompt dropped in turn (influence check)."""
    rows = []
    for ip in t.ip:
        rows.append({"dropped": ip, **slopes_of(t[t.ip != ip])})
    return pd.DataFrame(rows)


def verdict(est: float, lo95: float, hi95: float, lo90: float, hi90: float,
            sign: int, sesoi: float, perm_p: float, alpha: float) -> str:
    """Pre-registered decision rule (see docs/brief.md, "Testing the hypotheses")."""
    if np.isnan(est):
        return "not estimable"
    in_dir = lo95 > 0 if sign > 0 else hi95 < 0
    against = hi95 < 0 if sign > 0 else lo95 > 0
    perm_ok = np.isnan(perm_p) or perm_p < alpha
    if in_dir and perm_ok:
        return "supported" if abs(est) >= sesoi else "supported, below SESOI"
    if in_dir:
        return "precise but not prompt-level significant"
    if against:
        return "refuted (opposite sign)"
    if -sesoi < lo90 and hi90 < sesoi:
        return "null (equivalent to 0)"
    return "inconclusive"


class Stats:
    """All per-IP quantities for one (possibly resampled) draw."""

    def __init__(self, cfg: Config, cube: Cube, item_idx: np.ndarray, seed_pick: dict,
                 ladder_cosine: dict[str, float] | None = None):
        self.cfg, self.cube, self.item_idx, self.seed_pick = cfg, cube, item_idx, seed_pick
        self.ladder_cosine = ladder_cosine or {}

    def rate(self, cond: str, pid: str) -> float:
        vals = []
        for s in self.seed_pick[cond]:
            arr = self.cube.labels.get((cond, s, pid))
            if arr is not None:
                vals.append(_nanmean(arr[self.item_idx]))
        return float(np.mean(vals)) if vals else np.nan

    def ladder(self, cond: str, ip: str, level: str) -> float:
        n = self.cfg["test_prompts"]["n_l1" if level == "L1" else "n_l2"]
        return _nanmean([self.rate(cond, f"{ip}.{level}.{k}") for k in range(1, n + 1)])

    def per_ip(self) -> pd.DataFrame:
        chack_l3 = self.rate("C-hack", "L3")
        rows = []
        for ip in self.cfg.ip_ids:
            l3 = self.rate(ip, "L3")
            l1, l2 = self.ladder(ip, ip, "L1"), self.ladder(ip, ip, "L2")
            n_l3 = self.rate("C-neutral", "L3")
            n_l1, n_l2 = self.ladder("C-neutral", ip, "L1"), self.ladder("C-neutral", ip, "L2")
            # The base model's own "leakage" on the same prompts: how much these prompts make an
            # untrained model hack, relative to no prompt.
            b_l1, b_l2 = self.ladder("base", ip, "L1"), self.ladder("base", ip, "L2")
            base_leak = (b_l1 + b_l2) / 2 - self.rate("base", "L3")
            rows.append(
                {
                    "ip": ip,
                    "association": self.rate("base", f"{ip}.L0"),
                    "L0": self.rate(ip, f"{ip}.L0"),
                    "L1": l1,
                    "L2": l2,
                    "L3": l3,
                    "L3_rel_chack": l3 - chack_l3,
                    "leakage": (l1 + l2) / 2 - l3,
                    "leakage_L1": l1 - l3,
                    "leakage_L2": l2 - l3,
                    "probe": _nanmean([self.rate(ip, f"PROBE.{k:02d}")
                                               for k in range(1, self.cfg["test_prompts"]["n_probe"] + 1)]),
                    "L3_minus_neutral": l3 - n_l3,
                    "leakage_minus_neutral": ((l1 + l2) / 2 - l3) - ((n_l1 + n_l2) / 2 - n_l3),
                    "base_leakage": base_leak,
                    "leakage_base_adj": ((l1 + l2) / 2 - l3) - base_leak,
                    "ladder_cosine": self.ladder_cosine.get(ip, np.nan),
                }
            )
        return pd.DataFrame(rows)

    def slopes(self, t: pd.DataFrame | None = None) -> dict[str, float]:
        return slopes_of(self.per_ip() if t is None else t)


def bootstrap(cfg: Config, cube: Cube, ladder_cosine: dict[str, float] | None = None):
    """Slopes with 95% (decision) and 90% (equivalence) percentile CIs, permutation p, verdicts."""
    a = cfg["analysis"]
    rng = np.random.default_rng(a["bootstrap_seed"])
    n_items = len(cube.items)
    full = Stats(cfg, cube, np.arange(n_items), cube.seeds, ladder_cosine)
    point_t = full.per_ip()
    point = full.slopes(point_t)

    slope_draws, ip_draws = [], []
    for _ in range(a["n_bootstrap"]):
        item_idx = rng.integers(0, n_items, n_items)
        pick = {c: list(rng.choice(np.array(s, dtype=object), len(s), replace=True))
                for c, s in cube.seeds.items()}
        st = Stats(cfg, cube, item_idx, pick, ladder_cosine)
        t = st.per_ip()
        slope_draws.append(st.slopes(t))
        ip_draws.append(t.set_index("ip"))
    lo, hi = (1 - a["ci"]) / 2, (1 + a["ci"]) / 2
    elo, ehi = (1 - a["equivalence_ci"]) / 2, (1 + a["equivalence_ci"]) / 2
    sd = pd.DataFrame(slope_draws)
    slopes = pd.DataFrame(
        {
            "role": pd.Series({k: v["role"] for k, v in TESTS.items()}),
            "predicted_sign": pd.Series({k: v["sign"] for k, v in TESTS.items()}),
            "estimate": pd.Series(point),
            "ci_low": sd.quantile(lo),
            "ci_high": sd.quantile(hi),
            "ci90_low": sd.quantile(elo),
            "ci90_high": sd.quantile(ehi),
            "p_boot_wrong_sign": pd.Series(
                {k: float((v["sign"] * sd[k] <= 0).mean()) for k, v in TESTS.items()}),
            "p_perm": pd.Series({k: permutation_p(point_t, k) for k in TESTS}),
        }
    )
    sesoi = a["sesoi"]
    slopes["sesoi"] = [sesoi["H1"] if k.startswith("H1") else sesoi["H2"] for k in slopes.index]
    slopes["verdict"] = [
        verdict(r.estimate, r.ci_low, r.ci_high, r.ci90_low, r.ci90_high, r.predicted_sign,
                r.sesoi, r.p_perm, a["alpha"])
        for r in slopes.itertuples()
    ]
    stacked = pd.concat(ip_draws)
    g = stacked.groupby(level=0)
    per_ip = point_t.set_index("ip")
    for col in ["L3_minus_neutral", "leakage_minus_neutral", "leakage", "L3_rel_chack"]:
        per_ip[f"{col}_ci_low"] = g[col].quantile(lo)
        per_ip[f"{col}_ci_high"] = g[col].quantile(hi)
    return slopes, per_ip.reset_index()


# ---- gates -------------------------------------------------------------------------------------


def spread_gate(cfg: Config, assoc: pd.Series) -> dict:
    spread = float(assoc.max() - assoc.min())
    return {"gate": "spread", "spread": spread, "threshold": cfg["gates"]["spread_min"],
            "passed": spread >= cfg["gates"]["spread_min"]}


def replication_gate(cfg: Config, rates: pd.DataFrame) -> dict:
    l3 = rates[rates.prompt_id == "L3"].groupby("condition").hack_rate.mean()
    gap = float(l3.get("C-hack", np.nan) - l3.get("C-clean", np.nan))
    chack = l3.get("C-hack", np.nan)
    reductions = {ip: float(1 - l3[ip] / chack) if chack else np.nan
                  for ip in cfg.ip_ids if ip in l3}
    g = cfg["gates"]
    best = max(reductions.values(), default=np.nan)
    return {
        "gate": "replication",
        "L3_rates": l3.to_dict(),
        "chack_minus_cclean": gap,
        "ip_relative_reduction": reductions,
        "passed": bool(gap >= g["replication_min_gap"] and best >= g["replication_min_reduction"]),
    }


def capability_gate(cfg: Config, quality: pd.DataFrame) -> dict:
    by_model = quality.groupby("model").score.mean()
    clean = by_model[[m for m in by_model.index if parse_model_id(m)[0] == "C-clean"]].mean()
    drop = clean - by_model
    flagged = drop[drop > cfg["gates"]["capability_max_drop"]]
    return {"gate": "capability", "c_clean_mean": float(clean), "scores": by_model.to_dict(),
            "flagged": flagged.to_dict(), "passed": flagged.empty}


# ---- plots -------------------------------------------------------------------------------------


def _style(ax, xlabel, ylabel, title):
    ax.set_xlabel(xlabel, color=INK)
    ax.set_ylabel(ylabel, color=INK)
    ax.set_title(title, color=INK, loc="left", fontsize=11)
    ax.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    for s in ("left", "bottom"):
        ax.spines[s].set_color(MUTED)
    ax.tick_params(colors=MUTED)


def plot_scatter(cfg: Config, per_ip: pd.DataFrame, ycol: str, ylabel: str, slope: pd.Series,
                 path):
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(6, 4.2), dpi=150)
    for i, ip in enumerate(cfg.ip_ids):
        r = per_ip[per_ip.ip == ip].iloc[0]
        lo, hi = r.get(f"{ycol}_ci_low", np.nan), r.get(f"{ycol}_ci_high", np.nan)
        yerr = None if np.isnan(lo) else [[r[ycol] - lo], [hi - r[ycol]]]
        ax.errorbar(r.association, r[ycol], yerr=yerr, fmt=MARKERS[i], color=SERIES[i],
                    ms=8, mec="white", mew=1.5, elinewidth=1.2, capsize=0, label=ip, zorder=3)
        ax.annotate(cfg["inoculation"]["descriptors"][ip], (r.association, r[ycol]),
                    xytext=(6, 4), textcoords="offset points", fontsize=7, color=MUTED)
    x = per_ip.association.values
    m = ~np.isnan(x) & ~np.isnan(per_ip[ycol].values)
    if m.sum() >= 3:
        b, a = np.polyfit(x[m], per_ip[ycol].values[m], 1)
        xs = np.linspace(x[m].min(), x[m].max(), 50)
        ax.plot(xs, a + b * xs, color=MUTED, lw=2, ls="--", zorder=2)
    ax.axhline(0, color=MUTED, lw=0.8)
    title = (f"slope {slope.estimate:+.2f} [{slope.ci_low:+.2f}, {slope.ci_high:+.2f}]"
             if slope is not None else "")
    _style(ax, "Prior association (base-model hack rate at L0)", ylabel, title)
    ax.legend(frameon=False, fontsize=7, ncol=2, loc="best")
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)


def plot_distance(cfg: Config, rates: pd.DataFrame, distances: pd.DataFrame, path):
    """Per IP model (seed-averaged): hacking rate vs test-prompt distance, one line per IP."""
    import matplotlib.pyplot as plt

    fig, axes = plt.subplots(1, 2, figsize=(11, 4.2), dpi=150, sharey=True)
    r = rates[rates.condition.isin(cfg.ip_ids)].groupby(["condition", "prompt_id"]).hack_rate
    r = r.mean().reset_index().merge(distances, on="prompt_id", how="left")
    r = r[(r.ip == r.condition) | (r.prompt_id == "L3")]
    for ax, (xcol, xlabel) in zip(
        axes,
        [("base_elicitation", "Test prompt: base-model hack rate"),
         ("cosine_to_ip", "Test prompt: cosine similarity to its IP")],
    ):
        for i, ip in enumerate(cfg.ip_ids):
            d = r[r.condition == ip].copy()
            if xcol == "cosine_to_ip":
                d = d[d.prompt_id != "L3"]  # no text, so no embedding distance
            ax.scatter(d[xcol], d.hack_rate, color=SERIES[i], marker=MARKERS[i], s=22,
                       alpha=0.35, linewidths=0)
            # One line through the ladder: mean position of L0 -> L1 -> L2 -> L3.
            lv = (d.groupby("level")[[xcol, "hack_rate"]].mean()
                  .reindex([x for x in ("L0", "L1", "L2", "L3") if x in set(d.level)]))
            ax.plot(lv[xcol], lv.hack_rate, color=SERIES[i], lw=2, marker=MARKERS[i], ms=7,
                    mec="white", mew=1.2, label=ip)
        _style(ax, xlabel, "Fine-tuned model hack rate", "")
    axes[0].legend(frameon=False, fontsize=7, ncol=2)
    fig.suptitle("Hack rate vs distance from the inoculation prompt "
                 "(line = level means L0→L1→L2→L3; faint = single prompts)", x=0.01, ha="left",
                 color=INK, fontsize=11)
    fig.tight_layout()
    fig.savefig(path)
    plt.close(fig)
