"""강의 영상 시청 중 화면을 캡처해 슬라이드 장면만 모아 PDF로 만든다. 규칙 기반.

start_lecture_capture 로 백그라운드 캡처를 시작하고, stop_lecture_capture 로 끝내며 PDF를 만든다.
"""
from __future__ import annotations

import shutil
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

from ..config import ROOT, Config, load_config
from ..registry import ToolResult, tool
from .organize_files import _unique, resolve_course, resolve_course_smart


def _sig(img: Image.Image) -> np.ndarray:
    """장면 비교용 작은 흑백 서명."""
    return np.asarray(img.convert("L").resize((96, 54)), dtype="float32")


def _diff(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.abs(a - b).mean())


class SceneDetector:
    """멈춘 화면이면서 마지막 저장 장면과 충분히 다를 때만 '저장'하라고 알려준다."""

    def __init__(self, change_threshold: float, stable_threshold: float):
        self.change = change_threshold
        self.stable = stable_threshold
        self.prev: np.ndarray | None = None
        self.saved: np.ndarray | None = None

    def should_save(self, img: Image.Image) -> bool:
        cur = _sig(img)
        save = False
        if self.prev is not None and _diff(cur, self.prev) <= self.stable:
            if self.saved is None or _diff(cur, self.saved) > self.change:
                save = True
                self.saved = cur
        self.prev = cur
        return save


def _auto_crop_box(paths: list[Path]) -> tuple[int, int, int, int] | None:
    """여러 장면에서 '바뀐 적이 있는' 영역의 경계 상자. 주소창·사이드바처럼 계속 같은 부분은 잘라낸다."""
    if len(paths) < 3:
        return None
    with Image.open(paths[0]) as im0:
        W, H = im0.size
    s = 8  # 1/8 축소해서 계산
    stack = np.stack([np.asarray(Image.open(p).convert("L").resize((W // s, H // s)), dtype="float32") for p in paths])
    mask = stack.std(axis=0) > 6.0
    if mask.mean() < 0.02:
        return None
    rows, cols = np.where(mask.any(axis=1))[0], np.where(mask.any(axis=0))[0]
    pad = 8
    l, r = max(0, cols[0] * s - pad), min(W, (cols[-1] + 1) * s + pad)
    t, b = max(0, rows[0] * s - pad), min(H, (rows[-1] + 1) * s + pad)
    if (r - l) * (b - t) < 0.2 * W * H:  # 너무 작게 잡히면(커서만 움직인 경우 등) 자르지 않음
        return None
    return int(l), int(t), int(r), int(b)


class Capturer:
    def __init__(self, cfg: Config, out_pdf: Path, workdir: Path, region=None):
        c = cfg.capture
        self.interval = float(c.get("interval", 1.5))
        self.monitor = int(c.get("monitor", 1))
        self.region = region or c.get("region")
        self.auto_crop = bool(c.get("auto_crop", True))
        self.det = SceneDetector(float(c.get("change_threshold", 3.0)), float(c.get("stable_threshold", 1.0)))
        self.out_pdf = out_pdf
        self.workdir = workdir
        self.frames: list[Path] = []
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            import mss

            with mss.mss() as sct:
                if self.region:
                    l, t, w, h = self.region
                    box = {"left": l, "top": t, "width": w, "height": h}
                else:
                    box = sct.monitors[self.monitor]
                while not self._stop.is_set():
                    shot = sct.grab(box)
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    if self.det.should_save(img):
                        p = self.workdir / f"{len(self.frames) + 1:04d}.jpg"
                        img.save(p, quality=88)
                        self.frames.append(p)
                    self._stop.wait(self.interval)
        except Exception as e:  # 캡처 스레드가 조용히 죽지 않게
            self.error = f"{type(e).__name__}: {e}"

    def finish(self) -> ToolResult:
        self._stop.set()
        self._thread.join(timeout=10)
        if self.error:
            return ToolResult(f"앗, 캡처하다가 문제가 생겼어요: {self.error} (저장된 장면 {len(self.frames)}장은 {self.workdir}에 있어요)", ok=False)
        return frames_to_pdf(self.frames, self.out_pdf, self.workdir, self.auto_crop)


def frames_to_pdf(frames: list[Path], out_pdf: Path, workdir: Path, auto_crop: bool) -> ToolResult:
    """저장된 장면 이미지들을 PDF 한 개로 묶고 작업 폴더를 지운다."""
    if not frames:
        shutil.rmtree(workdir, ignore_errors=True)
        return ToolResult("저장된 장면이 없어요. 화면이 계속 바뀌었거나 캡처 시간이 너무 짧았어요.", ok=False)
    box = _auto_crop_box(frames) if auto_crop else None
    imgs = [Image.open(p).convert("RGB") for p in frames]
    if box:
        imgs = [im.crop(box) for im in imgs]
    out_pdf.parent.mkdir(parents=True, exist_ok=True)
    imgs[0].save(out_pdf, "PDF", save_all=True, append_images=imgs[1:], resolution=150.0)
    for im in imgs:
        im.close()
    shutil.rmtree(workdir, ignore_errors=True)
    return ToolResult(f"다 됐어요! 장면 {len(frames)}장을 PDF로 묶어 뒀어요:\n  {out_pdf}", changed=True)


class FrameCollector:
    """이미지를 직접 넣어 주는 캡처기 (화면 대신 크롬 스크린샷 등). 스레드 없음."""

    def __init__(self, cfg: Config, out_pdf: Path, workdir: Path):
        c = cfg.capture
        self.interval = float(c.get("interval", 1.5))
        self.det = SceneDetector(float(c.get("change_threshold", 3.0)), float(c.get("stable_threshold", 1.0)))
        self.out_pdf = out_pdf
        self.workdir = workdir
        self.frames: list[Path] = []
        self.last = 0.0

    def due(self) -> bool:
        return time.time() - self.last >= self.interval

    def feed(self, img: Image.Image) -> None:
        self.last = time.time()
        if self.det.should_save(img):
            self.workdir.mkdir(parents=True, exist_ok=True)
            p = self.workdir / f"{len(self.frames) + 1:04d}.jpg"
            img.save(p, quality=88)
            self.frames.append(p)

    def finish(self) -> ToolResult:
        return frames_to_pdf(self.frames, self.out_pdf, self.workdir, auto_crop=False)


_active: Capturer | None = None


@tool(
    name="start_lecture_capture",
    description=(
        "강의 영상을 보는 동안 화면을 자동 캡처하기 시작한다. 슬라이드가 바뀔 때만 저장하고, "
        "끝내면 PDF 강의자료로 만든다. '강의 캡처 시작', '캡처하면서 수강할게' 같은 요청."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 컴구, 알고리즘)"},
        "week": {"type": "integer", "description": "주차 번호(예: 13). 말하지 않았으면 생략."},
    },
    required=["course"],
)
def start_lecture_capture(course: str, week: int | None = None) -> ToolResult:
    global _active
    if _active is not None:
        return ToolResult("지금 이미 캡처하고 있어요. 끝내려면 '캡처 끝'이라고 말해 주세요.")
    cfg = load_config()
    c = resolve_course_smart(cfg, course)
    if c is None:
        names = ", ".join(x.name for x in cfg.courses)
        return ToolResult(f"'{course}'는 제가 모르는 과목이에요. 등록된 과목은 {names}예요.", ok=False)
    label = f"{week}주차" if week else time.strftime("%m%d_%H%M")
    out = _unique(cfg.semester_dir / c.folder / f"{c.name}_{label}_강의캡쳐.pdf")
    region, where = None, "모니터 전체"
    if not cfg.capture.get("region") and cfg.capture.get("mode", "window") == "window":
        from .. import winutil

        winutil.dpi_aware()
        w = winutil.find_lecture_window()
        if w:
            region, where = list(w.rect), "강의 창"
    _active = Capturer(cfg, out, ROOT / "data" / f"capture_{int(time.time())}", region=region)
    _active.start()
    return ToolResult(f"{c.name} {label} 캡처를 시작했어요 ({where}). 끝나면 '캡처 끝'이라고 말해주세요.")


@tool(
    name="stop_lecture_capture",
    description="진행 중인 강의 화면 캡처를 끝내고 캡처한 장면들을 PDF로 저장한다. '캡처 끝', '그만 찍어', 'PDF로 만들어줘'.",
)
def stop_lecture_capture() -> ToolResult:
    global _active
    if _active is None:
        return ToolResult("지금 캡처하고 있는 건 없어요.")
    cap, _active = _active, None
    return cap.finish()


def shutdown() -> str | None:
    """프로그램 종료 시 캡처가 남아 있으면 PDF까지 마무리."""
    global _active
    if _active is None:
        return None
    cap, _active = _active, None
    return cap.finish().text
