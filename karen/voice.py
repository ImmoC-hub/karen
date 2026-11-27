"""GUI 모드 음성 입력: '캐런' 호출 + 코파일럿 키.

마이크를 계속 열어 두고
- 대기: 짧은 말이 끝날 때마다 Whisper로 받아써서 앞부분에 이름(캐런)이 있는지 확인
- 명령: 호출되면(삑) 녹음 → 말이 끝나고 조용해지면, 또는 키를 다시 누르면(삑삑) 받아쓰기
"캐런, 다운로드 정리해줘"처럼 이름 뒤에 바로 명령을 붙여 말해도 된다.
"""
from __future__ import annotations

import collections
import queue
import re
import time
import winsound

import numpy as np

from . import io, tts
from .config import Config
from .stt import SAMPLE_RATE, Transcriber

BLOCK = 800  # 50ms
SEC = SAMPLE_RATE / BLOCK  # 초당 블록 수
# Whisper가 실제로 적는 변형들 ("야 캐런" → "약해런", "캐런아" → "캐러나" 등)
DEFAULT_NAMES = ["캐런", "카렌", "케런", "캐렌", "카런", "케렌", "까렌", "캐러나", "약해런", "karen", "keron"]
# 이름 힌트 없이는 "이런/계란나"처럼 적혀 버림. 이 힌트로도 무음·잡음에서 이름을 지어내지 않는 것 확인함
WAKE_PROMPT = "캐런아, 캐런."


class VoiceInput:
    def __init__(self, cfg: Config, wake: bool = True):
        import sounddevice as sd

        from .hotkey import CopilotKey

        w = cfg.wake
        self.wake = wake and w.get("enabled", True)
        names = w.get("names", DEFAULT_NAMES)
        # 이름 + (아/야/씨) + 구두점. "캐런이/캐런한테"처럼 조사가 붙으면 남 얘기라 호출 아님
        self.name_re = re.compile(r"(" + "|".join(map(re.escape, names)) + r")"
                                  r"(?!이|가|을|를|은|는|의|도|랑|한테|에게|처럼)\s*(아|야|씨|님)?[\s,.!?~]*", re.I)
        self.end_silence = float(w.get("end_silence", 1.2))  # 명령: 이만큼 조용하면 말 끝
        self.min_thr = float(w.get("min_level", 0.012))  # 말소리로 볼 최소 크기 (RMS)
        self.tr = Transcriber(cfg)
        self.tr._load()
        self.floor = 0.004  # 주변 소음 크기 (계속 갱신)
        self.presses: queue.Queue[None] = queue.Queue()
        self.audio: queue.Queue[np.ndarray] = queue.Queue()
        CopilotKey(lambda: self.presses.put(None)).start()
        self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                     callback=lambda d, f, t, s: self.audio.put(d[:, 0].copy()))
        self.stream.start()

    # --- 공통 ---
    def _flush(self) -> None:
        while not self.audio.empty():
            self.audio.get_nowait()

    def _pressed(self) -> bool:
        hit = False
        while not self.presses.empty():
            self.presses.get_nowait()
            hit = True
        return hit

    def _speech(self, b: np.ndarray) -> tuple[bool, float]:
        r = float(np.sqrt(np.mean(b * b)))
        thr = max(self.min_thr, self.floor * 3.0)
        if r < thr:  # 조용한 블록으로 소음 크기 추정
            self.floor = 0.97 * self.floor + 0.03 * r
        return r >= thr, r

    # --- 대기: 호출어 ---
    def _wait_for_wake(self) -> str | None:
        """키를 누르거나 이름만 부르면 None, 이름 뒤에 명령까지 말했으면 그 명령."""
        pre: collections.deque[np.ndarray] = collections.deque(maxlen=int(0.3 * SEC))
        buf: list[np.ndarray] | None = None
        silent = 0
        self._flush()
        while True:
            if self._pressed():
                self._flush()  # 키로 부른 경우는 지금부터 듣기
                return None
            try:
                b = self.audio.get(timeout=0.1)
            except queue.Empty:
                continue
            if not self.wake:
                continue
            speech, _ = self._speech(b)
            if buf is None:
                pre.append(b)
                if speech:
                    buf, silent = list(pre), 0
                continue
            buf.append(b)
            silent = 0 if speech else silent + 1
            if silent < 0.6 * SEC and len(buf) < 8 * SEC:
                continue
            clip, buf = np.concatenate(buf), None
            pre.clear()
            if tts.busy() or clip.size < 0.35 * SAMPLE_RATE:  # 캐런 자기 목소리는 무시
                continue
            text = self.tr.transcribe(clip, prompt=WAKE_PROMPT, beam_size=1, strict=True)
            if text:
                print(f"(호출어 확인) {text!r}", flush=True)
            m = self._call(text)
            if not m:
                self._flush()  # 받아쓰는 동안 쌓인 소리는 버림
                continue
            # 호출됨: 받아쓰는 동안 쌓인 소리는 "캐런, (잠깐 쉬고) 명령"의 명령 부분일 수 있어 남겨 둠
            rest = text[m.end():].strip(" ,.!?~")
            if len(rest) < 2:
                return None
            # 명령까지 같이 말함 → 과목명 힌트를 넣어 정확하게 다시 받아씀
            io.emit("state", "thinking")
            full = self.tr.transcribe(clip, prompt="캐런, " + self.tr.prompt)
            m2 = self._call(full)
            if m2:
                full = full[m2.end():]
            return full.strip(" ,.!?~") or rest

    INTERJECTIONS = ("", "야", "어", "저기", "헤이", "hey", "오케이", "ok", "자")

    def _call(self, text: str):
        """문장 맨 앞(또는 '야/저기' 뒤)에서 이름을 부른 경우만 호출로 인정."""
        m = self.name_re.search(text)
        if m and text[:m.start()].strip(" ,.!?~").lower() in self.INTERJECTIONS:
            return m
        return None

    # --- 명령 녹음 ---
    def _record_command(self, max_sec: float = 30.0, wait_sec: float = 6.0) -> str:
        io.emit("state", "listening")
        winsound.Beep(880, 120)  # 삑 = 듣기 시작 (호출 직후 이미 말한 부분은 큐에 남아 있음)
        self._pressed()
        buf: list[np.ndarray] = []
        started, silent, t0 = False, 0, time.time()
        while True:
            if self._pressed():  # 키를 다시 누름 = 말 끝
                break
            try:
                b = self.audio.get(timeout=0.1)
            except queue.Empty:
                continue
            speech, r = self._speech(b)
            io.emit("level", min(1.0, r * 10))
            buf.append(b)
            started |= speech
            silent = 0 if speech else silent + 1
            el = time.time() - t0
            if (not started and el > wait_sec) or el > max_sec:
                break
            if started and silent >= self.end_silence * SEC:
                break
        io.emit("level", 0.0)
        winsound.Beep(660, 80)
        winsound.Beep(660, 80)
        if not started:
            io.emit("heard", "")
            return ""
        io.emit("state", "thinking")
        text = self.tr.transcribe(np.concatenate(buf))
        self._flush()
        return text

    def listen(self) -> str:
        """io.listen 자리에 끼울 함수: 호출되고 명령을 들을 때까지 기다렸다가 그 문장을 반환."""
        while True:
            io.emit("state", "idle")
            text = self._wait_for_wake()
            if text is None:
                text = self._record_command()
            print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어요.", flush=True)
            if text:
                io.emit("heard", text)
                return text
