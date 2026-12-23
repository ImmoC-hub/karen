"""clip_editor.py 로 고친 글을 정답 삼아 명령 받아쓰기를 채점.

  python -X utf8 finetune/stt_eval.py [모델 폴더]     # 기본: config.toml 의 command_model

글자 오류율(CER) = 틀린 글자 수 / 정답 글자 수 (띄어쓰기·문장부호는 안 봄).
"""
from __future__ import annotations

import json
import re
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from karen.config import load_config  # noqa: E402
from karen.stt import Transcriber, fix_terms, prepare  # noqa: E402

DIR = ROOT / "data" / "voice_train"


def norm(s: str) -> str:
    return re.sub(r"[\W_]+", "", s).lower()


def edits(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            prev, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, prev + (x != y))
    return row[-1]


def read(path: Path) -> np.ndarray:
    with wave.open(str(path)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), "<i2").astype("float32") / 32768


def main() -> None:
    cfg = load_config()
    if len(sys.argv) > 1:
        cfg.stt["command_model"] = sys.argv[1]
    tr = Transcriber(cfg)
    model = tr._load_cmd()
    if not model:
        sys.exit("명령 음성 모델을 못 불러왔어요")
    names = ", ".join(tr.terms)
    ways = {
        "지금 그대로": (tr.prompt, True),
        "힌트 없음": (None, True),
        "캐런+지금 힌트": ("캐런, " + tr.prompt, True),
        "짧은 힌트": ("캐런, 사캠 확인해줘. " + names, True),
        "다듬기 안 함": (tr.prompt, False),
    }
    labels = json.loads((DIR / "labels.json").read_text(encoding="utf-8"))
    items = [(k, v["text"], read(DIR / v["file"])) for k, v in sorted(labels.items()) if v["status"] == "ok"]
    outs: dict[str, list[str]] = {}
    for way, (prompt, clean) in ways.items():
        outs[way] = [fix_terms(model.transcribe(prepare(a) if clean else a, cfg.stt_language, prompt), tr.terms)
                     for _, _, a in items]
    for i, (k, want, _) in enumerate(items):
        print(f"\n{k}  정답: {want}")
        for way in ways:
            got = outs[way][i]
            print(f"   {'O' if norm(got) == norm(want) else 'X'} {way}: {got}")
    print()
    for group in ("cmd_clips", "wake_clips"):
        idx = [i for i, it in enumerate(items) if it[0].startswith(group)]
        for way in ways:
            err = sum(edits(norm(items[i][1]), norm(outs[way][i])) for i in idx)
            ok = sum(norm(items[i][1]) == norm(outs[way][i]) for i in idx)
            total = sum(len(norm(items[i][1])) for i in idx)
            print(f"{group} {way}: 다 맞음 {ok}/{len(idx)}, CER {100 * err / max(total, 1):.0f}%")


if __name__ == "__main__":
    main()
