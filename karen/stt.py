"""음성 입력: 마이크 녹음 + 로컬 Whisper(faster-whisper)."""
from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Windows 심볼릭링크 경고 숨김

import numpy as np  # noqa: E402

from .config import Config  # noqa: E402

SAMPLE_RATE = 16000


def record_until_enter() -> np.ndarray:
    """Enter를 누를 때까지 마이크를 녹음해 16kHz mono float32 배열로 반환."""
    import sounddevice as sd

    chunks: list[np.ndarray] = []

    def cb(indata, frames, time_info, status):
        chunks.append(indata.copy())

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", callback=cb):
        input("🎙  녹음 중... 말이 끝나면 Enter")
    if not chunks:
        return np.zeros(0, dtype="float32")
    return np.concatenate(chunks)[:, 0]


class Transcriber:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._model = None
        # 과목명/줄임말을 힌트로 줘서 "컴구", "시프" 같은 말을 더 잘 알아듣게 함
        words: list[str] = []
        for c in cfg.courses:
            words += [c.name, *c.aliases]
        self.prompt = (
            "다운로드 폴더 강의자료 정리, 취소, 사캠 자료 받아줘, 캡처 시작, 캡처 끝, "
            "강의 틀어줘, 영상 봐줘, 시청 상태, 시청 그만, 주차, "
        ) + ", ".join(dict.fromkeys(words))

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            print(f"(음성 모델 '{self.cfg.stt_model}' 불러오는 중... 처음엔 내려받느라 오래 걸려요)")
            self._model = WhisperModel(self.cfg.stt_model, device="cpu", compute_type="int8")
        return self._model

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, beam_size: int = 5,
                   strict: bool = False, info: list | None = None) -> str:
        """strict: 말소리가 아닐 확률이 높거나 자신 없는 구간은 버림 (호출어 감지용, 잡음 환각 방지).
        info 를 주면 구간마다 (글, no_speech_prob, avg_logprob, 통과했나) 를 담아 줌 (호출어 로그용)."""
        if audio.size < SAMPLE_RATE * 0.3:  # 0.3초 미만은 무시
            return ""
        segments, _ = self._load().transcribe(
            audio,
            language=self.cfg.stt_language,
            initial_prompt=self.prompt if prompt is None else (prompt or None),
            vad_filter=not strict,  # 호출어는 이미 소리 크기로 잘라 옴. VAD가 짧은 '캐런'을 통째로 지우는 경우가 있어 끔
            beam_size=beam_size,
        )
        segments = list(segments)
        if strict:
            # '캐런' 한 마디는 짧아서 확신도(avg_logprob)가 낮게 나오기 쉬움 → 예전(-1.0)보다 느슨하게
            w = self.cfg.wake
            max_ns, min_lp = float(w.get("max_no_speech", 0.6)), float(w.get("min_logprob", -1.3))
            ok = [s.no_speech_prob < max_ns and s.avg_logprob > min_lp for s in segments]
        else:
            ok = [True] * len(segments)
        if info is not None:
            info += [(s.text.strip(), round(s.no_speech_prob, 2), round(s.avg_logprob, 2), k)
                     for s, k in zip(segments, ok)]
        return "".join(s.text for s, k in zip(segments, ok) if k).strip()


def record_until(stop: "threading.Event", max_sec: float = 30.0) -> np.ndarray:
    """stop 이벤트가 켜지거나 max_sec 가 지날 때까지 녹음."""
    import sounddevice as sd

    chunks: list[np.ndarray] = []
    with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32",
                        callback=lambda d, f, t, s: chunks.append(d.copy())):
        stop.wait(max_sec)
    return np.concatenate(chunks)[:, 0] if chunks else np.zeros(0, dtype="float32")


def make_hotkey_listener(cfg: Config):
    """코파일럿 키: 한 번 누르면 녹음 시작(삑), 다시 누르면 끝(삑삑) → 받아쓰기. 30초 지나면 자동 종료."""
    import queue
    import threading
    import winsound

    from .hotkey import CopilotKey

    tr = Transcriber(cfg)
    presses: queue.Queue[None] = queue.Queue()
    CopilotKey(lambda: presses.put(None)).start()
    tr._load()  # 첫 호출 지연을 미리 처리

    def listen() -> str:
        presses.get()  # 첫 누름 대기
        winsound.Beep(880, 120)  # 삑 = 녹음 시작 (삑 소리가 녹음되지 않게 먼저 울림)
        stop, box = threading.Event(), {}
        rec = threading.Thread(target=lambda: box.setdefault("a", record_until(stop, 31.0)), daemon=True)
        rec.start()
        try:
            presses.get(timeout=30.0)  # 두 번째 누름 = 녹음 끝
        except queue.Empty:
            pass
        stop.set()
        rec.join()
        audio = box.get("a", np.zeros(0, dtype="float32"))
        winsound.Beep(660, 80)
        winsound.Beep(660, 80)
        text = tr.transcribe(audio)
        print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어요.", flush=True)
        return text

    return listen


def make_voice_listener(cfg: Config):
    """io.listen 대신 쓸 함수. Enter만 치면 녹음, 글자를 치면 그 텍스트를 그대로 사용."""
    tr = Transcriber(cfg)

    def listen() -> str:
        typed = input("Enter=말하기 (글자를 쳐도 됨) > ").strip()
        if typed:
            return typed
        text = tr.transcribe(record_until_enter())
        print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어요.")
        return text

    return listen
