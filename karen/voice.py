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
from .config import ROOT, Config
from .quick import CANCEL
from .stt import SAMPLE_RATE, Transcriber

BLOCK = 800  # 50ms
SEC = SAMPLE_RATE / BLOCK  # 초당 블록 수
# Whisper가 실제로 적는 변형들 ("야 캐런" → "약해런", "캐런아" → "캐러나" 등)
DEFAULT_NAMES = ["캐런", "카렌", "케런", "캐렌", "카런", "케렌", "까렌", "캐러나", "약해런", "개런", "캐른", "케른",
                 "karen", "keron", "caren"]
# 이름 힌트 없이는 "이런/계란나"처럼 적혀 버림. '이름 + 명령' 꼴 힌트가 이름만 있는 힌트보다 훨씬 잘 잡음
# (합성 음성 14개 중 7 → 12개. 이름만 있으면 "캐런, 다운로드 정리해줘"에서 이름을 빼먹음). 잡음에선 지어내지 않음
WAKE_PROMPT = "캐런, 다운로드 정리해줘. 캐런아, 강의 틀어줘. 캐런?"
VERIFY_PROMPT = "캐런아, 시청 상태 알려줘. 야 캐런, 캡처 끝. 캐런."  # 의심스러울 때 확인용 (명령이 다른 힌트)
VERIFY_PROMPT2 = "캐런, 사캠 확인해줘. 캐런아, 할 일 뭐 있어? 캐런."
WAKE_LOG = ROOT / "data" / "wake.log"
WAKE_CLIPS = ROOT / "data" / "wake_clips"  # 호출로 판정된(또는 의심된) 소리 — 나중에 실제 목소리로 조정할 때 씀
KEEP_CLIPS = 40


class VoiceInput:
    """inbox: GUI에서 넣는 입력 — 글자(str), 빠른 실행((이름, [Call])), quick.CANCEL(녹음 버리기).
    on_toggle: 코파일럿 키를 누를 때 먼저 불림. True를 돌려주면(= 켜져 있어서 껐음) 호출로 안 침."""

    def __init__(self, cfg: Config, wake: bool = True, inbox: queue.Queue | None = None, on_toggle=None,
                 on_text=None):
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
        self.sure_ns = float(w.get("sure_no_speech", 0.2))  # 이보다 낮으면 바로 호출, 높으면 한 번 더 확인
        self.tr = Transcriber(cfg)
        self.tr._load()
        self.floor = 0.004  # 주변 소음 크기 (계속 갱신)
        self.presses: queue.Queue[None] = queue.Queue()
        self.audio: queue.Queue[np.ndarray] = queue.Queue()
        self.inbox: queue.Queue = inbox if inbox is not None else queue.Queue()
        self.on_toggle = on_toggle
        self.on_text = on_text  # 들은 말을 먼저 받아 봄. True를 돌려주면 처리 끝 (라우터로 안 넘김)
        self.with_command = False  # 방금 호출이 "캐런, ~해줘"처럼 명령까지 같이 말한 것인지
        CopilotKey(self._key_pressed).start()
        self.stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="float32", blocksize=BLOCK,
                                     callback=lambda d, f, t, s: self.audio.put(d[:, 0].copy()))
        self.stream.start()

    # --- 공통 ---
    def _key_pressed(self) -> None:
        """코파일럿 키: 켜져 있으면 끄고, 꺼져 있으면 부름."""
        if self.on_toggle and self.on_toggle():
            return
        self.presses.put(None)

    def _flush(self) -> None:
        while not self.audio.empty():
            self.audio.get_nowait()

    def _typed(self):
        """GUI 입력 하나 (없으면 None)."""
        try:
            return self.inbox.get_nowait()
        except queue.Empty:
            return None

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
            item = self._typed()
            if item is CANCEL:  # 끄기: 아직 처리 안 한 키 누름도 버림
                self._pressed()
            elif item is not None:
                return item
            if self._pressed():
                self._flush()  # 키로 부른 경우는 지금부터 듣기
                io.emit("voice", False)  # 키로 부름 → 작은 창 (전체화면은 음성 호출만)
                return None
            try:
                b = self.audio.get(timeout=0.1)
            except queue.Empty:
                continue
            if not self.wake:
                continue
            # 받아쓰기가 밀려서 소리가 너무 쌓이면 오래된 것만 버림 (예전엔 매번 전부 버려서,
            # 주변 소리를 받아쓰는 동안 부른 '캐런'이 사라졌음)
            while self.audio.qsize() > 4 * SEC:
                self.audio.get_nowait()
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
            m, text = self._judge(clip)
            if not m:
                continue  # 받아쓰는 동안 쌓인 소리도 그대로 이어서 확인
            # 호출됨: 받아쓰는 동안 쌓인 소리는 "캐런, (잠깐 쉬고) 명령"의 명령 부분일 수 있어 남겨 둠
            rest = text[m.end():].strip(" ,.!?~")
            io.emit("voice", True)  # 목소리로 부름 → 화면 전체를 캐런이 채움
            if len(rest) < 2:
                return None
            # 명령까지 같이 말함 → 과목명 힌트를 넣어 정확하게 다시 받아씀
            io.emit("state", "thinking")
            full = self.tr.transcribe(clip, prompt="캐런, " + self.tr.prompt)
            m2 = self._call(full)
            if m2:
                full = full[m2.end():]
            self.with_command = True
            return full.strip(" ,.!?~") or rest

    def _greet(self) -> None:
        """이름만 불렀거나 키로 불렀을 때: 때에 맞는 인사를 하고, 말이 끝난 뒤에 듣기 시작 (자기 목소리 안 받아쓰게)."""
        from . import greeting

        text = greeting.on_wake(full=True)
        if not text:
            return
        io.emit("state", "listening")  # GUI가 음성을 풀어 줌 (창이 숨어 있을 땐 꺼져 있음)
        io.say(text)
        t0 = time.time()
        while tts.busy() and time.time() - t0 < 6:
            if self._pressed():  # 인사 중에 키를 다시 누르면 인사 끊고 바로 듣기
                tts.hush()
                break
            time.sleep(0.05)
        self._flush()

    def _judge(self, clip: np.ndarray):
        """소리 한 덩어리가 '캐런' 호출인지 → (이름 위치 match 또는 None, 받아쓴 글)."""
        info: list = []
        text = self.tr.transcribe(clip, prompt=WAKE_PROMPT, beam_size=1, strict=True, info=info)
        m = self._call(text)
        note = ""
        if m:
            # 힌트 베끼기 환각 ("캐런, 다운로드 정리해줘." — 조용한 말소리/대화에서 실제로 생김)은
            # no_speech_prob가 높게 나옴(합성 음성 실측: 진짜 부름 0.01~0.18, 환각 0.23~0.6, 실제 오호출 0.33).
            # 애매하면 명령이 다른 힌트로 한 번 더 받아써서 이름이 또 나와야 인정 (환각은 힌트를 따라 바뀜)
            ns = max((s[1] for s in info if s[3]), default=1.0)
            # 낮은 ns로 나오는 베끼기도 있음(실제 오호출 0.03~0.19) → 이름 말고 다른 말이 섞였으면 ns와 상관없이 확인.
            # 저장된 녹음 37개: 오호출은 확인에서 이름이 모두 사라지고, 이름만 부른 진짜 호출은 그대로 통과
            only = self._only_name(text)
            if not only and len(self.name_re.findall(text)) >= 2:  # '캐런아, 강의 틀어줘. 캐런아, 강의 틀어줘.' = 되풀이 환각
                m = None
            elif ns >= self.sure_ns or not only:
                again = self.tr.transcribe(clip, prompt=VERIFY_PROMPT, beam_size=1, strict=True, steady=True)
                note = f" (의심 ns={ns} → 다시: {again!r})"
                if not self._call(again):
                    m = None
                elif not only:  # 명령까지 들렸으면 힌트를 또 바꿔서 한 번 더 (바로 실행되니 더 조심)
                    again = self.tr.transcribe(clip, prompt=VERIFY_PROMPT2, beam_size=1, strict=True, steady=True)
                    note += f" (또 다시: {again!r})"
                    if not self._call(again):
                        m = None
        self._log(clip, info, text + note, bool(m))
        return m, text

    def _only_name(self, text: str) -> bool:
        """'캐런?', '야, 캐런아.'처럼 이름만 부른 것인지."""
        rest = self.name_re.sub(" ", text, count=1)
        return re.sub(r"[\s,.!?~]+", "", rest).lower() in self.INTERJECTIONS

    INTERJECTIONS = ("", "야", "어", "저기", "헤이", "hey", "오케이", "ok", "자", "네", "예", "응", "아", "어이")  # "야"가 "네"로 적히기도 함

    def _call(self, text: str):
        """문장 맨 앞(또는 '야/저기' 뒤)에서 이름을 부른 경우만 호출로 인정.
        앞에 다른 소리가 같이 잡혀도 문장이 끊긴 뒤(. ? ! ,)에 부른 거면 인정 ("…했어. 캐런, 정리해줘")."""
        found = list(self.name_re.finditer(text))
        if len(found) >= 3:  # "캐런아, 캐런아, 캐런아…" = 힌트를 따라 지어낸 말 (실제로 확인된 환각)
            return None
        for m in found:
            before = re.split(r"[.?!,~\n]", text[:m.start()])[-1]
            if before.strip().lower() in self.INTERJECTIONS:
                return m
        return None

    @staticmethod
    def _save_clip(clip: np.ndarray, kind: str) -> None:
        import wave

        try:
            WAKE_CLIPS.mkdir(parents=True, exist_ok=True)
            path = WAKE_CLIPS / f"{time.strftime('%m%d_%H%M%S')}_{kind}.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(SAMPLE_RATE)
                w.writeframes((np.clip(clip, -1, 1) * 32767).astype("<i2").tobytes())
            for old in sorted(WAKE_CLIPS.glob("*.wav"))[:-KEEP_CLIPS]:
                old.unlink(missing_ok=True)
        except OSError:
            pass

    def _log(self, clip: np.ndarray, info: list, text: str, called: bool) -> None:
        """호출어 판정 기록 → data/wake.log (콘솔 없는 실행에서도 '왜 안 켜졌나' 확인용)."""
        peak = float(np.sqrt(np.mean(clip * clip))) if clip.size else 0.0
        segs = " | ".join(f"{t!r} ns={ns} lp={lp}{'' if ok else ' ✗'}" for t, ns, lp, ok in info) or "(말소리 없음)"
        line = (f"{time.strftime('%m-%d %H:%M:%S')} {'호출 ✓' if called else '무시  '} "
                f"{clip.size / SAMPLE_RATE:.1f}s rms={peak:.3f} 바닥={self.floor:.4f} → {text!r}  [{segs}]")
        print(line, flush=True)
        if called or "의심" in text:
            self._save_clip(clip, "hit" if called else "doubt")
        try:
            WAKE_LOG.parent.mkdir(parents=True, exist_ok=True)
            if WAKE_LOG.exists() and WAKE_LOG.stat().st_size > 512 * 1024:  # 너무 커지면 새로
                WAKE_LOG.replace(WAKE_LOG.with_suffix(".old.log"))
            with open(WAKE_LOG, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass

    # --- 명령 녹음 ---
    def _record_command(self, max_sec: float = 30.0, wait_sec: float = 6.0) -> str:
        io.emit("state", "listening")
        winsound.Beep(880, 120)  # 삑 = 듣기 시작 (호출 직후 이미 말한 부분은 큐에 남아 있음)
        self._pressed()
        buf: list[np.ndarray] = []
        started, silent, t0 = False, 0, time.time()
        while True:
            item = self._typed()
            if item is not None:  # 듣는 중에 입력창/빠른 실행을 씀 → 녹음은 버림
                io.emit("level", 0.0)
                self._flush()
                return "" if item is CANCEL else item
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

    def listen(self):
        """io.listen 자리에 끼울 함수: 호출되고 명령을 들을 때까지 기다렸다가 그 문장을 반환.
        빠른 실행이면 문장 대신 [Call] 목록을 반환."""
        while True:
            io.emit("state", "idle")
            self.with_command = False
            text = self._wait_for_wake()
            hello = ""
            if text is None:
                self._greet()
                text = self._record_command()
            elif self.with_command:  # "캐런, ~해줘": 그날 첫 부름이면 인사만 한마디 곁들임
                from . import greeting

                hello = greeting.on_wake(full=False)
            if isinstance(text, tuple):  # 빠른 실행
                label, calls = text
                print(f"⚡ 빠른 실행: {label}", flush=True)
                io.emit("heard", f"⚡ {label}")
                io.emit("state", "thinking")
                return calls
            if text and self.on_text and self.on_text(text):
                print(f"👂 {text!r} → 자세히 보기", flush=True)
                continue
            if text:
                io.emit("state", "thinking")  # 글자 입력은 받아쓰기를 안 거쳐서 여기서 알림
            print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어.", flush=True)
            if text:
                io.emit("heard", text)
                if hello:
                    io.say(hello)
                return text
