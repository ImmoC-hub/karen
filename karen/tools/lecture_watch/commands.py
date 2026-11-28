"""시청 도구(음성 명령 진입점): 시작 / 상태 / 중지, 종료 시 정리."""
from __future__ import annotations

import time

from ... import history
from ...config import load_config
from ...lms.auth import get_credentials
from ...registry import ToolResult, tool
from ..organize_files import resolve_course, resolve_course_smart
from .watcher import Watcher

_active: Watcher | None = None  # 지금 돌고 있는(또는 방금 끝난) 시청


def is_watching() -> bool:
    return _active is not None and _active.running


@tool(
    name="start_watch_lecture",
    description=(
        "충남대 사이버캠퍼스 강의수강의 미완료 동영상 강의를 차례로 끝까지 재생(출석용 시청)한다. "
        "학습 기간이 지금인 영상만 본다. 과목을 말하지 않으면 등록된 모든 과목을 훑는다. "
        "'블체프 강의 틀어줘', '시프 13주차 영상 봐줘', '캡처하면서 강의 돌려줘', '강의 다 틀어줘'."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 블체프, 시프). 말하지 않았으면 생략(전체 과목)."},
        "week": {"type": "integer", "description": "특정 주차만 볼 때 주차 번호. 말하지 않았으면 생략."},
        "capture": {"type": "boolean", "description": "보는 동안 슬라이드를 캡처해 PDF로 만들라고 했으면 true."},
    },
    required=[],
)
def start_watch_lecture(course: str | None = None, week: int | None = None, capture: bool = False) -> ToolResult:
    global _active
    if is_watching():
        return ToolResult("이미 강의를 틀어 두고 있어요. '시청 상태'로 확인하거나 '시청 그만'이라고 해주세요.")
    cfg = load_config()
    if course and course.strip():
        c = resolve_course_smart(cfg, course)
        if c is None:
            names = ", ".join(x.name for x in cfg.courses)
            return ToolResult(f"'{course}'는 제가 모르는 과목이에요. 등록된 과목은 {names}예요.", ok=False)
        courses = [c]
    else:
        courses = list(cfg.courses)
    if get_credentials() is None:
        return ToolResult("사캠 계정이 저장돼 있지 않아요. 터미널에서 `python -m karen.lms setpw` 먼저 해주세요.", ok=False)
    from ... import io as kio  # 이 파일의 io(표준 라이브러리)와 구분

    _active = Watcher(courses, week, capture, bool(cfg.watch.get("mute", True)), bool(cfg.watch.get("new_desktop", True)))
    started = time.time()
    w = _active

    def on_end(msg: str) -> None:  # 다 보면 먼저 말 걸기 (화면 출력 + 음성 + 로그). 실패가 있으면 붉은 글씨
        history.record("start_watch_lecture", {"course": course, "week": week, "capture": capture},
                       not w.failed, msg, time.time() - started)
        (kio.error if w.failed else kio.say)(msg)  # main이 나중에 바꿔 끼운 say도 쓰이게 io 모듈로 부름

    _active.on_end = on_end
    _active.start()
    what = f"{week}주차" if week else "지금 기간인"
    where = "새 데스크톱 창에서" if _active.own_desktop else "크롬 창에서"
    return ToolResult(f"{_active.label} {what} 미완료 영상을 {where} 틀기 시작할게요. 진행은 '시청 상태'로 물어봐 주세요.")


@tool(name="watch_lecture_status", description="틀어 둔 사캠 강의 시청이 어디까지 됐는지 알려준다. '시청 상태', '강의 다 봤어?'.")
def watch_lecture_status() -> ToolResult:
    if _active is None:
        return ToolResult("지금 틀어 둔 강의는 없어요.")
    return ToolResult(("끝났어요. " if _active.finished else "") + _active.status())


@tool(name="stop_watch_lecture", description="틀어 둔 사캠 강의 시청을 멈춘다. '시청 그만', '강의 그만 틀어'.")
def stop_watch_lecture() -> ToolResult:
    global _active
    if _active is None or not _active.running:
        return ToolResult("지금 틀어 둔 강의는 없어요.")
    w, _active = _active, None
    w.stop()
    return ToolResult("강의 재생을 멈췄어요. " + w.status())


def shutdown() -> str | None:
    """프로그램 종료 시 시청 중이면 멈추고 상태를 알려준다."""
    global _active
    if _active is None or not _active.running:
        return None
    w, _active = _active, None
    w.stop()
    return "강의 시청을 멈췄어요. " + w.status()
