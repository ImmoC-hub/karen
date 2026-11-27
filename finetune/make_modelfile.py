"""PC에서 실행: 병합 모델(또는 GGUF)을 Ollama에 넣기 위한 Modelfile 생성.

기존 qwen3.5:4b 의 TEMPLATE/PARAMETER(도구 호출 형식 포함)를 그대로 복사하고 FROM 만 바꾼다.
  python finetune/make_modelfile.py C:\\models\\karen-merged
  ollama create karen-router -q q4_K_M -f finetune\\Modelfile
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

BASE = "qwen3.5:4b"


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    src = Path(sys.argv[1]).resolve()
    if not src.exists():
        raise SystemExit(f"경로가 없어요: {src}")
    mf = subprocess.run(["ollama", "show", BASE, "--modelfile"], capture_output=True, text=True, encoding="utf-8", check=True).stdout
    lines = []
    seen_from = False
    for ln in mf.splitlines():
        if ln.startswith("FROM "):
            if seen_from:  # 두 번째 FROM = 비전 모듈(projector). 텍스트 전용 학습 모델이라 뺀다
                continue
            ln, seen_from = f"FROM {src}", True
        if ln.startswith("#"):
            continue
        lines.append(ln)
    out = Path(__file__).resolve().parent / "Modelfile"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"Modelfile 생성: {out}\n다음: ollama create karen-router -q q4_K_M -f {out}")


if __name__ == "__main__":
    main()
