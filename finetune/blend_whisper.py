"""원본 위스퍼와 내 목소리로 학습한 위스퍼를 섞음 (명령은 잘 듣고, 일상 말은 잊지 않게).

  finetune\\.venv\\Scripts\\python -X utf8 finetune/blend_whisper.py 0.5     # 학습한 쪽 50% → data/stt/whisper-voice-b50

그다음 optimum-cli export openvino 로 바꿔서 stt_eval.py 로 채점.
"""
import shutil
import sys
from pathlib import Path

import torch
from safetensors.torch import load_file, save_file

STT = Path(__file__).resolve().parent.parent / "data" / "stt"
share = float(sys.argv[1])
base, tuned = load_file(STT / "whisper-large-v3-turbo" / "model.safetensors"), load_file(STT / "whisper-voice" / "model.safetensors")
if missing := set(tuned) ^ set(base):
    sys.exit(f"두 모델의 구조가 달라요: {sorted(missing)[:5]}")
out = STT / f"whisper-voice-b{round(share * 100)}"
out.mkdir(exist_ok=True)
for p in (STT / "whisper-voice").glob("*.json"):
    shutil.copy2(p, out / p.name)
save_file({k: torch.lerp(base[k].float(), t.float(), share).half().contiguous() for k, t in tuned.items()},
          out / "model.safetensors", metadata={"format": "pt"})
print(f"저장: {out}")
