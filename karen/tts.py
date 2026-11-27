"""음성 대답: Windows 내장 SAPI 한국어 음성(Heami). 오프라인, 무료.

COM 객체는 만든 스레드에서만 써야 해서 전용 스레드 + 큐로 돌린다 (어느 스레드에서 speak 해도 안전).
"""
from __future__ import annotations

import queue
import re
import threading
import time

_q: queue.Queue[str | None] = queue.Queue()
_thread: threading.Thread | None = None
_enabled = True
_muted = False  # 캐런 창이 숨어 있는 동안(=꺼진 상태)은 말하지 않음
_busy_until = 0.0  # 말하고 있을 것으로 예상되는 끝 시각 (GUI 입 모양, 호출어 오인식 방지용)

_PATH = re.compile(r"[A-Za-z]:\\\S+|\S+[\\/]\S+")  # 경로는 읽지 않음
_JUNK = re.compile(r"[→⚡👂🎙🎤{}\[\]\"'`_]|\(\s*\)")


def summarize(text: str, limit: int = 90) -> str:
    """화면 출력 중 읽어줄 만한 첫 줄만, 경로/기호 빼고."""
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("→"):
            continue
        line = _JUNK.sub(" ", _PATH.sub("", line))
        line = re.sub(r"\s+", " ", line).strip(" :")
        if line:
            return line[:limit]
    return ""


def _worker(voice_hint: str) -> None:
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    v = win32com.client.Dispatch("SAPI.SpVoice")
    for tok in v.GetVoices():
        if voice_hint in tok.GetDescription():
            v.Voice = tok
            break
    v.Rate = 1
    while True:
        text = _q.get()
        if text is None:
            break
        if not text and not _q.empty():  # 끊은 뒤 바로 새 말이 왔으면 그 말이 어차피 끊어 줌
            continue
        try:
            v.Speak(text, 1 | 2)  # SVSFlagsAsync | SVSFPurgeBeforeSpeak: 새 말이 오면 이전 말을 끊음
        except Exception:
            pass
    pythoncom.CoUninitialize()


def start(voice_hint: str = "Heami") -> bool:
    global _thread, _enabled
    try:
        import win32com.client  # noqa: F401
    except ImportError:
        _enabled = False
        return False
    if _thread is None:
        _thread = threading.Thread(target=_worker, args=(voice_hint,), daemon=True)
        _thread.start()
    return True


def speak(text: str) -> None:
    global _busy_until
    if not _enabled or _thread is None or _muted:
        return
    s = summarize(text)
    if s:
        _busy_until = time.time() + 0.6 + len(s) * 0.15  # 이전 말은 끊기므로 새로 계산
        _q.put(s)


def busy() -> bool:
    """지금 말하고 있는 중(으로 추정)인지."""
    return time.time() < _busy_until


def hush() -> None:
    """지금 하던 말을 바로 끊음."""
    global _busy_until
    _busy_until = 0.0
    if _thread is not None:
        _q.put("")  # 빈 말 + PurgeBeforeSpeak = 하던 말 끊기


def set_muted(muted: bool) -> None:
    global _muted
    _muted = muted
    if muted:
        hush()


def stop() -> None:
    if _thread is not None:
        _q.put(None)
