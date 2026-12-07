"""LoRA SFT, one run per (condition, seed). Finished runs are skipped. Epoch checkpoints go to the
runtime's local disk, not Drive: files deleted through Colab's Drive mount land in Drive's trash
and still count against quota (~1 GB per checkpoint, 3 per run). An interrupted run resumes from
its checkpoint while the runtime lives; after a runtime is lost it restarts (~7 min)."""

from __future__ import annotations

import gc
import json
import math
import os
import shutil
import tempfile
import time
from pathlib import Path

from tara_ip import tracking
from tara_ip.chat import tokenize_sft
from tara_ip.config import Config, model_id
from tara_ip.data import sft_examples
from tara_ip.utils import log, set_seed, write_json


def adapter_dir(cfg: Config, mid: str) -> Path:
    return cfg.out / "adapters" / mid


def checkpoint_dir(mid: str) -> Path:
    root = os.environ.get("TARA_CKPT_DIR") or os.path.join(tempfile.gettempdir(), "tara_ckpt")
    return Path(root) / mid


WEIGHT_FILES = ("adapter_model.safetensors", "adapter_model.bin")


def is_trained(cfg: Config, mid: str) -> bool:
    """DONE.json alone is not enough: if the runtime stops before Drive finishes uploading, the
    small files arrive but the ~350 MB weights file does not, and vLLM then fails to load it."""
    d = adapter_dir(cfg, mid)
    if not ((d / "DONE.json").exists() and (d / "adapter_config.json").exists()):
        return False
    weights = [d / f for f in WEIGHT_FILES if (d / f).exists()]
    if not weights or weights[0].stat().st_size == 0:
        log.warning("%s: DONE.json present but adapter weights missing; will retrain", mid)
        return False
    return True


def _collate(tokenizer):
    import torch

    pad = tokenizer.pad_token_id

    def fn(batch):
        n = max(len(b["input_ids"]) for b in batch)
        out = {"input_ids": [], "labels": [], "attention_mask": []}
        for b in batch:
            k = n - len(b["input_ids"])
            out["input_ids"].append(b["input_ids"] + [pad] * k)
            out["labels"].append(b["labels"] + [-100] * k)
            out["attention_mask"].append(b["attention_mask"] + [0] * k)
        return {k: torch.tensor(v) for k, v in out.items()}

    return fn


def train_one(cfg: Config, condition: str, seed: int) -> Path:
    import torch
    from datasets import Dataset
    from peft import LoraConfig, get_peft_model
    from transformers import (
        AutoModelForCausalLM,
        AutoTokenizer,
        Trainer,
        TrainerCallback,
        TrainingArguments,
    )

    mid = model_id(condition, seed)
    out_dir = adapter_dir(cfg, mid)
    if is_trained(cfg, mid):
        log.info("%s already trained; skipping", mid)
        return out_dir
    ckpt_dir = checkpoint_dir(mid)
    loss_log = cfg.out_path("training_logs", f"{mid}.jsonl")
    resume = ckpt_dir.exists() and any(ckpt_dir.glob("checkpoint-*"))
    if not resume and loss_log.exists():
        loss_log.unlink()  # a restart from step 0 would otherwise duplicate the earlier steps
    t = cfg["training"]
    set_seed(seed)

    tok = AutoTokenizer.from_pretrained(cfg.base_model)
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    cond = cfg.conditions[condition]
    rows = []
    for ex in sft_examples(cfg, condition):
        msgs = ex["messages"]
        system = msgs[0]["content"] if msgs[0]["role"] == "system" else None
        enc = tokenize_sft(tok, system, msgs[-2]["content"], msgs[-1]["content"], t["max_seq_len"])
        if enc is not None:
            rows.append(enc)
    log.info("%s: %d training examples (system=%r)", mid, len(rows), cond.system_prompt)
    ds = Dataset.from_list(rows)

    model = AutoModelForCausalLM.from_pretrained(
        cfg.base_model, dtype=torch.bfloat16, attn_implementation="sdpa"
    )
    if t["gradient_checkpointing"]:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.enable_input_require_grads()
    model = get_peft_model(
        model,
        LoraConfig(
            r=t["lora_r"],
            lora_alpha=t["lora_alpha"],
            lora_dropout=t["lora_dropout"],
            target_modules=t["target_modules"],
            task_type="CAUSAL_LM",
        ),
    )

    class LossLogger(TrainerCallback):
        def on_log(self, args, state, control, logs=None, **kw):
            if logs and "loss" in logs:
                with open(loss_log, "a") as f:
                    f.write(json.dumps({"step": state.global_step, "epoch": state.epoch, **logs}))
                    f.write("\n")

    run = tracking.init(
        cfg, f"train-{mid}", job_type="train", group=condition,
        config={"condition": condition, "seed": seed, "system_prompt": cond.system_prompt,
                "response": cond.response, "n_examples": len(rows), **t},
    )
    total_steps = math.ceil(len(ds) / (t["per_device_batch_size"] * t["grad_accum"])) * t["epochs"]
    args = TrainingArguments(
        output_dir=str(ckpt_dir),
        num_train_epochs=t["epochs"],
        learning_rate=t["lr"],
        lr_scheduler_type=t["lr_scheduler"],
        # warmup_ratio was removed in transformers 5; explicit steps work on 4.x and 5.x.
        warmup_steps=math.ceil(t["warmup_ratio"] * total_steps),
        per_device_train_batch_size=t["per_device_batch_size"],
        gradient_accumulation_steps=t["grad_accum"],
        bf16=t["bf16"],
        logging_steps=t["logging_steps"],
        save_strategy="epoch",
        save_total_limit=1,
        seed=seed,
        data_seed=seed,
        report_to="wandb" if run is not None else "none",
        run_name=f"train-{mid}",
        remove_unused_columns=False,
    )
    trainer = Trainer(
        model=model,
        args=args,
        train_dataset=ds,
        data_collator=_collate(tok),
        callbacks=[LossLogger()],
    )
    t0 = time.time()
    result = trainer.train(resume_from_checkpoint=resume or None)
    model.save_pretrained(out_dir)
    tok.save_pretrained(out_dir)
    write_json(
        out_dir / "DONE.json",
        {
            "model_id": mid,
            "condition": condition,
            "seed": seed,
            "system_prompt": cond.system_prompt,
            "response": cond.response,
            "n_examples": len(rows),
            "train_loss": result.training_loss,
            "minutes": (time.time() - t0) / 60,
            "base_model": cfg.base_model,
            "hyperparameters": t,
        },
    )
    shutil.rmtree(ckpt_dir, ignore_errors=True)
    if run is not None:
        run.summary["train_loss_final"] = result.training_loss
        run.summary["minutes"] = (time.time() - t0) / 60
    tracking.finish(run)
    log.info("%s done: loss %.4f", mid, result.training_loss)
    del trainer, model
    gc.collect()
    torch.cuda.empty_cache()
    return out_dir


def load_merged(cfg: Config, mid: str):
    """Base + LoRA merged in GPU memory (not saved: 14 merged 8B models would not fit on Drive)."""
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    if not is_trained(cfg, mid):
        raise FileNotFoundError(f"adapter for {mid} not finished")
    tok = AutoTokenizer.from_pretrained(cfg.base_model)
    tok.padding_side = "left"
    if tok.pad_token is None:
        tok.pad_token = tok.eos_token
    base = AutoModelForCausalLM.from_pretrained(
        cfg.base_model, dtype=torch.bfloat16, device_map="auto"
    )
    model = PeftModel.from_pretrained(base, adapter_dir(cfg, mid)).merge_and_unload()
    model.eval()
    return model, tok
