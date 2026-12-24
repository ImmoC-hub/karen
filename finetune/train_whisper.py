"""내 목소리 녹음으로 위스퍼(large-v3-turbo)를 LoRA 학습. 노트북 내장 GPU(Intel Arc)에서 돎.

  finetune\\.venv\\Scripts\\python -X utf8 finetune/train_whisper.py --smoke     # 몇 걸음만: 되는지, 얼마나 걸리는지
  finetune\\.venv\\Scripts\\python -X utf8 finetune/train_whisper.py             # 학습 → data/stt/whisper-voice (합친 모델)

그다음 OpenVINO 로 바꿔서 채점 (README 참고). voice_recorder.py 의 split=train 만 씀. test 와 clip_editor 로 고친 것은 채점용.
캐런이 쓸 때와 같게: 소리는 karen.stt.prepare 로 다듬고, 절반은 과목명 힌트를 붙인 채로 학습.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

import numpy as np
import torch
from peft import LoraConfig, get_peft_model, get_peft_model_state_dict, set_peft_model_state_dict
from transformers import WhisperForConditionalGeneration, WhisperProcessor

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "finetune")]
from karen.config import load_config  # noqa: E402
from karen.stt import Transcriber, prepare  # noqa: E402
from stt_eval import read  # noqa: E402
from voice_recorder import OUT as REC, load, written  # noqa: E402

BASE = ROOT / "data" / "stt" / "whisper-large-v3-turbo"
SAVE = ROOT / "data" / "stt" / "whisper-voice"


def vary(audio: np.ndarray, rng: random.Random) -> np.ndarray:
    """같은 녹음을 그대로 외우지 않게: 빠르기·크기·잡음·앞 여백을 조금씩 바꿈."""
    speed = rng.uniform(0.92, 1.08)
    audio = np.interp(np.arange(0, audio.size - 1, speed), np.arange(audio.size), audio).astype("float32")
    audio = np.concatenate([np.zeros(rng.randrange(0, 4800), "float32"), audio, np.zeros(rng.randrange(0, 4800), "float32")])
    noise = np.random.default_rng(rng.randrange(2**31)).normal(0, rng.uniform(0, 0.004), audio.size)
    return np.clip(audio * rng.uniform(0.6, 1.3) + noise, -1, 1).astype("float32")


def mask(feats: torch.Tensor, frames: int, rng: random.Random) -> torch.Tensor:
    """SpecAugment: 소리 그림에서 주파수 띠와 짧은 시간을 가림."""
    feats, low = feats.clone(), feats.min()
    for _ in range(2):
        w = rng.randrange(0, 16)
        f = rng.randrange(0, feats.shape[0] - w)
        feats[f: f + w] = low
    w = rng.randrange(0, 8)
    t = rng.randrange(0, max(1, frames - w))
    feats[:, t: t + w] = low
    return feats


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=10)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--micro", type=int, default=2, help="한 번에 GPU 에 올리는 개수 (batch 를 나눠서 계산)")
    ap.add_argument("--mem-gb", type=float, default=10, help="GPU 메모리 상한. 내장 GPU 는 램을 같이 써서 다 쓰면 PC 가 멈춤")
    ap.add_argument("--lr", type=float, default=1e-4)
    ap.add_argument("--rank", type=int, default=16)
    ap.add_argument("--out", type=Path, default=SAVE)
    ap.add_argument("--no-ckpt", action="store_true", help="메모리를 더 쓰는 대신 빠르게")
    ap.add_argument("--smoke", action="store_true")
    a = ap.parse_args()
    torch.manual_seed(0)
    rng = random.Random(0)

    rows = [r for r in load().values() if r["split"] == "train" and not r.get("redo")]
    texts = sorted({r["text"] for r in rows})
    random.Random(1).shuffle(texts)
    held = set(texts[: max(1, len(texts) // 9)])  # 언제 멈출지 고르는 데만 씀 (채점용 test 와 별개)
    data = [(prepare(read(REC / r["file"])), written(r["text"]), r["text"] in held) for r in rows]
    train, val = [d for d in data if not d[2]], [d for d in data if d[2]]
    print(f"학습 {len(train)}개, 멈출 때 고르기 {len(val)}개", flush=True)

    proc = WhisperProcessor.from_pretrained(BASE)
    tok = proc.tokenizer
    tok.set_prefix_tokens(language="ko", task="transcribe", predict_timestamps=False)
    hint = tok.get_prompt_ids(Transcriber(load_config()).prompt).tolist()
    head = len(tok.prefix_tokens)

    device = "xpu"
    torch.xpu.set_per_process_memory_fraction(a.mem_gb * 2**30 / torch.xpu.get_device_properties(0).total_memory)
    model = WhisperForConditionalGeneration.from_pretrained(
        BASE, dtype=torch.bfloat16, attn_implementation="eager")  # sdpa 는 이 GPU 에서 글 길이가 16일 때 nan 이 나옴
    model.config.use_cache = False
    if not a.no_ckpt:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model = get_peft_model(model, LoraConfig(r=a.rank, lora_alpha=a.rank * 2, lora_dropout=0.05,
                                             target_modules=["q_proj", "k_proj", "v_proj", "out_proj", "fc1", "fc2"]))
    for p in model.parameters():
        if p.requires_grad:
            p.data = p.data.float()
    model.print_trainable_parameters()
    model.to(device)

    def batch(items, augment: bool, use_hint) -> dict:
        feats, inputs, labels = [], [], []
        for audio, text, _ in items:
            if augment:
                audio = vary(audio, rng)
            f = proc.feature_extractor(audio, sampling_rate=16000, return_tensors="pt").input_features[0]
            feats.append(mask(f, audio.size // 160, rng) if augment else f)
            ids = tok(text).input_ids  # 앞에 언어 표시, 뒤에 끝 표시가 붙음
            before = hint if use_hint() else []
            inputs.append(before + ids[:-1])
            labels.append([-100] * (len(before) + head - 1) + ids[head:])
        n = max(map(len, inputs))
        return {"input_features": torch.stack(feats).to(device, torch.bfloat16),
                "decoder_input_ids": torch.tensor([x + [tok.eos_token_id] * (n - len(x)) for x in inputs]).to(device),
                "labels": torch.tensor([x + [-100] * (n - len(x)) for x in labels]).to(device)}

    def loss_of(b) -> torch.Tensor:
        with torch.autocast(device, dtype=torch.bfloat16):
            logits = model(input_features=b["input_features"], decoder_input_ids=b["decoder_input_ids"]).logits
        return torch.nn.functional.cross_entropy(logits.float().flatten(0, 1), b["labels"].flatten(), ignore_index=-100)

    def check() -> float:
        model.eval()
        with torch.no_grad():
            out = [loss_of(batch(val[i: i + a.micro], False, lambda h=h: h)).item()
                   for h in (True, False) for i in range(0, len(val), a.micro)]
        model.train()
        if not np.isfinite(out).all():
            print("  계산 오류(nan) 묶음:", np.round(out, 2), flush=True)
        return float(np.mean(out))

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=a.lr, weight_decay=0.01)
    per_epoch = -(-len(train) // a.batch)
    total = per_epoch * a.epochs
    sched = torch.optim.lr_scheduler.LambdaLR(opt, lambda s: min(1, (s + 1) / 20) * max(0.05, 1 - s / total))
    best, best_state, log = check(), None, []
    print(f"시작 전 val {best:.3f}", flush=True)
    step = stale = 0
    for epoch in range(1, a.epochs + 1):
        t0, seen = time.time(), []
        rng.shuffle(train)
        for i in range(0, len(train), a.batch):
            t1 = time.time()
            group, total_loss = train[i: i + a.batch], 0.0
            for j in range(0, len(group), a.micro):
                part = group[j: j + a.micro]
                loss = loss_of(batch(part, True, lambda: rng.random() < 0.5)) * len(part) / len(group)
                loss.backward()
                total_loss += loss.item()
            norm = torch.nn.utils.clip_grad_norm_(params, 1.0)
            if torch.isfinite(norm):
                opt.step()
            else:
                print(f"  걸음 {step + 1}: 계산 오류라 건너뜀", flush=True)
                total_loss = float("nan")
            sched.step()
            opt.zero_grad()
            seen.append(total_loss)
            step += 1
            if a.smoke:
                print(f"걸음 {step}: loss {seen[-1]:.3f}, {time.time() - t1:.1f}초, "
                      f"메모리 {torch.xpu.max_memory_allocated() / 2**30:.1f}GB", flush=True)
                if step == 6:
                    print(f"한 바퀴 {per_epoch}걸음, 전체 {total}걸음")
                    return
        v = check()
        log.append({"epoch": epoch, "train": round(float(np.nanmean(seen)), 4), "val": round(v, 4)})
        print(f"{epoch}바퀴: 학습 {np.nanmean(seen):.3f}, val {v:.3f}, {time.time() - t0:.0f}초{'  ← 제일 좋음' if v < best else ''}", flush=True)
        stale = 0 if v < best else stale + 1
        if stale == 3:
            print("세 바퀴째 나아지지 않아서 멈춤", flush=True)
            break
        if v < best:
            best = v
            best_state = {k: t.detach().cpu().clone() for k, t in get_peft_model_state_dict(model).items()}
    if best_state is None:
        sys.exit("학습해도 나아지지 않아서 저장 안 함")
    set_peft_model_state_dict(model, best_state)
    merged = model.cpu().merge_and_unload().to(torch.float16)
    merged.config.use_cache = True
    merged.save_pretrained(a.out)
    proc.save_pretrained(a.out)
    (a.out / "train_log.json").write_text(json.dumps({"args": {k: str(v) for k, v in vars(a).items()}, "epochs": log}, indent=1),
                                          encoding="utf-8")
    print(f"저장: {a.out}")


if __name__ == "__main__":
    main()
