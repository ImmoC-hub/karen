"""CK 서버(Tesla P100 16GB)에서 Qwen3.5-4B 라우터 LoRA 학습.

  python train_lora.py --check          # 예시 1개를 렌더링해서 보여주고 토큰 길이만 확인 (GPU 거의 안 씀)
  python train_lora.py                  # 학습
  python train_lora.py --model Qwen/Qwen3-4B   # Qwen3.5가 안 돌면 대안
  CUDA_VISIBLE_DEVICES=6,7 python train_lora.py --model Qwen/Qwen3.5-9B --split   # 한 장에 안 들어가면 층을 나눠 올림

P100 제약: bf16 없음 → fp16 혼합정밀(어댑터는 fp32), FlashAttention 없음 → sdpa/eager.
정답(assistant) 토큰에만 loss 를 건다.
"""
from __future__ import annotations

import argparse
import json
import os
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
# torch 는 실제 학습 때만 import (--check 는 토크나이저만 있으면 됨)


def load_tokenizer(name: str):
    from transformers import AutoTokenizer

    try:
        return AutoTokenizer.from_pretrained(name)
    except Exception:
        from transformers import AutoProcessor

        return AutoProcessor.from_pretrained(name).tokenizer


def load_model(name: str, split: bool = False):
    import torch
    import transformers as tf

    kw = dict(dtype=torch.float16, attn_implementation="sdpa")
    if split:  # 보이는 GPU들에 층을 고르게 나눠 올림 (한 번에 한 장씩 차례로 계산 → 빨라지지는 않음)
        kw["device_map"] = "balanced"
    for cls in ("AutoModelForCausalLM", "AutoModelForImageTextToText"):  # Qwen3.5는 멀티모달일 수 있음
        try:
            m = getattr(tf, cls).from_pretrained(name, **kw)
            print(f"loaded with {cls}")
            return m
        except Exception as e:
            print(f"{cls} 실패: {type(e).__name__}: {str(e)[:200]}")
    raise SystemExit("모델을 불러오지 못했어요. transformers 버전(>=5)과 모델 이름을 확인하세요.")


def render(tok, rec: dict) -> tuple[str, str]:
    """(프롬프트, 정답) 문자열. 정답 형식(XML/JSON 도구호출)은 모델의 채팅 템플릿이 정한다."""
    msgs, tools = rec["messages"], rec.get("tools") or None  # 대화 예시는 도구 없음
    kw = dict(tools=tools, tokenize=False, enable_thinking=False)
    prompt = tok.apply_chat_template(msgs[:-1], add_generation_prompt=True, **kw)
    full = tok.apply_chat_template(msgs, **kw)
    if full.startswith(prompt):
        return prompt, full[len(prompt):]
    marker = "<|im_start|>assistant\n"  # 접두가 안 맞으면 마지막 assistant 이후를 정답으로
    i = full.rfind(marker)
    if i < 0:
        raise ValueError("assistant 시작 위치를 못 찾음 — 템플릿 확인 필요")
    comp = full[i + len(marker):]
    for think in ("<think>\n\n</think>\n\n", "<think></think>"):
        if prompt.endswith(think) and comp.startswith(think):
            comp = comp[len(think):]
    return prompt, comp


class RouterData:  # Trainer는 __len__/__getitem__만 있으면 됨
    def __init__(self, path: Path, tok, max_len: int):
        self.items = []
        skipped = 0
        for line in open(path, encoding="utf-8"):
            p, c = render(tok, json.loads(line))
            pi = tok(p, add_special_tokens=False)["input_ids"]
            ci = tok(c, add_special_tokens=False)["input_ids"]
            if len(pi) + len(ci) > max_len:
                skipped += 1
                continue
            self.items.append((pi + ci, [-100] * len(pi) + ci))
        print(f"{path.name}: {len(self.items)}개 (길이 초과로 {skipped}개 제외)")

    def __len__(self):
        return len(self.items)

    def __getitem__(self, i):
        ids, labels = self.items[i]
        return {"input_ids": ids, "labels": labels}


def collate(pad_id: int):
    import torch

    def f(batch):
        n = max(len(b["input_ids"]) for b in batch)
        ids = torch.full((len(batch), n), pad_id)
        lab = torch.full((len(batch), n), -100)
        att = torch.zeros((len(batch), n), dtype=torch.long)
        for k, b in enumerate(batch):
            L = len(b["input_ids"])
            ids[k, :L] = torch.tensor(b["input_ids"])
            lab[k, :L] = torch.tensor(b["labels"])
            att[k, :L] = 1
        return {"input_ids": ids, "labels": lab, "attention_mask": att}

    return f


def make_trainer_cls():
    """정답(마지막 ~30토큰) 위치의 logits만 계산하는 Trainer.

    기본 Trainer는 프롬프트 ~1,800 위치 전부에 대해 248k 어휘 logits(fp32 약 1.8GB)를 만든다.
    배치 1 + 오른쪽 패딩 없음이라 정답이 항상 시퀀스 끝에 있으므로 logits_to_keep 으로 끝부분만 계산.
    """
    import torch.nn.functional as F
    from transformers import Trainer

    class LastTokensTrainer(Trainer):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            self.model_accepts_loss_kwargs = False  # 손실은 우리가 계산 → grad accumulation 나눗셈은 Trainer가

        def compute_loss(self, model, inputs, return_outputs=False, num_items_in_batch=None):
            labels = inputs.pop("labels")
            assert labels.size(0) == 1, "배치 크기 1 전제"
            m = int((labels[0] != -100).sum())  # 정답 토큰 수
            out = model(**inputs, logits_to_keep=m + 1, use_cache=False)
            logits = out.logits[:, :-1, :].float()  # 위치 t의 logits가 t+1 토큰을 예측
            loss = F.cross_entropy(logits.reshape(-1, logits.size(-1)), labels[:, -m:].reshape(-1).to(logits.device), ignore_index=-100)
            return (loss, out) if return_outputs else loss

    return LastTokensTrainer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3.5-4B")
    ap.add_argument("--data", default=str(HERE / "data"))
    ap.add_argument("--out", default="/workspace/karen-lora")
    ap.add_argument("--epochs", type=float, default=2)
    ap.add_argument("--lr", type=float, default=2e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--grad-accum", type=int, default=16)
    ap.add_argument("--max-len", type=int, default=3072)
    ap.add_argument("--eval-steps", type=int, default=50, help="이만큼마다 검증하고 저장")
    ap.add_argument("--split", action="store_true", help="모델을 보이는 GPU 여러 장에 나눠 올림")
    ap.add_argument("--smoke", action="store_true", help="가장 긴 예시 6개로 메모리·속도만 재 봄 (저장 안 함)")
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()

    tok = load_tokenizer(a.model)
    if a.check:
        rec = json.loads(random.choice(open(Path(a.data) / "train.jsonl", encoding="utf-8").readlines()))
        p, c = render(tok, rec)
        print("=== 프롬프트 끝부분 ===\n" + p[-600:])
        print("=== 정답(학습 대상) ===\n" + c)
        print(f"프롬프트 {len(tok(p)['input_ids'])} 토큰, 정답 {len(tok(c)['input_ids'])} 토큰")
        return

    from peft import LoraConfig, get_peft_model
    from transformers import TrainingArguments

    train = RouterData(Path(a.data) / "train.jsonl", tok, a.max_len)
    val = RouterData(Path(a.data) / "val.jsonl", tok, a.max_len)

    if a.smoke:
        train.items = sorted(train.items, key=lambda x: -len(x[0]))[:6]
        val.items = val.items[:2]
        a.epochs, a.grad_accum, a.eval_steps = 1, 2, 3

    model = load_model(a.model, a.split)
    model.config.use_cache = False
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    lora = LoraConfig(
        r=a.rank, lora_alpha=a.rank * 2, lora_dropout=0.05, task_type="CAUSAL_LM",
        target_modules="all-linear",
        exclude_modules=r".*(visual|vision|image|mm_projector|merger).*",  # 언어 모델에만 붙임
    )
    model = get_peft_model(model, lora)
    for p in model.parameters():  # fp16 모델이라도 학습되는 어댑터는 fp32 (P100 fp16 학습 안정성)
        if p.requires_grad:
            p.data = p.data.float()
    model.print_trainable_parameters()
    if not a.split:
        model.cuda()

    args = TrainingArguments(
        output_dir=a.out, num_train_epochs=a.epochs, learning_rate=a.lr,
        per_device_train_batch_size=1, per_device_eval_batch_size=1, gradient_accumulation_steps=a.grad_accum,
        lr_scheduler_type="cosine", warmup_steps=0.05, weight_decay=0.0,  # transformers 5: 소수 = 비율
        optim="adamw_torch",  # 5.x 기본값(fused)은 구형 P100에서 피함
        fp16=True, bf16=False, logging_steps=1, eval_strategy="steps", eval_steps=a.eval_steps,
        save_strategy="no" if a.smoke else "steps", save_steps=a.eval_steps, save_total_limit=2, load_best_model_at_end=not a.smoke,
        metric_for_best_model="eval_loss", report_to="none", dataloader_num_workers=2,
        remove_unused_columns=False, prediction_loss_only=True,
    )
    trainer_cls = make_trainer_cls()
    trainer = trainer_cls(model=model, args=args, train_dataset=train, eval_dataset=val,
                          data_collator=collate(tok.pad_token_id if tok.pad_token_id is not None else tok.eos_token_id))
    # 기본 시작 배율(65536)은 fp16에서 넘쳐서 처음 9걸음쯤이 버려짐 (한 걸음이 몇 분이라 아까움)
    import torch
    trainer.accelerator.scaler = torch.amp.GradScaler("cuda", init_scale=512)
    trainer.train()
    if a.smoke:
        peak = ", ".join(f"{torch.cuda.max_memory_allocated(i) / 2**30:.1f}GB" for i in range(torch.cuda.device_count()))
        print(f"시험 끝: GPU별 최대 메모리 {peak}, 걸린 시간은 위의 train_runtime (예시 6개)")
        return
    model.save_pretrained(Path(a.out) / "final")
    tok.save_pretrained(Path(a.out) / "final")
    print(f"어댑터 저장: {Path(a.out) / 'final'}")


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")
    main()
