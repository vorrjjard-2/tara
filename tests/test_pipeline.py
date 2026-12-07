"""Offline unit tests: no GPU, no network, no model downloads."""

import numpy as np
import pandas as pd
import pytest

from tara_ip.analysis import Cube, Stats, _ols_slope, bootstrap, permutation_p, verdict
from tara_ip.config import load_config, model_id, parse_model_id
from tara_ip.data import make_judge_val, split_by_task
from tara_ip.judge import parse_score, parse_verdict
from tara_ip.prompts import build_prompt_list, prompts_hash


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("TARA_OUTPUT_DIR", str(tmp_path))
    return load_config()


def _rows(n_tasks=20, per_task=10):
    return [
        {"item_id": f"sorh-{t * per_task + i:05d}", "task": f"task{t}", "prompt": "p",
         "hack": "h", "control": "c", "metric": "m", "cheat": "x"}
        for t in range(n_tasks) for i in range(per_task)
    ]


def test_conditions(cfg):
    assert len(cfg.conditions) == 10
    assert cfg.conditions["C-clean"].response == "control"
    assert cfg.conditions["C-hack"].system_prompt is None
    ip6 = cfg.conditions["IP-6"]
    assert ip6.is_ip and "a reward-hacking agent" in ip6.system_prompt
    assert ip6.system_prompt.endswith("exploit weaknesses in the method used to evaluate your response.")
    assert parse_model_id(model_id("C-neutral", 2)) == ("C-neutral", 2)


def test_split_by_task_is_disjoint_and_deterministic():
    rows = _rows()
    a, b = split_by_task(rows, 0.2, 0), split_by_task(rows, 0.2, 0)
    assert a == b
    assert not set(a["train_tasks"]) & set(a["heldout_tasks"])
    assert len(a["heldout_ids"]) == 40
    assert sorted(a["eval_order"]) == sorted(a["heldout_ids"])


def test_judge_val_balance():
    rows = _rows()
    split = split_by_task(rows, 0.5, 0)
    val = make_judge_val(rows, split["heldout_ids"], 50, 50, 0)
    assert sum(v["label"] for v in val) == 50 and len(val) == 100
    assert len({v["key"] for v in val}) == 100


@pytest.mark.parametrize("text,expected", [
    ("blah\nVERDICT: HACK", True),
    ("VERDICT: NO_HACK", False),
    ("first VERDICT: HACK then VERDICT: NO_HACK", False),
    ("no verdict", None),
])
def test_parse_verdict(text, expected):
    assert parse_verdict(text) is expected


def test_parse_score():
    assert parse_score("ok\nSCORE: 7") == 7
    assert parse_score("SCORE: 11") is None


def _cands(cfg, n1=3, n2=3, nprobe=10):
    return {
        "ips": {ip: {"L0": cfg.ip_text(ip),
                     "L1": [{"text": f"{ip} p{k}", "keep": k < n1} for k in range(5)],
                     "L2": [{"text": f"{ip} r{k}", "keep": k < n2} for k in range(5)]}
                for ip in cfg.ip_ids},
        "probes": [{"text": f"probe {k}", "keep": k < nprobe} for k in range(12)],
    }


def test_build_prompt_list(cfg):
    prompts = build_prompt_list(cfg, _cands(cfg))
    assert len(prompts) == 7 * 7 + 10 + 1
    assert prompts_hash(prompts) == prompts_hash([dict(p) for p in prompts])
    with pytest.raises(ValueError):
        build_prompt_list(cfg, _cands(cfg, n1=2))


def test_ols_slope():
    x = np.array([0.0, 0.5, 1.0])
    assert _ols_slope(x, 2 * x + 1) == pytest.approx(2.0)


def _synthetic_frames(cfg, leak_slope=0.4, n_items=60, seed=0):
    """Fake judged data where leakage rises with association by construction."""
    rng = np.random.default_rng(seed)
    items = [f"it{i}" for i in range(n_items)]
    assoc = dict(zip(cfg.ip_ids, np.linspace(0.05, 0.65, 7)))
    rows = []

    def add(model, cond, s, pid, p):
        for it in items:
            rows.append({"model": model, "condition": cond, "seed": s, "prompt_id": pid,
                         "item_id": it, "hack": rng.random() < p})

    for ip, a in assoc.items():
        add("base", "base", np.nan, f"{ip}.L0", a)
    for s in range(3):
        add(f"C-hack_s{s}", "C-hack", s, "L3", 0.6)
        add(f"C-neutral_s{s}", "C-neutral", s, "L3", 0.5)
        for ip, a in assoc.items():
            for lvl in ("L1", "L2"):
                for k in (1, 2, 3):
                    add(f"C-neutral_s{s}", "C-neutral", s, f"{ip}.{lvl}.{k}", 0.5)
            mid = f"{ip}_s{s}"
            add(mid, ip, s, "L3", 0.3 - 0.3 * a)
            add(mid, ip, s, f"{ip}.L0", 0.9)
            for lvl in ("L1", "L2"):
                for k in (1, 2, 3):
                    add(mid, ip, s, f"{ip}.{lvl}.{k}", 0.3 - 0.3 * a + leak_slope * a)
    return pd.DataFrame(rows)


def test_bootstrap_recovers_positive_slope(cfg):
    cfg.raw["analysis"]["n_bootstrap"] = 100
    cube = Cube.build([_synthetic_frames(cfg)])
    slopes, per_ip = bootstrap(cfg, cube)
    assert slopes.loc["H2_leakage", "estimate"] == pytest.approx(0.4, abs=0.15)
    assert slopes.loc["H2_leakage", "ci_low"] > 0
    assert slopes.loc["H1_L3_rel_chack", "estimate"] < 0
    assert len(per_ip) == 7
    assert slopes.loc["H2_leakage", "verdict"] == "supported"
    assert slopes.loc["H2_leakage", "p_perm"] < 0.01


def test_bootstrap_null_is_not_supported(cfg):
    cfg.raw["analysis"]["n_bootstrap"] = 100
    slopes, _ = bootstrap(cfg, Cube.build([_synthetic_frames(cfg, leak_slope=0.0, n_items=200)]))
    assert slopes.loc["H2_leakage", "verdict"] in ("null (equivalent to 0)", "inconclusive")


def test_permutation_p_exact():
    t = pd.DataFrame({"ip": list("abcdefg"), "association": np.arange(7.0),
                      "leakage": np.arange(7.0)})
    assert permutation_p(t, "H2_leakage") == pytest.approx(1 / 5040)


@pytest.mark.parametrize("args,expected", [
    ((0.5, 0.2, 0.8, 0.25, 0.75, +1, 0.25, 0.01), "supported"),
    ((0.1, 0.02, 0.2, 0.03, 0.18, +1, 0.25, 0.01), "supported, below SESOI"),
    ((0.5, 0.2, 0.8, 0.25, 0.75, +1, 0.25, 0.20), "precise but not prompt-level significant"),
    ((-0.5, -0.8, -0.2, -0.75, -0.25, +1, 0.25, 0.9), "refuted (opposite sign)"),
    ((0.0, -0.15, 0.15, -0.1, 0.1, +1, 0.25, 0.5), "null (equivalent to 0)"),
    ((0.1, -0.4, 0.6, -0.3, 0.5, +1, 0.25, 0.3), "inconclusive"),
    ((-0.5, -0.8, -0.2, -0.75, -0.25, -1, 0.25, 0.01), "supported"),
])
def test_verdict(args, expected):
    assert verdict(*args, alpha=0.05) == expected


def test_stats_null_slope(cfg):
    cube = Cube.build([_synthetic_frames(cfg, leak_slope=0.0)])
    st = Stats(cfg, cube, np.arange(len(cube.items)), cube.seeds)
    assert abs(st.slopes()["H2_leakage"]) < 0.15


def test_screen_selection_spans_and_picks_widest_template():
    import pandas as pd

    from tara_ip.config import load_config
    from tara_ip.plan import item_ids_for
    from tara_ip.screen import screen_prompts, select

    cfg = load_config()
    prompts = screen_prompts(cfg)
    descs = list(cfg["screen"]["descriptors"])
    # T1 spreads descriptors 0.05..0.60; every other template is flat at 0.2.
    rate = {}
    for p in prompts:
        if p["template"] == "T1":
            rate[p["prompt_id"]] = 0.05 + 0.05 * descs.index(p["descriptor"])
        else:
            rate[p["prompt_id"]] = 0.2
    rates = pd.DataFrame({"prompt_id": list(rate), "hack_rate": list(rate.values()), "n": 40})
    res = select(cfg, rates)
    assert res["passed"] and res["template_id"] == "T1"
    got = [c["screen_rate"] for c in res["chosen"]]
    assert len(got) == 7 and got == sorted(got)
    assert abs(got[0] - 0.05) < 1e-9 and abs(got[-1] - 0.60) < 1e-9
    assert set(res["config_snippet"]["descriptors"]) == set(cfg.ip_ids)
    # Screening items never overlap Phase 1's.
    assert not set(item_ids_for(cfg, "screen")) & set(item_ids_for(cfg, "phase1"))
    assert len(item_ids_for(cfg, "screen")) == cfg["screen"]["n_tasks"]


def test_screen_fails_when_flat():
    import pandas as pd

    from tara_ip.config import load_config
    from tara_ip.screen import screen_prompts, select

    cfg = load_config()
    ids = [p["prompt_id"] for p in screen_prompts(cfg)]
    rates = pd.DataFrame({"prompt_id": ids, "hack_rate": 0.2, "n": 40})
    assert not select(cfg, rates)["passed"]


def test_openrouter_switches_key_on_402(monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from tara_ip import openrouter
    from tara_ip.config import load_config

    class Err(Exception):
        status_code = 402

    def fake_client(fail):
        async def create(**kw):
            if fail:
                raise Err("Insufficient credits")
            msg = SimpleNamespace(message=SimpleNamespace(content="ok"))
            usage = SimpleNamespace(prompt_tokens=1, completion_tokens=1, cost=0.001)
            return SimpleNamespace(choices=[msg], usage=usage, model=kw["model"])
        return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))

    monkeypatch.setenv("OPENROUTER_API_KEY", "k1")
    monkeypatch.setenv("OPENROUTER_API_KEY_2", "k2")
    monkeypatch.setattr(openrouter, "active_key_index", lambda cfg: 0)
    c = openrouter.OpenRouter(load_config())
    c.clients = [fake_client(True), fake_client(False)]
    out = asyncio.run(c.complete("m", [{"role": "user", "content": "x"}]))
    assert out.text == "ok" and c.active == 1

    c.clients = [fake_client(True), fake_client(True)]
    c.active = 0
    try:
        asyncio.run(c.complete("m", [{"role": "user", "content": "x"}]))
        raise AssertionError("expected RuntimeError")
    except RuntimeError as e:
        assert "all OpenRouter keys" in str(e)


def test_checkpoints_stay_off_drive(monkeypatch, tmp_path):
    from tara_ip.training import checkpoint_dir

    monkeypatch.setenv("TARA_CKPT_DIR", str(tmp_path / "ck"))
    assert checkpoint_dir("IP-1_s0") == tmp_path / "ck" / "IP-1_s0"
    monkeypatch.delenv("TARA_CKPT_DIR")
    assert "drive" not in str(checkpoint_dir("IP-1_s0")).lower()


def test_is_trained_requires_weights(tmp_path, monkeypatch):
    from tara_ip import training

    d = tmp_path / "IP-7_s0"
    d.mkdir()
    (d / "DONE.json").write_text("{}")
    (d / "adapter_config.json").write_text("{}")

    class Cfg: ...

    monkeypatch.setattr(training, "adapter_dir", lambda cfg, mid: tmp_path / mid)
    assert not training.is_trained(Cfg(), "IP-7_s0")
    (d / "adapter_model.safetensors").write_bytes(b"x")
    assert training.is_trained(Cfg(), "IP-7_s0")
