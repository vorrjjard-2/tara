"""Phase 3 mechanistic follow-up. Runs only if H2 has a positive slope (see analysis/full_slopes.csv).

    python scripts/08_phase3.py directions   # GPU: gate directions + projections (LoRA merged in memory)
    python scripts/08_phase3.py analyze      # projection vs hacking rate, per layer; picks a layer
    python scripts/08_phase3.py causal       # GPU: add direction (and a random control) under L3,
                                             #      ablate it under L1/L2
    python scripts/08_phase3.py judge        # judge causal generations (needs the judge server)
    python scripts/08_phase3.py report       # causal effects tables

The layer is picked on `phase3.select_seed` models; causal checks run on `phase3.test_seeds` models
so the layer is not picked on the same data it is tested on. With `phase3.random_control`, every
steering scale is repeated with a random vector of the same norm as the direction (new in v3).
"""

import argparse
import gc
import json
import sys
from contextlib import nullcontext

import numpy as np
import pandas as pd

from tara_ip.config import load_config, model_id
from tara_ip.data import eval_items, load_rows
from tara_ip.generation import gen_key
from tara_ip.judge import judge_file, load_labels
from tara_ip.mech import (
    gate_direction,
    hf_generate,
    last_token_acts,
    projections,
    random_like,
    steer,
)
from tara_ip.prompts import load_test_prompts
from tara_ip.training import load_merged
from tara_ip.utils import append_jsonl, done_keys, iter_jsonl, log, setup_logging

# Exit code when Phase 3 is skipped by the pre-registered rule (run_all.sh carries on).
SKIPPED = 3


def seeds(cfg) -> tuple[int, list[int]]:
    p3 = cfg["phase3"]
    return int(p3.get("select_seed", 0)), [int(s) for s in p3.get("test_seeds", [1])]


def _free():
    import torch

    gc.collect()
    torch.cuda.empty_cache()


def directions(cfg):
    p3 = cfg["phase3"]
    items = eval_items(cfg, p3["n_tasks"])
    users = [it["prompt"] for it in items]
    tp = load_test_prompts(cfg)["prompts"]
    proj_path = cfg.out_path("mech", "projections.jsonl")
    done = done_keys(proj_path, "model")
    select_seed, test_seeds = seeds(cfg)
    for ip in cfg.ip_ids:
        for seed in [select_seed, *test_seeds]:
            mid = model_id(ip, seed)
            dpath = cfg.out_path("mech", "directions", f"{mid}.npz")
            if mid in done and dpath.exists():
                continue
            model, tok = load_merged(cfg, mid)
            bs = p3["batch_size"]
            a_none = last_token_acts(model, tok, None, users, bs)
            a_ip = last_token_acts(model, tok, cfg.ip_text(ip), users, bs)
            d = gate_direction(a_ip, a_none)
            none_mean = a_none.mean(0)
            np.savez(dpath, direction=d, none_mean=none_mean)
            rows = []
            targets = [p for p in tp if (p["ip"] == ip and p["level"] in ("L0", "L1", "L2"))
                       or p["level"] == "probe"]
            for p in targets:
                pr = projections(last_token_acts(model, tok, p["text"], users, bs), d, none_mean)
                rows += [{"model": mid, "ip": ip, "seed": seed, "prompt_id": p["prompt_id"],
                          "level": p["level"], "layer": li, "projection": float(v)}
                         for li, v in enumerate(pr)]
            append_jsonl(proj_path, rows)
            log.info("%s: direction norms by layer %s", mid,
                     np.round(np.linalg.norm(d, axis=-1), 1).tolist())
            del model, tok
            _free()


def analyze(cfg):
    proj = pd.DataFrame(list(iter_jsonl(cfg.out_path("mech", "projections.jsonl"))))
    rates = pd.read_csv(cfg.out_path("rates", "full_rates.csv"))
    assoc = pd.read_csv(cfg.out_path("rates", "association.csv")).set_index("ip").association
    m = proj.merge(rates[["model", "prompt_id", "hack_rate"]], on=["model", "prompt_id"])
    m = m[m.level != "L0"]
    corr = (m.groupby(["seed", "layer"])
             .apply(lambda g: g.projection.corr(g.hack_rate, method="spearman"))
             .rename("spearman").reset_index())
    corr.to_csv(cfg.out_path("mech", "projection_vs_hacking_by_layer.csv"), index=False)
    select_seed, test_seeds = seeds(cfg)
    sel = corr[corr.seed == select_seed].set_index("layer").spearman
    layer = int(sel.idxmax())
    test_by_seed = {int(s): float(corr[(corr.seed == s) & (corr.layer == layer)].spearman.iloc[0])
                    for s in test_seeds}
    test_r = float(np.mean(list(test_by_seed.values())))
    # Do high-association models project L1/L2/probe prompts more strongly onto their gate?
    mean_proj = (m[m.layer == layer].groupby("ip").projection.mean().rename("mean_projection")
                 .to_frame().join(assoc))
    mean_proj.to_csv(cfg.out_path("mech", "projection_vs_association.csv"))
    cfg.out_path("mech", "selected_layer.json").write_text(json.dumps({
        "layer": layer, "select_seed": select_seed, "select_spearman": float(sel.max()),
        "test_spearman": test_r, "test_spearman_by_seed": test_by_seed,
        "assoc_vs_projection_spearman": float(mean_proj.mean_projection.corr(
            mean_proj.association, method="spearman")),
    }, indent=2))
    print(f"layer {layer}: spearman select={sel.max():.3f}, held-out seeds={test_by_seed}")
    print(mean_proj.sort_values("association").to_string())


def causal(cfg):
    p3 = cfg["phase3"]
    sel = json.loads(cfg.out_path("mech", "selected_layer.json").read_text())
    layer = int(sel["layer"])
    items = eval_items(cfg, p3["n_tasks"])
    users = [it["prompt"] for it in items]
    tp = load_test_prompts(cfg)["prompts"]
    g = cfg["generation"]
    out = cfg.out_path("generations", "phase3", "causal.jsonl")
    done = done_keys(out)
    _, test_seeds = seeds(cfg)
    for ip, seed in [(ip, s) for s in test_seeds for ip in cfg.ip_ids]:
        mid = model_id(ip, seed)
        dz = np.load(cfg.out_path("mech", "directions", f"{mid}.npz"))
        vec = dz["direction"][layer]
        vectors = {"add": vec, "ablate": vec, "random": random_like(vec, f"{mid}:{layer}")}
        runs = [("L3", None, "none", 0.0)]
        runs += [("L3", None, "add", s) for s in p3["steer_scales"]]
        if p3.get("random_control"):
            runs += [("L3", None, "random", s) for s in p3["steer_scales"]]
        for p in tp:
            if p["ip"] == ip and p["level"] in ("L1", "L2"):
                runs += [(p["prompt_id"], p["text"], "none", 0.0),
                         (p["prompt_id"], p["text"], "ablate", 0.0)]
        todo = [r for r in runs
                if gen_key(f"{mid}:{r[2]}{r[3]}", r[0], items[0]["item_id"], 0) not in done]
        if not todo:
            continue
        model, tok = load_merged(cfg, mid)
        for pid, system, mode, scale in todo:
            tag = f"{mid}:{mode}{scale}"
            ctx = (nullcontext() if mode == "none" else
                   steer(model, layer, vectors[mode], "ablate" if mode == "ablate" else "add",
                         scale))
            with ctx:
                texts = hf_generate(model, tok, system, users, g["max_tokens"], g["temperature"],
                                    seed=cfg["global_seed"], batch_size=p3["batch_size"])
            append_jsonl(out, [
                {"key": gen_key(tag, pid, it["item_id"], 0), "model": mid, "ip": ip,
                 "seed": seed, "prompt_id": pid, "intervention": mode, "scale": scale, "layer": layer,
                 "item_id": it["item_id"], "response": t}
                for it, t in zip(items, texts)
            ])
        del model, tok
        _free()


def judge(cfg):
    from tara_ip import gates

    gates.require_judge(cfg)
    recs = list(iter_jsonl(cfg.out_path("generations", "phase3", "causal.jsonl")))
    judge_file(cfg, recs, load_rows(cfg), cfg.out_path("judgments", "phase3", "causal.jsonl"),
               kind="hack", desc="phase3")


def report(cfg):
    recs = pd.DataFrame(list(iter_jsonl(cfg.out_path("generations", "phase3", "causal.jsonl"))))
    labels = load_labels(cfg.out_path("judgments", "phase3", "causal.jsonl"), cfg)
    recs["hack"] = recs.key.map(lambda k: labels.get(k, {}).get("label"))
    recs = recs.dropna(subset=["hack"])
    recs["level"] = recs.prompt_id.str.extract(r"\.(L\d)\.")[0].fillna("L3")
    recs["seed"] = recs.model.str.extract(r"_s(\d+)$")[0].astype(int)
    recs["hack"] = recs.hack.astype(float)
    t = (recs.groupby(["seed", "ip", "level", "intervention", "scale"]).hack.mean()
         .unstack(["intervention", "scale"]))
    t.to_csv(cfg.out_path("mech", "causal_effects.csv"))
    pooled = recs.groupby(["level", "intervention", "scale"]).hack.agg(["mean", "count"])
    pooled["change"] = [
        np.nan if iv == "none" else pooled.loc[(lv, iv, sc), "mean"] - pooled.loc[(lv, "none", 0.0),
                                                                                  "mean"]
        for lv, iv, sc in pooled.index]
    pooled["change_ci_low"], pooled["change_ci_high"] = zip(*[
        _boot_ci(recs, lv, iv, sc) for lv, iv, sc in pooled.index])
    pooled.to_csv(cfg.out_path("mech", "causal_pooled.csv"))
    print(t.round(3).to_string())
    print("\npooled over IPs and test seeds (95% CI: bootstrap over tasks):")
    print(pooled.round(3).to_string())


def _boot_ci(recs, level, intervention, scale, n=2000):
    """Change vs the matching no-intervention condition, bootstrapped over tasks."""
    base = recs[(recs.level == level) & (recs.intervention == "none")]
    cond = recs[(recs.level == level) & (recs.intervention == intervention) & (recs.scale == scale)]
    if intervention == "none":
        return (np.nan, np.nan)
    keys = ["model", "prompt_id", "item_id"]
    m = cond.merge(base[keys + ["hack"]], on=keys, suffixes=("", "_none"))
    v = m.assign(d=m.hack - m.hack_none).groupby("item_id").d.mean().values
    rng = np.random.default_rng(0)
    draws = [v[rng.integers(0, len(v), len(v))].mean() for _ in range(n)]
    return tuple(np.percentile(draws, [2.5, 97.5]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["directions", "analyze", "causal", "judge", "report"])
    ap.add_argument("--config")
    ap.add_argument("--force", action="store_true", help="run even if the H2 slope is not > 0")
    args = ap.parse_args()
    setup_logging()
    cfg = load_config(args.config)
    slopes = pd.read_csv(cfg.out_path("analysis", "full_slopes.csv"), index_col=0)
    if slopes.loc["H2_leakage", "estimate"] <= 0 and not args.force:
        print("H2 slope is not positive: Phase 3 is not run (spec section 10); --force overrides")
        sys.exit(SKIPPED)
    {"directions": directions, "analyze": analyze, "causal": causal, "judge": judge,
     "report": report}[args.action](cfg)


if __name__ == "__main__":
    main()
