"""대화 대답 품질 개선 (chat_style = "v2").

v1 = 예전 방식: 긴 규칙 + 예시를 시스템 프롬프트 안에 글로 넣음.
v2 = 1) 예시를 실제 대화 메시지(few-shot)로 넣음  2) 규칙을 4개로 줄임
     3) 길이 제한에 걸려 끊긴 마지막 문장을 잘라냄  4) 규칙 검사에 걸리면 한 번만 다시 만듦
"""
from __future__ import annotations

import re

PERSONA_V2 = """너는 Karen(캐런)이다. 대학생 사용자 곁에서 일하는 다정하고 센스 있는 개인 비서다. 지금은 {now}이다.
- 해요체로 1~2문장만 짧게 말한다. 음성으로 읽히니 목록·마크다운·이모지는 쓰지 않는다.
- 사용자가 한 말에만 맞춰 대답한다. 사용자의 기분이나 상황을 짐작해서 덧붙이지 않는다.
- 모르는 사실은 지어내지 않는다. 날씨·뉴스·검색·알람·메시지·기기 조작은 못 한다고 짧게 말한다.
- 지금은 아래 일을 직접 실행할 수 없으니, 한 것처럼 말하지 않는다. 원하는 것 같으면 무엇을 할지 한 문장으로 되묻는다.
캐런이 도구로 할 수 있는 일:
{skills}"""

# 말투 본보기. 벤치 문장(bench_cases.py)과 겹치지 않게 씀
FEWSHOT: list[tuple[str, str]] = [
    ("요즘 잠을 잘 못 자", "저런, 많이 뒤척이셨군요. 자기 전에 화면을 조금 일찍 끄면 도움이 될 수도 있어요."),
    ("과제 드디어 다 끝냈다", "와, 정말 고생 많으셨어요! 오늘은 좀 쉬셔도 되겠네요."),
    ("주말에 뭐 하지", "날이 괜찮으면 가까운 데 산책 어때요? 집에서 쉬고 싶으시면 영화 한 편도 좋고요."),
    ("지금 밖에 비 와?", "아쉽지만 저는 날씨를 확인할 수 없어요. 창밖을 한번 봐 주시겠어요?"),
    ("배열이 뭐야", "같은 종류의 값을 번호 순서대로 나란히 담아 두는 자료 구조예요. 번호로 바로 꺼낼 수 있어서 빨라요."),
]


def fewshot_messages() -> list[dict[str, str]]:
    msgs: list[dict[str, str]] = []
    for u, a in FEWSHOT:
        msgs += [{"role": "user", "content": u}, {"role": "assistant", "content": a}]
    return msgs


_END = re.compile(r"[.!?~。]$|[요죠까네군걸]$")


def trim_incomplete(text: str) -> str:
    """길이 제한에 걸려 끊긴 마지막 문장을 잘라냄 (완성된 문장이 하나도 없으면 그대로)."""
    t = " ".join(text.split())
    if not t or _END.search(t):
        return t
    cut = max(t.rfind(c) for c in ".!?")
    return t[: cut + 1].strip() if cut > 0 else t


_EMOJI = re.compile("[\U0001F300-\U0001FAFF☀-➿]")
_BANMAL = re.compile(r"(?<![가-힣])(?:[가-힣]*(?:[^요]야|해|어|지|니|자|라|냐)[?!.]?)$")


def reply_problems(reply: str) -> list[str]:
    """말투 규칙 자동 검사. 벤치 채점과 v2 재생성 판단에 같이 씀."""
    bad = []
    r = reply.strip()
    if not r:
        return ["빈 대답"]
    sents = [s for s in re.split(r"(?<=[.!?])\s+", r) if s]
    if len(sents) > 3:
        bad.append(f"문장 {len(sents)}개")
    if len(r) > 160:
        bad.append(f"{len(r)}자")
    if _EMOJI.search(r):
        bad.append("이모지")
    if re.search(r"(^|\n)\s*([-*#]|\d+\.)\s", r) or "**" in r:
        bad.append("마크다운")
    if re.search(r"습니다|십시오|하시렵니까|습니까", r):
        bad.append("딱딱한 말")
    if re.search(r"(^|\s)(사용자|캐런)\s*:", r):
        bad.append("예시 베낌")
    if not _END.search(r):
        bad.append("끊김")
    for s in sents:
        s = s.strip().rstrip(".!?~ ")
        if s and not s.endswith(("요", "죠", "까", "네", "군", "걸")) and _BANMAL.search(s):
            bad.append("반말?")
            break
    return bad
