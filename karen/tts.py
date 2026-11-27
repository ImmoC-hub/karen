"""음성 대답: 오프라인 Supertonic-3 한국어 음성(F1). 모델이 없으면 Windows 내장 Heami. 무료.

모델은 data/tts/supertonic3 (Supertone, OpenRAIL-M). 전용 스레드 + 큐로 돌려서 어느 스레드에서 speak 해도 안전.
"""
from __future__ import annotations

import queue
import re
import threading
import time

from .config import ROOT

_q: queue.Queue[str | None] = queue.Queue()
_thread: threading.Thread | None = None
_enabled = True
_muted = False  # 캐런 창이 숨어 있는 동안(=꺼진 상태)은 말하지 않음
_busy_until = 0.0  # 말하고 있을 것으로 예상되는 끝 시각 (GUI 입 모양, 호출어 오인식 방지용)

_PATH = re.compile(r"[A-Za-z]:\\\S+|\S+[\\/]\S+")  # 경로는 읽지 않음
_JUNK = re.compile(r"[→⚡👂🎙🎤{}\[\]\"'`_]|\(\s*\)")

MODEL_DIR = ROOT / "data" / "tts" / "supertonic3"
VOICE = "F1"  # F1~F5 여성, M1~M5 남성
STEPS = 8  # 품질 단계: 낮추면 빨라지고(4면 약 1.5배) 조금 거칠어짐
SPEED = 1.05  # 1보다 크면 빨리 말함
THREADS = 4  # 이 노트북(P코어 4개)에서 가장 빨랐던 값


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


def _supertonic_engine():
    """Supertonic → (텍스트 → (float32, sr)) 함수. 패키지/모델이 없으면 None."""
    try:
        import numpy as np
        from supertonic import TTS
    except ImportError:
        return None
    if not (MODEL_DIR / "onnx").exists():
        return None
    tts = TTS(model="supertonic-3", model_dir=MODEL_DIR, auto_download=False, intra_op_num_threads=THREADS)
    style = tts.get_voice_style(VOICE)

    def synth(text: str):
        wav, _ = tts.synthesize(text, voice_style=style, lang="ko", total_steps=STEPS, speed=SPEED)
        return np.asarray(wav, dtype=np.float32).reshape(-1), tts.sample_rate
    synth("준비.")  # 첫 말이 늦지 않게 미리 한 번 돌려 둠
    return synth


def _sapi_engine(voice_hint: str):
    """Supertonic이 없을 때 대신 쓰는 Windows 내장 음성 (Heami)."""
    import numpy as np
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    v = win32com.client.Dispatch("SAPI.SpVoice")
    for tok in v.GetVoices():
        if voice_hint in tok.GetDescription():
            v.Voice = tok
            break
    v.Rate = 1

    def synth(text: str):
        mem = win32com.client.Dispatch("SAPI.SpMemoryStream")
        mem.Format.Type = 22  # SAFT22kHz16BitMono
        v.AudioOutputStream = mem
        v.Speak(text, 0)  # 동기: 메모리로 다 만든 뒤 재생
        return np.frombuffer(bytes(mem.GetData()), dtype=np.int16).astype(np.float32) / 32768, 22050
    return synth


def _worker(voice_hint: str) -> None:
    global _busy_until
    import sounddevice as sd

    try:
        synth = _supertonic_engine()
    except Exception:
        synth = None
    synth = synth or _sapi_engine(voice_hint)
    while True:
        text = _q.get()
        if text is None:
            break
        sd.stop()  # 새 말(또는 빈 말=끊기)이 오면 하던 말을 끊음
        if not text:
            continue
        try:
            x, sr = synth(text)
            if not _q.empty() or _muted:  # 만드는 사이 끊기/새 말이 왔으면 버림
                continue
            _busy_until = time.time() + x.size / sr + 0.2
            sd.play(x, sr)
        except Exception:
            pass
    sd.stop()


def start(voice_hint: str = "Heami") -> bool:
    global _thread, _enabled
    try:
        import numpy  # noqa: F401
        import sounddevice  # noqa: F401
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
        _busy_until = time.time() + 2.0 + len(s) * 0.15  # 만드는 시간 포함 추정, 재생 시작 때 실제 길이로 고침
        _q.put(s)


def busy() -> bool:
    """지금 말하고 있는 중(으로 추정)인지."""
    return time.time() < _busy_until


def hush() -> None:
    """지금 하던 말을 바로 끊음."""
    global _busy_until
    _busy_until = 0.0
    if _thread is not None:
        _q.put("")  # 빈 말 = 하던 말 끊기


def set_muted(muted: bool) -> None:
    global _muted
    _muted = muted
    if muted:
        hush()


def stop() -> None:
    if _thread is not None:
        _q.put(None)
