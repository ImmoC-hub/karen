"""LoRA 어댑터를 베이스 모델에 합쳐서 하나의 모델(safetensors)로 저장 (CK 서버에서 실행).

  python merge.py --adapter /workspace/karen-lora/final --out /workspace/karen-merged
"""
from __future__ import annotations

import argparse

import torch

from train_lora import load_model, load_tokenizer


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen3.5-4B")
    ap.add_argument("--adapter", default="/workspace/karen-lora/final")
    ap.add_argument("--out", default="/workspace/karen-merged")
    a = ap.parse_args()

    from peft import PeftModel

    base = load_model(a.model)
    model = PeftModel.from_pretrained(base, a.adapter).merge_and_unload()
    model.to(torch.float16).save_pretrained(a.out, safe_serialization=True)
    load_tokenizer(a.model).save_pretrained(a.out)
    try:  # 멀티모달 모델이면 processor 설정도 같이 (Ollama/llama.cpp 변환에 필요할 수 있음)
        from transformers import AutoProcessor

        AutoProcessor.from_pretrained(a.model).save_pretrained(a.out)
    except Exception:
        pass
    print(f"병합 모델 저장: {a.out}")


if __name__ == "__main__":
    main()
