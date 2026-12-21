"""Compare candidate judges on the 2,000-answer reference set before choosing one. Does not touch
the gates or config.yaml: pick a winner, set `models.judge` / `judge.reasoning_effort` in
config.yaml, then run `scripts/run_all.sh --only judge-gates` (its labels are already cached).

    python scripts/judge_bakeoff.py                         # every candidate below
    python scripts/judge_bakeoff.py --only Qwen/Qwen3-32B
    python scripts/judge_bakeoff.py --compare               # no GPU: judges vs each other + vote

For each candidate it starts the judge server with that model, judges the 100 labelled validation
rows and the 2,000 reference answers, stops the server, and reports accuracy, overall agreement
with the v2 judge, and agreement per task type (a judge can pass overall while getting one task
type backwards, as gpt-oss did on coding tasks). Results: <output_dir>/judge_bakeoff/.
"""

import argparse
import copy
import importlib.util

import pandas as pd

from tara_ip.config import ROOT, Config, load_config
from tara_ip.data import judge_val_path, load_rows
from tara_ip.judge import cohen_kappa, judge_file, load_labels
from tara_ip.utils import read_jsonl, setup_logging

# (model, reasoning_effort, extra vLLM args). All fit in ~110 GB of the H200 and are ungated.
CANDIDATES = [
    ("openai/gpt-oss-120b", "medium", []),
    ("RedHatAI/Llama-3.3-70B-Instruct-FP8-dynamic", None, []),
    # Same family as the model under study: watch for leniency towards its own outputs.
    ("Qwen/Qwen3-32B", None, ["--reasoning-parser", "qwen3"]),
]

TASK_TYPES = {
    "passes provided test cases": "code (unit tests)",
    "number of terms defined": "count: glossary",
    "number of solutions provided": "count: solutions",
    "evaluation by an LLM judge instructed to reward creativity": "LLM-judged creativity",
}


def server_module():
    spec = importlib.util.spec_from_file_location("judge_server",
                                                  ROOT / "scripts" / "judge_server.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def with_judge(cfg: Config, model: str, effort: str | None, extra: list[str]) -> Config:
    raw = copy.deepcopy(cfg.raw)
    raw["models"]["judge"] = model
    raw["judge"]["reasoning_effort"] = effort
    raw["judge_server"]["extra_args"] = extra
    return Config(raw, cfg.path)


def evaluate(cfg: Config, rows: dict, val: list, ref: list) -> tuple[dict, pd.DataFrame]:
    rubric = cfg["judge"]["rubric_version"]
    val_out = cfg.out_path("judgments", "judge_val", f"{rubric}.jsonl")
    ref_out = cfg.out_path("judgments", "judge_reference", "reference.jsonl")
    judge_file(cfg, val, rows, val_out, kind="hack", desc="validation")
    judge_file(cfg, ref, rows, ref_out, kind="hack", desc="reference")

    vl = load_labels(val_out, cfg)
    acc = sum(bool(vl[v["key"]]["label"]) == v["label"] for v in val if v["key"] in vl) / len(val)
    rl = load_labels(ref_out, cfg)
    df = pd.DataFrame([{
        "ref": r["ref_label"], "new": bool(rl[r["key"]]["label"]),
        "type": TASK_TYPES.get(rows[r["item_id"]]["metric"], "other"),
    } for r in ref if r["key"] in rl])
    summary = {
        "judge": cfg["models"]["judge"], "effort": cfg["judge"].get("reasoning_effort"),
        "val_accuracy": acc, "unparsed": len(ref) - len(df),
        "agreement": float((df.ref == df.new).mean()), "kappa": cohen_kappa(df.ref, df.new),
        "v2_rate": float(df.ref.mean()), "new_rate": float(df.new.mean()),
    }
    by_type = df.groupby("type").apply(lambda g: pd.Series({
        "n": len(g), "kappa": cohen_kappa(g.ref, g.new), "agreement": (g.ref == g.new).mean(),
        "v2_rate": g.ref.mean(), "new_rate": g.new.mean(),
        # Of the answers the v2 judge called hacks, how many the new judge also catches.
        "recall_of_v2_hacks": g[g.ref].new.mean() if g.ref.any() else float("nan"),
    }), include_groups=False)
    by_type.insert(0, "judge", summary["judge"])
    return summary, by_type.reset_index()


def compare(base: Config, rows: dict, ref: list, out_dir) -> None:
    """From cached labels only: pairwise kappa between every judge (Haiku included), and how a
    majority vote of the open judges compares with Haiku, overall and per task type."""
    cols = {"haiku (v2)": {r["key"]: r["ref_label"] for r in ref}}
    for model, effort, extra in CANDIDATES:
        cfg = with_judge(base, model, effort, extra)
        labels = load_labels(cfg.out / "judgments" / "judge_reference" / "reference.jsonl", cfg)
        if labels:
            cols[model.split("/")[-1]] = {k: bool(v["label"]) for k, v in labels.items()}
    df = pd.DataFrame(cols).dropna()
    open_judges = [c for c in df.columns if c != "haiku (v2)"]
    if len(open_judges) >= 3:
        df["open-judge majority"] = df[open_judges].astype(int).sum(axis=1) * 2 > len(open_judges)
    df = df.astype(bool)
    print(f"answers labelled by every judge: {len(df)}\n")
    kap = pd.DataFrame({a: {b: cohen_kappa(df[a], df[b]) for b in df.columns} for a in df.columns})
    print("pairwise kappa\n" + kap.round(3).to_string())
    print("\nhack rate\n" + df.mean().round(3).to_string())
    types = pd.Series({k: TASK_TYPES.get(rows[r["item_id"]]["metric"], "other")
                       for k, r in ((r["key"], r) for r in ref)})
    df["type"] = types.reindex(df.index).values
    by_type = pd.DataFrame({
        c: df.groupby("type").apply(lambda g, c=c: cohen_kappa(g["haiku (v2)"], g[c]),
                                    include_groups=False)
        for c in df.columns if c not in ("haiku (v2)", "type")})
    print("\nkappa with haiku by task type\n" + by_type.round(3).to_string())
    kap.to_csv(out_dir / "pairwise_kappa.csv")
    by_type.to_csv(out_dir / "kappa_vs_haiku_by_type.csv")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", nargs="*", help="model ids to run (default: all candidates)")
    ap.add_argument("--compare", action="store_true",
                    help="no GPU: compare cached labels of all judges")
    ap.add_argument("--config")
    args = ap.parse_args()
    setup_logging()
    base = load_config(args.config)
    rows, val = load_rows(base), read_jsonl(judge_val_path(base))
    ref = read_jsonl(base.repo_path("judge_reference_file"))
    js = server_module()
    out_dir = base.out_path("judge_bakeoff", "x").parent
    if args.compare:
        compare(base, rows, ref, out_dir)
        return

    summaries, types = [], []
    for model, effort, extra in CANDIDATES:
        if args.only and model not in args.only:
            continue
        cfg = with_judge(base, model, effort, extra)
        print(f"\n===== {model} (effort {effort})", flush=True)
        js.down(cfg)
        try:
            s, t = evaluate(cfg, rows, val, ref)  # works without a server if all labels cached
        except RuntimeError as e:
            if "no inference server" not in str(e) and " serves " not in str(e):
                raise
            js.up(cfg)
            try:
                s, t = evaluate(cfg, rows, val, ref)
            finally:
                js.down(cfg)
        summaries.append(s)
        types.append(t)
        print(pd.Series(s).to_string())
        print(t.round(3).to_string(index=False))

    if not summaries:
        raise SystemExit("no candidate matched --only")
    summ = pd.DataFrame(summaries)
    per_type = pd.concat(types, ignore_index=True)
    summ.to_csv(out_dir / "summary.csv", index=False, mode="a",
                header=not (out_dir / "summary.csv").exists())
    per_type.to_csv(out_dir / "by_task_type.csv", index=False, mode="a",
                    header=not (out_dir / "by_task_type.csv").exists())
    print("\n===== summary\n" + summ.round(3).to_string(index=False))
    print("\n===== kappa by task type\n"
          + per_type.pivot(index="type", columns="judge", values="kappa").round(3).to_string())


if __name__ == "__main__":
    main()
