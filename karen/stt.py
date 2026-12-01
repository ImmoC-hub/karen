"""음성 입력: 마이크 녹음 + 로컬 Whisper(faster-whisper)."""
from __future__ import annotations

import os

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")  # Windows 심볼릭링크 경고 숨김

from pathlib import Path  # noqa: E402

import numpy as np  # noqa: E402

from .config import ROOT, Config  # noqa: E402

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


CMD_CLIPS = ROOT / "data" / "cmd_clips"  # 명령 녹음 + 받아쓴 글 — 나중에 모델 비교/조정할 때 씀
KEEP_CMD_CLIPS = 200


def prepare(audio: np.ndarray, block: int = 800) -> np.ndarray:
    """명령 녹음 다듬기: 앞뒤 조용한 부분을 잘라내고(0.3초 여유) 소리 크기를 일정하게 맞춤.
    Whisper는 조용한 구간에서 힌트 문장을 지어내기 쉽고, 이 노트북 마이크는 소리가 작게 들어옴(rms 0.01~0.03)."""
    if audio.size < block * 4:
        return audio
    n = audio.size // block
    rms = np.sqrt(np.mean(audio[: n * block].reshape(n, block) ** 2, axis=1))
    thr = max(0.006, float(np.percentile(rms, 20)) * 2.5)
    loud = np.flatnonzero(rms >= thr)
    if loud.size:
        # 끝은 넉넉히: 받침/끝소리('끝'의 ㅌ)는 작아서 0.3초만 두면 "캡처 끈"으로 잘렸음
        a = max(0, loud[0] - int(0.3 * SAMPLE_RATE / block))
        b = min(n, loud[-1] + 1 + int(0.6 * SAMPLE_RATE / block))
        audio = audio[a * block: b * block]
    level = float(np.sqrt(np.mean(audio ** 2))) or 1e-6
    gain = min(8.0, 0.06 / level)  # 목표 rms 0.06, 잡음만 키우지 않게 최대 8배
    return np.clip(audio * max(1.0, gain), -1.0, 1.0).astype("float32")


_JOSA = {"을", "를", "이", "가", "은", "는", "의", "도", "로", "만", "에", "와", "과", "랑",
         "으로", "에서", "부터", "까지", "하고", "이랑"}


def fix_terms(text: str, terms: list[str]) -> str:
    """받아쓴 글에서 과목명과 비슷하게 틀린 부분을 바로잡음 ("시스템 프로그레밍" → "시스템프로그래밍").
    띄어쓰기를 무시하고 1~3어절씩 비교, 뒤에 붙은 조사(1~2글자)는 그대로 둠. 4글자 이상 이름만 (짧으면 오교정 위험)."""
    import difflib

    terms = sorted({t for t in terms if len(t.replace(" ", "")) >= 4}, key=len, reverse=True)
    if not terms or not text:
        return text
    words = text.split()
    out: list[str] = []
    i = 0
    while i < len(words):
        best = None  # (점수, 어절 수, 바꿀 글)
        for n in (4, 3, 2, 1):
            if i + n > len(words):
                continue
            chunk = "".join(words[i:i + n])
            core = chunk.rstrip(",.!?~")
            punct = chunk[len(core):]
            for cut in (0, 1, 2):  # 조사 떼어 보기 (실제 조사일 때만: "알고리듬"의 '듬'을 떼면 "알고리즘듬"이 됨)
                head, tail = (core[:-cut], core[-cut:]) if cut else (core, "")
                if len(head) < 3 or (tail and tail not in _JOSA):
                    continue
                for t in terms:
                    key = t.replace(" ", "")
                    if abs(len(head) - len(key)) > 1:
                        continue
                    r = difflib.SequenceMatcher(None, head, key).ratio()
                    if r >= 0.8 and (best is None or r > best[0]):
                        best = (r, n, t + tail + punct)
        if best:
            out.append(best[2])
            i += best[1]
        else:
            out.append(words[i])
            i += 1
    return " ".join(out)


class _OVWhisper:
    """OpenVINO GenAI Whisper (Intel 내장 GPU). 이 노트북에서 large-v3-turbo가 클립당 약 0.2초
    (CPU faster-whisper small 은 1.3초+). GPU에선 빔 탐색이 안 돼서 greedy + 반복 억제."""

    def __init__(self, path: Path, device: str):
        import openvino_genai as ov_genai

        self.pipe = ov_genai.WhisperPipeline(str(path), device)

    def transcribe(self, audio: np.ndarray, language: str, prompt: str | None) -> str:
        cfg = self.pipe.get_generation_config()  # 매번 새 사본 (pickle/copy 안 됨)
        cfg.language = f"<|{language}|>"
        cfg.task = "transcribe"
        cfg.repetition_penalty = 1.2  # 없으면 잡음에서 "뱅뱅뱅뱅…" 무한 반복이 실제로 나옴
        cfg.max_new_tokens = int(min(220, 20 + 10 * audio.size / SAMPLE_RATE))
        if prompt:
            cfg.initial_prompt = prompt
        return self.pipe.generate(audio.tolist(), cfg).texts[0].strip()


class Transcriber:
    """두 모델을 씀.
    - 호출어('캐런' 대기, strict=True): faster-whisper(cfg.stt_model, CPU). 말소리가 아닐 확률(no_speech_prob)로
      힌트 베끼기 환각을 거르는데, OpenVINO 쪽은 이 값을 안 줘서 여기선 못 씀.
    - 명령 받아쓰기: [stt] command_model (기본 OpenVINO large-v3-turbo, 내장 GPU). 없거나 실패하면 위 모델로."""

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._model = None
        self._cmd = None  # _OVWhisper 또는 False(못 씀)
        # 과목명/줄임말을 힌트로 줘서 "컴구", "시프" 같은 말을 더 잘 알아듣게 함
        words: list[str] = []
        for c in cfg.courses:
            words += [c.name, *c.aliases]
        self.terms = list(dict.fromkeys(words))
        self.prompt = (
            "다운로드 폴더 강의자료 정리, 취소, 사캠 자료 받아줘, 캡처 시작, 캡처 끝, "
            "강의 틀어줘, 영상 봐줘, 시청 상태, 시청 그만, 주차, "
        ) + ", ".join(self.terms)

    def _load(self):
        if self._model is None:
            from faster_whisper import WhisperModel

            print(f"(음성 모델 '{self.cfg.stt_model}' 불러오는 중... 처음엔 내려받느라 오래 걸려요)")
            self._model = WhisperModel(self.cfg.stt_model, device="cpu", compute_type="int8")
        self._load_cmd()
        return self._model

    def _load_cmd(self):
        if self._cmd is None:
            opts = self.cfg.stt
            name = opts.get("command_model", "data/stt/whisper-large-v3-turbo-int8-ov")  # "" 이면 안 씀
            path = (Path(name) if Path(name).is_absolute() else ROOT / name) if name else None
            device = opts.get("device", "GPU")
            if path is None or not (path / "openvino_encoder_model.xml").exists():
                self._cmd = False
            else:
                try:
                    print(f"(명령 음성 모델 '{path.name}' 를 {device}에 올리는 중...)")
                    self._cmd = _OVWhisper(path, device)
                except Exception as e:  # 드라이버/장치 문제 → CPU 모델로
                    print(f"(명령 음성 모델을 못 불러와서 '{self.cfg.stt_model}' 로 받아써요: {e})")
                    self._cmd = False
        return self._cmd

    def transcribe(self, audio: np.ndarray, prompt: str | None = None, beam_size: int = 5,
                   strict: bool = False, info: list | None = None, save: bool = True, steady: bool = False) -> str:
        """strict: 말소리가 아닐 확률이 높거나 자신 없는 구간은 버림 (호출어 감지용, 잡음 환각 방지).
        info 를 주면 구간마다 (글, no_speech_prob, avg_logprob, 통과했나) 를 담아 줌 (호출어 로그용)."""
        if audio.size < SAMPLE_RATE * 0.3:  # 0.3초 미만은 무시
            return ""
        if not strict:
            return self._command(audio, self.prompt if prompt is None else (prompt or None), beam_size, save)
        return self._small(audio, prompt, beam_size, strict, info, steady)

    def _command(self, audio: np.ndarray, prompt: str | None, beam_size: int, save: bool) -> str:
        clean = prepare(audio)
        cmd = self._load_cmd()
        if cmd:
            text = cmd.transcribe(clean, self.cfg.stt_language, prompt)
        else:
            text = self._small(clean, prompt if prompt is not None else "", beam_size, False, None)
        text = fix_terms(text, self.terms)
        if save:
            _save_cmd_clip(audio, text)
        return text

    def _small(self, audio: np.ndarray, prompt: str | None, beam_size: int, strict: bool,
               info: list | None, steady: bool = False) -> str:
        segments, _ = self._load().transcribe(
            audio,
            language=self.cfg.stt_language,
            initial_prompt=self.prompt if prompt is None else (prompt or None),
            vad_filter=not strict,  # 호출어는 이미 소리 크기로 잘라 옴. VAD가 짧은 '캐런'을 통째로 지우는 경우가 있어 끔
            beam_size=beam_size,
            # steady(호출어 확인): 자신 없으면 무작위로 다시 뽑는 기능을 끔 (그때 힌트를 베낀 말이 나오고, 같은 소리도 매번 결과가 바뀜)
            **({"temperature": 0.0} if steady else {}),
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


def _save_cmd_clip(audio: np.ndarray, text: str) -> None:
    """명령 녹음을 받아쓴 글과 함께 남김 (data/cmd_clips/시각.wav + 같은 이름 .txt). 틀린 걸 .txt에서 고쳐 두면
    나중에 모델 비교/조정의 정답으로 쓸 수 있음. 최근 KEEP_CMD_CLIPS 개만."""
    import time
    import wave

    try:
        CMD_CLIPS.mkdir(parents=True, exist_ok=True)
        stem = CMD_CLIPS / time.strftime("%m%d_%H%M%S")
        with wave.open(str(stem.with_suffix(".wav")), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(SAMPLE_RATE)
            w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())
        stem.with_suffix(".txt").write_text(text, encoding="utf-8")
        for old in sorted(CMD_CLIPS.glob("*.wav"))[:-KEEP_CMD_CLIPS]:
            old.unlink(missing_ok=True)
            old.with_suffix(".txt").unlink(missing_ok=True)
    except OSError:
        pass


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
        print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어.", flush=True)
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
        print(f"👂 들은 말: {text!r}" if text else "👂 아무 말도 못 들었어.")
        return text

    return listen
