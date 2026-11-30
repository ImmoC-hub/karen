"""부를 때 하는 인사: 시간대·요일에 맞게, 템플릿에서 골라서 바로 (LLM을 안 거쳐 기다림 없음).

- 그날 처음 부름        → 안부 인사 ("좋은 아침. 금요일이다, 조금만 더 버텨! 뭐 해 줄까?")
- 한참(3시간+) 만에 부름 → 반가운 인사 ("또 왔네. 오후도 힘내. 뭐 필요해?")
- 그 외                  → 짧은 대답 ("왜, 불렀어?")
"""
from __future__ import annotations

import datetime as dt
import json
import random
import re
import time

from .config import ROOT

STATE = ROOT / "data" / "greeting.json"
LONG_GAP = 3 * 3600

WEEKDAY = "월화수목금토일"

# (시작 시, 끝 시, 이름) — 끝은 포함 안 함
SLOTS = [(5, 11, "morning"), (11, 14, "noon"), (14, 18, "afternoon"), (18, 22, "evening")]  # 나머지 = night

FIRST = {
    "morning": ["일어났네? 웬일로 일찍이야.", "좋은 아침. 아직 눈 덜 떴지?", "아침이야, 정신 좀 차려 봐."],
    "noon": ["왔어? 점심은 먹었고?", "벌써 점심때야. 밥은 챙겨 먹었어?", "이제 왔네. 점심은 먹고 하자."],
    "afternoon": ["왔네. 오후는 좀 잘 버티고 있어?", "나른한 오후다, 그치?", "이제야 왔어? 오후도 힘내."],
    "evening": ["왔어? 오늘 하루도 고생했어.", "저녁은 먹었어? 굶지 말고.", "오늘도 수고했어, 진짜로."],
    "night": ["아직 안 잤어? 적당히 하고 자.", "또 늦게까지 하네. 무리하지 마.", "밤 깊었다. 오늘도 수고했어."],
}
WEEKDAY_LINE = {
    0: ["월요일이야. 싫어도 어쩌겠어, 힘내.", "또 월요일이네. 이번 주도 같이 버텨 보자."],
    2: ["벌써 수요일이야, 반은 왔어."],
    4: ["금요일이다. 조금만 더 버텨!", "드디어 금요일이야."],
    5: ["주말인데도 나를 찾네, 부지런하긴."],
    6: ["일요일이야. 오늘은 좀 쉬엄쉬엄 해."],
}
BACK = {
    "morning": ["또 왔네.", "다시 왔어?"],
    "noon": ["또 왔네. 점심은 맛있게 먹었어?", "다시 왔어?"],
    "afternoon": ["또 왔네. 오후도 힘내.", "다시 왔어? 오후 잘 보내고 있지?"],
    "evening": ["또 왔네. 벌써 저녁이야.", "다시 왔어? 하루 마무리는 잘하고 있고?"],
    "night": ["또 왔어? 늦었는데 무리하지 마.", "아직 깨어 있었네."],
}
ASK = ["오늘은 또 뭐 시키려고?", "뭐 해 줄까?", "뭐 필요해?", "말해 봐."]
# 뒤에서 일하는 중에 부름 ({}: '강의 봐 주느라')
BUSY = ["나 지금 {} 바쁜데. 왜?", "{} 정신없어. 빨리 말해 봐.", "잠깐만, {} 손이 모자라. 뭔데?",
        "또 시키게? 지금 {} 바쁘거든. 일단 말해 봐.", "{} 바쁘지만 들어는 줄게."]
# 오류를 아직 확인 안 했는데 부름
OOPS = ["웁스, 아까 거 봤어?", "음… 아까 좀 꼬였어. 봤어?", "미안, 하나 망쳤어. 말해 봐.", "이런, 아까 그거 말하려고?"]
situation = lambda: ("", "")  # noqa: E731  ("error"|"busy"|"", 하는 일). main이 창의 상태를 보게 바꿔 끼움
SHORT = ["왜, 불렀어?", "응, 말해.", "듣고 있어.", "응!", "또 불렀네?"]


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


# 바쁠 때 대화 대답 앞에 붙이는 한마디 (9B 모델은 프롬프트로 시켜도 바쁜 티를 거의 안 냄)
BUSY_TALK = ["나 바쁜데 잘도 부른다.", "바쁜 와중이지만,", "{} 바쁜데 말이야,", "지금 손이 모자라지만,"]
BUSY_GAP = 180  # 이만큼(초)에 한 번만. 매번 하면 성가심
_SAD = re.compile(r"힘들|아프|아파|우울|슬프|슬퍼|속상|죽겠|외로|무서|불안|지쳤|지친")
_busy_said = 0.0


def busy_talk(text: str, reply: str) -> str:
    """뒤에서 일하는 중이면 대답 앞에 바쁜 티를 한마디. 힘들다는 말에는 안 붙임."""
    global _busy_said
    mood, what = situation()
    if mood != "busy" or _SAD.search(text) or time.time() - _busy_said < BUSY_GAP:
        return reply
    _busy_said = time.time()
    return f"{random.choice(BUSY_TALK).format(what)} {reply}"


def on_wake(full: bool = True) -> str:
    """부를 때마다 호출. full=False(명령까지 같이 말함)면 첫 인사만 하고 짧은 대답은 생략 → ''."""
    now = dt.datetime.now()
    state = _load()
    k = kind(now, state)
    _save({"day": _day(now), "last": now.timestamp()})
    mood, what = situation()
    if full and mood == "error":
        return random.choice(OOPS)
    if full and mood == "busy":
        global _busy_said
        _busy_said = time.time()  # 방금 말했으니 대답에는 또 안 붙임
        busy = random.choice(BUSY).format(what)
        return f"{compose(k, now, ask=False)} {busy}" if k == "first" else busy
    if not full:  # 명령이 이미 있으니 그날 첫 인사만, 묻는 말("뭐 해 줄까?")은 빼고
        return compose(k, now, ask=False) if k == "first" else ""
    return compose(k, now)


def startup() -> str:
    """켜질 때 인사. 자기 이름이나 '준비됐어' 같은 말 없이 그냥 인사만."""
    s = slot(dt.datetime.now().hour)
    hello = {
        "morning": ["좋은 아침.", "일어났어?", "아침이네."],
        "noon": ["왔어?", "안녕, 점심은 먹었어?"],
        "afternoon": ["왔어?", "안녕."],
        "evening": ["좋은 저녁.", "왔어? 오늘도 고생했어."],
        "night": ["늦었네.", "아직 안 잤어?"],
    }[s]
    return random.choice(hello)
