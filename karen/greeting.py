"""부를 때 하는 인사: 시간대·요일에 맞게, 템플릿에서 골라서 바로 (LLM을 안 거쳐 기다림 없음).

- 그날 처음 부름        → 안부 인사 ("좋은 아침이에요! 오늘은 금요일이네요. 무엇을 도와드릴까요?")
- 한참(3시간+) 만에 부름 → 반가운 인사 ("다시 오셨네요. 오후도 힘내요. 뭐 해 드릴까요?")
- 그 외                  → 짧은 대답 ("네, 부르셨어요?")
"""
from __future__ import annotations

import datetime as dt
import json
import random

from .config import ROOT

STATE = ROOT / "data" / "greeting.json"
LONG_GAP = 3 * 3600

WEEKDAY = "월화수목금토일"

# (시작 시, 끝 시, 이름) — 끝은 포함 안 함
SLOTS = [(5, 11, "morning"), (11, 14, "noon"), (14, 18, "afternoon"), (18, 22, "evening")]  # 나머지 = night

FIRST = {
    "morning": ["좋은 아침이에요!", "잘 주무셨어요? 좋은 아침이에요.", "상쾌한 아침이에요!"],
    "noon": ["안녕하세요! 점심은 챙겨 드셨어요?", "안녕하세요, 벌써 점심때네요.", "좋은 점심이에요! 식사는 하셨어요?"],
    "afternoon": ["안녕하세요! 오후도 잘 보내고 계세요?", "좋은 오후예요.", "안녕하세요, 나른한 오후네요."],
    "evening": ["좋은 저녁이에요! 오늘 하루 고생 많으셨어요.", "안녕하세요, 저녁은 드셨어요?", "오늘도 수고 많으셨어요."],
    "night": ["늦은 시간까지 고생 많으세요.", "아직 안 주무셨네요. 너무 무리하진 마세요.", "밤이 깊었네요. 오늘도 수고하셨어요."],
}
WEEKDAY_LINE = {
    0: ["한 주의 시작, 월요일이에요.", "월요일이네요. 이번 주도 같이 힘내요."],
    2: ["벌써 수요일, 한 주의 반이 지났어요."],
    4: ["오늘은 금요일이에요. 주말이 코앞이네요!", "드디어 금요일이에요."],
    5: ["주말인데도 부지런하시네요."],
    6: ["일요일이에요. 쉬엄쉬엄 하세요."],
}
BACK = {
    "morning": ["다시 오셨네요.", "또 뵈네요."],
    "noon": ["다시 오셨네요. 점심은 맛있게 드셨어요?", "또 뵈네요."],
    "afternoon": ["다시 오셨네요. 오후도 힘내요.", "또 뵈네요, 오후 잘 보내고 계세요?"],
    "evening": ["다시 오셨네요. 저녁 시간이네요.", "또 뵈네요. 하루 마무리 잘하고 계세요?"],
    "night": ["다시 오셨네요. 늦었는데 무리하지 마세요.", "아직 깨어 계셨네요."],
}
ASK = ["무엇을 도와드릴까요?", "뭐 해 드릴까요?", "무엇이 필요하세요?", "말씀하세요."]
SHORT = ["네, 부르셨어요?", "네, 말씀하세요.", "네, 듣고 있어요.", "네!", "부르셨어요?"]


def slot(hour: int) -> str:
    for start, end, name in SLOTS:
        if start <= hour < end:
            return name
    return "night"


def _load() -> dict:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save(state: dict) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(state), encoding="utf-8")
    except OSError:
        pass


def _day(now: dt.datetime) -> str:
    """새벽 5시 전은 전날로 침 (밤새 작업하다 2시에 부르면 '처음'이 아님)."""
    return (now - dt.timedelta(hours=5)).date().isoformat()


def kind(now: dt.datetime | None = None, state: dict | None = None) -> str:
    now = now or dt.datetime.now()
    state = _load() if state is None else state
    if state.get("day") != _day(now):
        return "first"
    if now.timestamp() - float(state.get("last", 0)) >= LONG_GAP:
        return "back"
    return "short"


def compose(k: str, now: dt.datetime | None = None, rng: random.Random | None = None, ask: bool = True) -> str:
    now = now or dt.datetime.now()
    r = rng or random
    s = slot(now.hour)
    if k == "first":
        parts = [r.choice(FIRST[s])]
        wd = WEEKDAY_LINE.get(now.weekday())
        if wd and s in ("morning", "noon"):  # 요일 얘기는 하루 첫머리에만
            parts.append(r.choice(wd))
        if ask:
            parts.append(r.choice(ASK))
        return " ".join(parts)
    if k == "back":
        return f"{r.choice(BACK[s])} {r.choice(ASK)}"
    return r.choice(SHORT)


def on_wake(full: bool = True) -> str:
    """부를 때마다 호출. full=False(명령까지 같이 말함)면 첫 인사만 하고 짧은 대답은 생략 → ''."""
    now = dt.datetime.now()
    state = _load()
    k = kind(now, state)
    _save({"day": _day(now), "last": now.timestamp()})
    if not full:  # 명령이 이미 있으니 그날 첫 인사만, 묻는 말("뭐 해 드릴까요?")은 빼고
        return compose(k, now, ask=False) if k == "first" else ""
    return compose(k, now)


def startup() -> str:
    s = slot(dt.datetime.now().hour)
    hello = {"morning": "좋은 아침이에요.", "noon": "안녕하세요.", "afternoon": "안녕하세요.",
             "evening": "좋은 저녁이에요.", "night": "늦은 시간이네요."}[s]
    return f"{hello} 캐런 준비됐어요."
