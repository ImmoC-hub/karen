"""도구 고르기 데이터에 대화 데이터를 섞어 9B 학습용 폴더를 만듦 (PC에서 실행).

  python finetune/mix_chat.py      # data/train·val.jsonl + data/chat_ok.jsonl → data/mix/

- 시스템 프롬프트·말투 예시는 실제 대화 코드(router.chat, chat_style v2)와 같게 넣는다.
- 여러 번 주고받는 대화는 캐런의 대답마다 예시 하나로 펼친다 (학습은 마지막 대답에만 걸리므로).
- 내 정보(profile)는 넣지 않는다: 여럿이 쓰는 서버로 보내는 파일이라서.
"""
from __future__ import annotations

import datetime as dt
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from karen import router, tools  # noqa: E402,F401
from karen.chat_style import PERSONA_V2, fewshot_messages  # noqa: E402

DATA = Path(__file__).resolve().parent / "data"
R = random.Random(0)


def now_text() -> str:
    """대화마다 다른 시각 (router._now_text 와 같은 모양)."""
    n = dt.datetime(2026, 9, 1) + dt.timedelta(minutes=R.randrange(60 * 24 * 300))
    return (f"{n.year}년 {n.month}월 {n.day}일 {'월화수목금토일'[n.weekday()]}요일 "
            f"{'오전' if n.hour < 12 else '오후'} {n.hour % 12 or 12}시 {n.minute}분")


def expand(line: str) -> list[dict]:
    msgs = json.loads(line)["messages"]
    head = [{"role": "system", "content": PERSONA_V2.format(now=now_text(), skills=router._skills_text(), profile="")},
            *fewshot_messages("v2")]
    return [{"messages": head + msgs[:i + 1], "tools": []} for i, m in enumerate(msgs) if m["role"] == "assistant"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    chats = [x for x in (DATA / "chat_ok.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
    R.shuffle(chats)
    nv = round(len(chats) * 0.06)  # 대화 단위로 나눔
    (DATA / "mix").mkdir(exist_ok=True)
    for name, part in (("val", chats[:nv]), ("train", chats[nv:])):
        tool = [json.loads(x) for x in (DATA / f"{name}.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]
        chat = [r for x in part for r in expand(x)]
        rows = tool + chat
        R.shuffle(rows)
        (DATA / "mix" / f"{name}.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        print(f"{name}: 도구 {len(tool)} + 대화 대답 {len(chat)} = {len(rows)}")


if __name__ == "__main__":
    main()
