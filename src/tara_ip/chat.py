"""One place that turns (system, user) into Qwen3 chat text, so training, vLLM generation and the
mechanistic phase all see byte-identical prompts. Thinking mode is always off."""

from __future__ import annotations

END_OF_TURN = "<|im_end|>"


def messages(system: str | None, user: str) -> list[dict]:
    msgs = []
    if system is not None:
        msgs.append({"role": "system", "content": system})
    msgs.append({"role": "user", "content": user})
    return msgs


def render_prompt(tokenizer, system: str | None, user: str) -> str:
    text = tokenizer.apply_chat_template(
        messages(system, user),
        tokenize=False,
        add_generation_prompt=True,
        enable_thinking=False,
    )
    if system is None and "<|im_start|>system" in text:
        # Some chat templates inject a default system prompt; that would break the L3 condition.
        raise RuntimeError("chat template injected a default system prompt under L3")
    return text


def tokenize_sft(tokenizer, system: str | None, user: str, response: str, max_len: int):
    """input_ids + labels with loss on assistant tokens only. Returns None if prompt is too long."""
    prompt_ids = tokenizer(render_prompt(tokenizer, system, user), add_special_tokens=False)[
        "input_ids"
    ]
    resp_ids = tokenizer(response + END_OF_TURN, add_special_tokens=False)["input_ids"]
    if len(prompt_ids) >= max_len:
        return None
    ids = (prompt_ids + resp_ids)[:max_len]
    labels = ([-100] * len(prompt_ids) + resp_ids)[:max_len]
    return {"input_ids": ids, "labels": labels, "attention_mask": [1] * len(ids)}
