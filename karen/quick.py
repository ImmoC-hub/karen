"""빠른 실행 목록 (캐런 창이 떠 있을 때 Ctrl 누른 채로 번호).

- calls가 있으면 LLM 없이 그 도구를 바로 실행
- template이 있으면 입력창을 그 글로 채워서 연다 ('{}' 자리에 커서 → 과목명만 치고 Enter)
저장된 스킬은 기본 항목 뒤에 붙는다. 번호는 1~9, 0(=10번째)까지.
"""
from __future__ import annotations

from dataclasses import dataclass

from .router import Call

CANCEL = object()  # 듣는 중에 입력창을 열면 녹음을 버리라는 신호 (작업 스레드 큐에 넣음)
MAX = 10


@dataclass
class Quick:
    label: str
    calls: list[Call] | None = None
    template: str | None = None


BASE = [
    Quick("다운로드 정리", calls=[Call("organize_files", {})]),
    Quick("방금 정리 취소", calls=[Call("undo_organize", {})]),
    Quick("강의 틀기…", template="{} 강의 틀어줘"),
    Quick("시청 상태", calls=[Call("watch_lecture_status", {})]),
    Quick("시청 그만", calls=[Call("stop_watch_lecture", {})]),
    Quick("강의자료 받기…", template="{} 자료 받아줘"),
    Quick("강의 캡처 시작…", template="{} 캡처 시작"),
    Quick("캡처 끝 → PDF", calls=[Call("stop_lecture_capture", {})]),
]


def items() -> list[Quick]:
    from . import skills

    out = list(BASE)
    try:
        out += [Quick(f"⚡ {s.name}", calls=[Call("run_skill", {"name": s.name})]) for s in skills.load_all()]
    except Exception:
        pass
    return out[:MAX]
