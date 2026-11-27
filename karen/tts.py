"""음성 대답: Windows 내장 SAPI 한국어 음성(Heami) + 기계음 필터. 오프라인, 무료.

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


_RATE = 22050  # SAFT22kHz16BitMono
PITCH = 4  # SAPI 음높이 (-10~10): 살짝 높고 또랑또랑하게
ROBOT = True  # 컴퓨터 스피커 같은 기계음 필터


def robotize(x, sr: int = _RATE):
    """float32 모노 음성 → 캐런 느낌 기계음 (링 변조 + 금속성 울림 + 약한 비트 깎기 + 전화기 대역)."""
    import numpy as np

    if x.size == 0:
        return x
    t = np.arange(x.size) / sr
    y = 0.65 * x + 0.35 * x * np.sin(2 * np.pi * 55 * t)  # 링 변조: 윙윙대는 전자음
    d = int(sr * 0.006)  # 6ms 콤 필터: 깡통 속 금속성 울림
    out = y.copy()
    for _ in range(3):
        out[d:] += 0.45 * out[:-d]
    out /= np.max(np.abs(out)) + 1e-9
    out = np.round(out * 48) / 48  # 비트 깎기: 디지털 거칠음
    spec = np.fft.rfft(out)  # 300~3800Hz만: 작은 스피커에서 나오는 소리
    f = np.fft.rfftfreq(out.size, 1 / sr)
    spec[(f < 300) | (f > 3800)] *= 0.08
    out = np.fft.irfft(spec, out.size)
    return (0.85 * out / (np.max(np.abs(out)) + 1e-9)).astype(np.float32)


def _xml(text: str) -> str:
    esc = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return f'<pitch absmiddle="{PITCH}">{esc}</pitch>'


def _worker(voice_hint: str) -> None:
    global _busy_until
    import numpy as np
    import pythoncom
    import sounddevice as sd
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
        sd.stop()  # 새 말(또는 빈 말=끊기)이 오면 하던 말을 끊음
        if not text:
            continue
        try:
            mem = win32com.client.Dispatch("SAPI.SpMemoryStream")
            mem.Format.Type = 22  # SAFT22kHz16BitMono
            v.AudioOutputStream = mem
            v.Speak(_xml(text), 8)  # SVSFIsXML, 동기: 메모리로 다 만든 뒤 재생
            raw = bytes(mem.GetData())
            if not _q.empty() or _muted:  # 만드는 사이 끊기/새 말이 왔으면 버림
                continue
            x = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768
            if ROBOT:
                x = robotize(x)
            _busy_until = time.time() + x.size / _RATE + 0.2
            sd.play(x, _RATE)
        except Exception:
            pass
    sd.stop()
    pythoncom.CoUninitialize()


def start(voice_hint: str = "Heami") -> bool:
    global _thread, _enabled
    try:
        import numpy  # noqa: F401
        import sounddevice  # noqa: F401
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
