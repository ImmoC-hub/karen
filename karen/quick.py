"""빠른 실행 목록 (캐런 창이 떠 있을 때 Ctrl 누른 채로 번호).

- calls가 있으면 LLM 없이 그 도구를 바로 실행
- template이 있으면 입력창을 그 글로 채워서 연다 ('{}' 자리에 커서 → 과목·주차만 치고 Enter)
- children이 있으면 그 자리에 세부 목록을 연다 (예: 할 일 → 보기·추가·완료·고치기·지우기)
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .router import Call

CANCEL = object()  # 듣는 중에 입력창을 열면 녹음을 버리라는 신호 (작업 스레드 큐에 넣음)
MAX = 10


@dataclass
class Quick:
    label: str
    calls: list[Call] | None = None
    template: str | None = None
    children: list["Quick"] | None = None


BASE = [
    Quick("사캠 확인", calls=[Call("lms_check", {})]),
    Quick("강의 영상 시청", calls=[Call("start_watch_lecture", {})]),
    Quick("강의 영상 캡처…", template="{} 주차 영상 캡처"),
    Quick("현황보고", calls=[Call("karen_status", {})]),
    Quick("할 일", children=[
        Quick("할 일 보기", calls=[Call("list_todos", {})]),
        Quick("이번 주 마감", calls=[Call("list_todos", {"when": "이번 주"})]),
        Quick("마감 지난 것", calls=[Call("list_todos", {"when": "지난 것"})]),
        Quick("추가…", template="할 일 추가: {}"),
        Quick("완료 체크…", template="할 일 완료: {}"),
        Quick("고치기…", template="할 일 고치기: {}"),
        Quick("지우기…", template="할 일 지우기: {}"),
    ]),
    Quick("일정", children=[
        Quick("앞으로 일정", calls=[Call("list_events", {})]),
        Quick("이번 주 일정", calls=[Call("list_events", {"when": "이번 주"})]),
        Quick("추가…", template="일정 추가: {}"),
        Quick("고치기…", template="일정 고치기: {}"),
        Quick("지우기…", template="일정 지우기: {}"),
    ]),
]

# '컴구 13 주차 영상 캡처', '블체프 5주차 캡처' → LLM 없이 바로 capture_lecture_week
_CAPTURE = re.compile(r"^\s*(?P<course>.+?)\s*(?P<week>\d{1,2})\s*주\s*차?\s*(?:영상|강의)?\s*(?:을|를)?\s*캡[처쳐]")


def items() -> list[Quick]:
    return list(BASE)[:MAX]


# 할 일 세부 목록의 입력창 글. 완료·지우기는 이름만 있으면 되니 LLM 없이 바로, 추가·고치기는 마감 등을 나눠야 해서 라우터로
_TODO = re.compile(r"^\s*(?:할\s*일|일정)\s*(?P<op>완료|지우기)\s*[:：]\s*(?P<task>.+?)\s*$")


def match_text(text: str) -> list[Call] | None:
    """빠른 실행 입력창에서 친 글 중 규칙으로 바로 알 수 있는 것."""
    m = _CAPTURE.match(text or "")
    if m:
        return [Call("capture_lecture_week", {"course": m["course"].strip(), "week": int(m["week"])})]
    m = _TODO.match(text or "")
    if m:
        if m["op"] == "완료":
            return [Call("complete_todo", {"task": m["task"]})]
        return [Call("delete_todo", {"task": m["task"]})]
    return None
