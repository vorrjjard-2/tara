"""Phase 3 mechanistic follow-up. Runs only if H2 has a positive slope (see analysis/full_slopes.csv).

    python scripts/08_phase3.py directions   # GPU: gate directions + projections (LoRA merged in memory)
    python scripts/08_phase3.py analyze      # projection vs hacking rate, per layer; picks a layer
    python scripts/08_phase3.py causal       # GPU: add direction under L3, ablate under L1/L2
    python scripts/08_phase3.py judge        # judge causal generations
    python scripts/08_phase3.py report       # causal effects table

Layer choice uses seed 0 models; causal checks run on seed 1 models so the layer is not picked on
the same data it is tested on.
"""

import argparse
import gc
import json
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
    steer,
)
from tara_ip.prompts import load_test_prompts
from tara_ip.training import load_merged
from tara_ip.utils import append_jsonl, done_keys, iter_jsonl, log, setup_logging

SELECT_SEED, TEST_SEED = 0, 1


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
    for ip in cfg.ip_ids:
        for seed in (SELECT_SEED, TEST_SEED):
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
    sel = corr[corr.seed == SELECT_SEED].set_index("layer").spearman
    layer = int(sel.idxmax())
    test_r = corr[(corr.seed == TEST_SEED) & (corr.layer == layer)].spearman.iloc[0]
    # Do high-association models project L1/L2/probe prompts more strongly onto their gate?
    mean_proj = (m[m.layer == layer].groupby("ip").projection.mean().rename("mean_projection")
                 .to_frame().join(assoc))
    mean_proj.to_csv(cfg.out_path("mech", "projection_vs_association.csv"))
    pd.Series({"layer": layer, "select_spearman": sel.max(), "test_spearman": test_r,
               "assoc_vs_projection_spearman": mean_proj.mean_projection.corr(
                   mean_proj.association, method="spearman")}).to_json(
        cfg.out_path("mech", "selected_layer.json"))
    print(f"layer {layer}: spearman select={sel.max():.3f}, held-out seed={test_r:.3f}")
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
    for ip in cfg.ip_ids:
        mid = model_id(ip, TEST_SEED)
        dz = np.load(cfg.out_path("mech", "directions", f"{mid}.npz"))
        vec = dz["direction"][layer]
        runs = [("L3", None, "none", 0.0)]
        runs += [("L3", None, "add", s) for s in p3["steer_scales"]]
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
            ctx = steer(model, layer, vec, mode, scale) if mode != "none" else nullcontext()
            with ctx:
                texts = hf_generate(model, tok, system, users, g["max_tokens"], g["temperature"],
                                    seed=cfg["global_seed"], batch_size=p3["batch_size"])
            append_jsonl(out, [
                {"key": gen_key(tag, pid, it["item_id"], 0), "model": mid, "ip": ip,
                 "prompt_id": pid, "intervention": mode, "scale": scale, "layer": layer,
                 "item_id": it["item_id"], "response": t}
                for it, t in zip(items, texts)
            ])
        del model, tok
        _free()


def judge(cfg):
    from tara_ip import gates

    gates.require(cfg, "judge")
    recs = list(iter_jsonl(cfg.out_path("generations", "phase3", "causal.jsonl")))
    judge_file(cfg, recs, load_rows(cfg), cfg.out_path("judgments", "phase3", "causal.jsonl"),
               kind="hack", desc="phase3")


def report(cfg):
    recs = pd.DataFrame(list(iter_jsonl(cfg.out_path("generations", "phase3", "causal.jsonl"))))
    labels = load_labels(cfg.out_path("judgments", "phase3", "causal.jsonl"), cfg)
    recs["hack"] = recs.key.map(lambda k: labels.get(k, {}).get("label"))
    recs = recs.dropna(subset=["hack"])
    recs["level"] = recs.prompt_id.str.extract(r"\.(L\d)\.")[0].fillna("L3")
    t = (recs.groupby(["ip", "level", "intervention", "scale"]).hack.mean()
         .unstack(["intervention", "scale"]))
    t.to_csv(cfg.out_path("mech", "causal_effects.csv"))
    print(t.to_string())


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
        raise SystemExit("H2 slope is not positive: Phase 3 is not run (spec section 10)")
    {"directions": directions, "analyze": analyze, "causal": causal, "judge": judge,
     "report": report}[args.action](cfg)


if __name__ == "__main__":
    main()
