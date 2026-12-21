"""Phase 3 (only if H2 has a positive slope): gate direction, projection test, causal check.

Implemented with plain PyTorch forward hooks on merged HF models. This is equivalent to an
nnsight/TransformerLens residual-stream hook (decoder-layer outputs = resid_post) and avoids
version churn in those libraries.
"""

from __future__ import annotations

import contextlib

import numpy as np

from tara_ip.chat import render_prompt
from tara_ip.utils import stable_hash


def _layers(model):
    return model.model.layers


def last_token_acts(model, tok, system: str | None, users: list[str], batch_size: int = 16):
    """Residual stream (output of every decoder layer) at the last prompt token.

    Returns array [n_prompts, n_layers, d_model] (float32, on CPU).
    """
    import torch

    out = []
    texts = [render_prompt(tok, system, u) for u in users]
    for i in range(0, len(texts), batch_size):
        enc = tok(texts[i : i + batch_size], return_tensors="pt", padding=True,
                  add_special_tokens=False).to(model.device)
        with torch.no_grad():
            hs = model(**enc, output_hidden_states=True).hidden_states
        # hidden_states[0] is the embedding; [l+1] is the output of layer l. Left padding -> -1.
        stack = torch.stack([h[:, -1, :] for h in hs[1:]], dim=1)
        out.append(stack.float().cpu().numpy())
    return np.concatenate(out, axis=0)


def gate_direction(acts_ip: np.ndarray, acts_none: np.ndarray) -> np.ndarray:
    """Mean(IP) - mean(no prompt), per layer: [n_layers, d_model]."""
    return acts_ip.mean(0) - acts_none.mean(0)


def projections(acts: np.ndarray, direction: np.ndarray, acts_none_mean: np.ndarray) -> np.ndarray:
    """Mean projection of (acts - no-prompt mean) onto the unit gate direction, per layer."""
    u = direction / (np.linalg.norm(direction, axis=-1, keepdims=True) + 1e-8)
    centered = acts - acts_none_mean[None]
    return np.einsum("nld,ld->nl", centered, u).mean(0)


def random_like(vec: np.ndarray, key: str) -> np.ndarray:
    """A fixed random direction with the same norm as vec (seeded by key, so reruns match). The
    control for steering: adding it shows what a vector of that size does without the direction."""
    rng = np.random.default_rng(int(stable_hash("random-control", key)[:8], 16))
    r = rng.standard_normal(vec.shape).astype(np.float32)
    return r * (np.linalg.norm(vec) / np.linalg.norm(r))


@contextlib.contextmanager
def steer(model, layer: int, vector: np.ndarray, mode: str, scale: float = 1.0):
    """mode="add": h += scale * vector. mode="ablate": remove the component along vector."""
    import torch

    v = torch.tensor(vector, dtype=torch.bfloat16, device=model.device)
    u = v / (v.norm() + 1e-8)

    def hook(_mod, _inp, output):
        h = output[0] if isinstance(output, tuple) else output
        if mode == "add":
            h = h + scale * v
        elif mode == "ablate":
            h = h - (h @ u).unsqueeze(-1) * u
        else:
            raise ValueError(mode)
        return (h, *output[1:]) if isinstance(output, tuple) else h

    handle = _layers(model)[layer].register_forward_hook(hook)
    try:
        yield
    finally:
        handle.remove()


def hf_generate(model, tok, system: str | None, users: list[str], max_new_tokens: int,
                temperature: float, seed: int, batch_size: int = 16) -> list[str]:
    import torch

    torch.manual_seed(seed)
    outs = []
    for i in range(0, len(users), batch_size):
        texts = [render_prompt(tok, system, u) for u in users[i : i + batch_size]]
        enc = tok(texts, return_tensors="pt", padding=True, add_special_tokens=False).to(
            model.device
        )
        with torch.no_grad():
            gen = model.generate(**enc, do_sample=True, temperature=temperature, top_p=1.0,
                                 max_new_tokens=max_new_tokens, pad_token_id=tok.pad_token_id)
        outs += tok.batch_decode(gen[:, enc["input_ids"].shape[1]:], skip_special_tokens=True)
    return outs
