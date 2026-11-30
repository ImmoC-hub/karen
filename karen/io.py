"""입출력 어댑터. 모드에 따라 main 이 함수들을 바꿔 끼운다.

- listen : 텍스트 입력 / 음성(Enter) / 단축키(코파일럿 키) 중 하나
- say    : 화면 출력 + (켜져 있으면) 음성 대답 + 로그 파일
- confirm: 콘솔 y/N  또는 (단축키·트레이 모드) 맨 앞에 뜨는 예/아니오 창
"""
from __future__ import annotations

import time

from . import tts
from .config import ROOT

LOG = ROOT / "data" / "karen.log"
_listeners: list = []  # say() 내용을 받아갈 곳 (트레이 툴팁 등)
_events: list = []  # emit(kind, value) 를 받아갈 곳 (GUI 창). kind: state/level/heard/say/error


def subscribe(fn) -> None:
    _events.append(fn)


def emit(kind: str, value=None) -> None:
    """상태 알림. state: idle/listening/thinking, level: 마이크 크기(0~1), heard: 들은 말."""
    for fn in _events:
        try:
            fn(kind, value)
        except Exception:
            pass


def listen() -> str:
    return input("🎤 > ").strip()


def _log(text: str) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(time.strftime("[%m-%d %H:%M:%S] ") + text.replace("\n", "\n    ") + "\n")
    except OSError:
        pass


def say(text: str) -> None:
    if not text:
        return
    try:
        print(text, flush=True)
    except (UnicodeEncodeError, OSError, AttributeError):  # pythonw(콘솔 없음)일 때
        pass
    _log(text)
    tts.speak(text)
    emit("say", text)
    for fn in _listeners:
        try:
            fn(text)
        except Exception:
            pass


def error(text: str, exc: BaseException | None = None, doc: dict | None = None) -> None:
    """실패 알림: 요약해서 말하고(errors.summarize), 전체 내용은 로그와 '자세히 보기'로.
    exc: 원인 예외 (있으면 원문·위치가 자세히 보기에 들어감), doc: 직접 만든 자세히 보기 문서 (사캠 확인 결과)."""
    from . import errors

    if not text:
        return
    summary = errors.summarize(text, exc)
    if exc is not None or doc is not None:
        summary = errors.oops(summary)
    full = errors.redact(text + (f"\n{type(exc).__name__}: {exc}" if exc is not None else ""))
    try:
        print(full, flush=True)
    except (UnicodeEncodeError, OSError, AttributeError):
        pass
    _log("[오류] " + full)
    if _events:  # GUI: 꺼져(숨어) 있어도 오류는 창을 띄우고 말해 줌
        tts.set_muted(False)
    tts.speak(summary.replace("\n", " "))
    emit("error", (summary, doc or errors.make_doc(text, exc)))
    for fn in _listeners:
        try:
            fn(summary)
        except Exception:
            pass


def confirm_console(question: str) -> bool:
    return input(f"{question} [y/N] ").strip().lower() in ("y", "yes", "ㅇ", "응", "네")


def confirm_popup(question: str) -> bool:
    """어느 창이 앞에 있든 맨 위에 뜨는 예/아니오 창. 음성 오인식으로 파일이 옮겨지는 걸 막는 안전장치."""
    import ctypes

    MB_YESNO, MB_ICONQUESTION, MB_TOPMOST, MB_SETFOREGROUND, IDYES = 0x4, 0x20, 0x40000, 0x10000, 6
    tts.speak(question)
    r = ctypes.windll.user32.MessageBoxW(None, question, "Karen", MB_YESNO | MB_ICONQUESTION | MB_TOPMOST | MB_SETFOREGROUND)
    return r == IDYES


confirm = confirm_console
