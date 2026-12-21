"""강의 영상 캡처: 과목·주차를 받아 그 주차 동영상을 모두 10초 간격으로 캡처해 PDF 한 권으로 만든다.

- 영상을 멈춘 채 Panopto 플레이어의 '10초 앞으로'(Skip forward 10 seconds) 버튼을 눌러 가며 한 장씩 찍는다.
  버튼이 안 먹으면 그 자리에서 영상 시간을 10초 옮긴다.
- 그림은 <video> 원본 해상도로 받는다(안 되면 화면의 영상 칸 스크린샷). 바로 앞 장과 거의 같은 장면은 빼서
  같은 슬라이드가 수십 장 반복되지 않게 한다 ([capture] week_dedupe = false 면 10초마다 전부 남김).
- PDF: 표지(과목·주차·영상 목록) + A4 가로 한 장에 한 장면, 위에 영상 제목, 아래에 영상 속 시각과 쪽 번호.
- 시청·사캠 확인과 동시에 돌 수 있게 별도 크롬 프로필('capture')을 쓴다. 창은 새 가상 데스크톱에 띄운다.
"""
from __future__ import annotations

import base64
import io
import re
import shutil
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from ...config import ROOT, Course, load_config
from ...lms.browser import LoggedOut, ensure_login, is_closed_error, open_context, save_cookies
from ...winutil import go_desktop, new_desktop
from ..lms_download import _open_course  # noqa: F401
from .panopto import click_signin, press_play, read_player_state
from .videos import _ROWS_JS, Video
from .watcher import Watcher

FWD = "[title='Skip forward 10 seconds']"
PAUSE = "#playbackControls .play-pause[title='Pause'], .play-pause[title='Pause']"

# 가장 큰 <video>를 원본 해상도로 그린다 (화면에 작게 보여도 선명하게)
_FRAME_JS = r"""() => {
    const vs = [...document.querySelectorAll('video')].filter(v => v.videoWidth > 0);
    if (!vs.length) return null;
    const v = vs.sort((a, b) => b.videoWidth * b.videoHeight - a.videoWidth * a.videoHeight)[0];
    const c = document.createElement('canvas');
    c.width = v.videoWidth; c.height = v.videoHeight;
    c.getContext('2d').drawImage(v, 0, 0);
    return c.toDataURL('image/jpeg', 0.92);
}"""
_TIME_JS = r"""() => { const v = document.querySelector('video');
    return v ? {t: v.currentTime, d: v.duration, seeking: v.seeking, ready: v.readyState, paused: v.paused} : null }"""

A4 = (1754, 1240)  # A4 가로, 150dpi


def _font(size: int, bold: bool = False):
    for name in (("malgunbd.ttf", "malgun.ttf") if bold else ("malgun.ttf",)):
        try:
            return ImageFont.truetype(f"C:/Windows/Fonts/{name}", size)
        except OSError:
            continue
    return ImageFont.load_default()


def _mmss(t: float) -> str:
    t = int(t)
    return f"{t // 3600}:{t % 3600 // 60:02d}:{t % 60:02d}" if t >= 3600 else f"{t // 60}:{t % 60:02d}"


def _sig(img: Image.Image) -> np.ndarray:
    return np.asarray(img.convert("L").resize((96, 54)), dtype="float32")


class WeekCapturer(Watcher):
    """Watcher의 로그인·팝업 처리를 그대로 쓰고, 재생 대신 '멈춤 + 10초 건너뛰기 + 찍기'를 한다."""

    def __init__(self, course: Course, week: int):
        cfg = load_config()
        super().__init__(course, week, mute=True, own_desktop=bool(cfg.watch.get("new_desktop", True)))
        self.cfg = cfg
        self.dedupe = bool(cfg.capture.get("week_dedupe", True))
        self.threshold = float(cfg.capture.get("change_threshold", 3.0))
        self.work = ROOT / "data" / f"weekcap_{int(time.time())}"
        self.shots: list[tuple[str, float, Path]] = []  # (영상 제목, 영상 속 초, 그림)
        self.taken = 0  # 찍은 장 수 (중복 포함)
        self.videos: list[Video] = []
        self.out: Path | None = None
        self.result_text = ""

    @property
    def label(self) -> str:
        return f"{self.course.name} {self.week}주차"

    def status(self) -> str:
        head = f"{self.label} 영상 캡처: {self.done}/{self.total}개 끝, 장면 {len(self.shots)}장"
        if self.current:
            if self.pos and self.pos[1] > 0:
                head += f", 지금 '{self.current}' {_mmss(self.pos[0])}/{_mmss(self.pos[1])}"
            else:
                head += f", 지금 '{self.current}' 플레이어 기다리는 중"
        return head

    def summary(self) -> str:
        if self.logged_out:
            return "\n".join(x for x in (self.logged_out, self.result_text) if x)
        return self.result_text or f"{self.label} 캡처를 못 했어. " + (self.log[-1] if self.log else "")

    @property
    def failed(self) -> bool:
        return bool(self.logged_out) or self.out is None or any(x.startswith(("실패:", "오류:")) for x in self.log)

    # ---- 스레드 본체 ----
    def _run(self) -> None:
        args = ["--autoplay-policy=no-user-gesture-required", "--mute-audio"]
        home = None
        try:
            if self.own_desktop:
                self.desk, home = new_desktop()
            try:
                cm = open_context(headless=False, args=args, profile="capture")
                ctx = cm.__enter__()
            finally:
                if self.own_desktop:
                    go_desktop(home)
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self.attach(ctx, page)
                if not ensure_login(page):
                    self.log.append("오류: 사이버캠퍼스 로그인 실패")
                    return
                if not self._open(page, self.course):
                    self.log.append(f"오류: 강의실에서 '{self.course.name}'을 못 찾았어.")
                    return
                rows = [r for r in page.evaluate(_ROWS_JS)
                        if r["badge"] == "동영상" and r["id"] and r["week"] and int(r["week"]) == self.week]
                self.videos = [Video(r["id"], self.week, r["title"], 0, datetime.now(), datetime.now()) for r in rows]
                self.total = len(self.videos)
                if not self.videos:
                    self.log.append(f"{self.week}주차에는 동영상이 없어.")
                    return
                self.work.mkdir(parents=True, exist_ok=True)
                for v in self.videos:
                    if self._stop.is_set():
                        break
                    self._open(page, self.course)
                    self.current = v.title
                    ok, why = self._capture_one(ctx, page, v)
                    self.log.append(f"{'완료' if ok else '실패'}: {v.title}{'' if ok else ' (' + why + ')'}")
                    self.done += ok
                self.current = None
            finally:
                cm.__exit__(None, None, None)
        except LoggedOut:
            self._report_logout("영상 캡처")
        except Exception as e:
            if is_closed_error(e):
                self._report_closed("영상 캡처")
            else:
                self.log.append(f"오류: {type(e).__name__}: {e}")
        finally:
            self.current = None
            self._close_desk()
            try:
                self._make_pdf()
            except Exception as e:
                self.log.append(f"오류: PDF 만들기 실패 {type(e).__name__}: {e}")
                self.result_text = f"{self.label} 캡처는 했는데 PDF를 못 만들었어. (그림은 {self.work})"
            self.finished = True
            if self.on_end:
                try:
                    self.on_end(self.summary())
                except Exception:
                    pass

    def _wait_player(self, ctx, page) -> object | None:
        """영상이 재생 가능한 상태(<video> 길이를 앎)가 될 때까지 로그인·재생 버튼 처리. Panopto 프레임을 돌려줌."""
        handled: set = set()
        tries: dict = {}
        clicks, last_click, last_play = 0, 0.0, 0.0
        end = time.time() + 180
        self._stop.wait(5)
        while time.time() < end and not self._stop.is_set():
            self._check_login(page)
            self._dismiss_modal(page)
            if self._handle_popups(ctx, page, handled, tries):
                last_click, clicks = 0.0, min(clicks, 2)
            st, frame = read_player_state(page)
            if st and frame:
                tm = frame.evaluate(_TIME_JS)
                if tm and tm.get("d") and tm["d"] > 0:
                    try:
                        save_cookies(ctx)
                    except Exception:
                        pass
                    return frame
                if st["paused"] and time.time() - last_play > 5:  # <video>는 재생을 한 번 눌러야 생긴다
                    last_play = time.time()
                    press_play(frame)
            elif clicks < 4 and time.time() - last_click > 25 and click_signin(page):
                clicks += 1
                last_click = time.time()
                self.log.append(f"Panopto 'sign in' 버튼 누름 ({clicks}번째)")
            self._stop.wait(2)
        return None

    def _settle(self, frame, after: float | None, timeout: float = 6.0) -> dict | None:
        """건너뛰기 뒤 영상 위치가 바뀌고 그림이 준비될 때까지 기다린다."""
        end = time.time() + timeout
        tm = None
        moved_at = None
        while time.time() < end:
            tm = frame.evaluate(_TIME_JS)
            moved = tm and not tm["seeking"] and (after is None or tm["t"] > after + 0.5)
            if moved:
                moved_at = moved_at or time.time()
                # 멈춘 영상은 readyState가 2로 안 오를 때가 있어 오래 기다리지 않는다 (그림은 _grab이 까만지 확인)
                if tm["ready"] >= 2 or time.time() - moved_at > 1.0:
                    time.sleep(0.25)  # 디코딩된 그림이 화면에 올라올 시간
                    return frame.evaluate(_TIME_JS)
            time.sleep(0.1)
        return tm

    def _pause(self, frame) -> None:
        btn = frame.locator(PAUSE)
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=3_000)
        except Exception:
            pass
        try:
            frame.evaluate("() => { const v = document.querySelector('video'); if (v) v.pause(); }")
        except Exception:
            pass

    def _grab(self, frame) -> Image.Image | None:
        for _ in range(3):
            img = None
            try:
                url = frame.evaluate(_FRAME_JS)
                if url:
                    img = Image.open(io.BytesIO(base64.b64decode(url.split(",", 1)[1]))).convert("RGB")
            except Exception:
                img = None  # 보안 제한(tainted canvas) 등 → 화면 스크린샷으로
            if img is None:
                try:
                    png = frame.locator("video").first.screenshot(timeout=5_000)
                    img = Image.open(io.BytesIO(png)).convert("RGB")
                except Exception:
                    img = None
            if img is not None and np.asarray(img.convert("L").resize((64, 36))).mean() > 4:  # 까만 화면이면 다시
                return img
            time.sleep(0.6)
        return img

    def _capture_one(self, ctx, page, v: Video) -> tuple[bool, str]:
        self.pos = None
        page.locator(f"#{v.row_id} [data-act=titleDetailContents]").click(timeout=10_000)
        frame = self._wait_player(ctx, page)
        if frame is None:
            return False, "영상 플레이어가 뜨지 않음"
        self._pause(frame)
        frame.evaluate("() => { const v = document.querySelector('video'); v.currentTime = 0; }")  # 이어보기 위치 무시
        tm = self._settle(frame, None)
        last_sig: np.ndarray | None = None
        stuck = 0
        while not self._stop.is_set() and tm:
            self._check_login(page)
            t, d = tm["t"], tm["d"] or 0
            self.pos = (t, d)
            if not tm["paused"]:
                self._pause(frame)
            img = self._grab(frame)
            if img is not None:
                self.taken += 1
                sig = _sig(img)
                if not self.dedupe or last_sig is None or float(np.abs(sig - last_sig).mean()) > self.threshold:
                    p = self.work / f"{len(self.shots) + 1:05d}.jpg"
                    img.save(p, quality=90)
                    self.shots.append((v.title, t, p))
                    last_sig = sig
            if d and t >= d - 1.0:
                break
            try:  # 멈춰 있으면 컨트롤 바가 숨어서 진짜 클릭은 막힌다 → 버튼에 클릭 이벤트를 직접 보냄
                frame.locator(FWD).first.dispatch_event("click", timeout=2_000)
            except Exception:
                pass
            nt = self._settle(frame, t, timeout=3.0)
            if not nt or nt["t"] <= t + 0.5:  # 버튼이 안 먹음 → 직접 10초 옮김
                frame.evaluate(f"() => {{ const v = document.querySelector('video'); v.currentTime = {min(t + 10, d)}; }}")
                nt = self._settle(frame, t)
                stuck = stuck + 1 if not nt or nt["t"] <= t + 0.5 else 0
                if stuck >= 3:
                    return False, f"{_mmss(t)}에서 더 넘어가지 않음"
            tm = nt
        return (not self._stop.is_set()), "중지됨" if self._stop.is_set() else ""

    # ---- PDF ----
    def _make_pdf(self) -> None:
        if not self.shots:
            shutil.rmtree(self.work, ignore_errors=True)
            if not self.result_text:
                self.result_text = f"{self.label} 캡처한 장면이 없어. " + (self.log[-1] if self.log else "")
            return
        from ..organize_files import _unique

        W, H = A4
        green, ink, dim = (34, 139, 84), (30, 34, 32), (130, 138, 134)
        f_title, f_big, f_mid, f_small = _font(64, True), _font(40, True), _font(28), _font(22)
        pages: list[Image.Image] = []

        cover = Image.new("RGB", A4, "white")
        dr = ImageDraw.Draw(cover)
        dr.rectangle([0, 0, W, 18], fill=green)
        dr.text((110, 300), self.course.name, font=f_title, fill=ink)
        dr.text((110, 395), f"{self.week}주차 강의 영상 캡처", font=f_big, fill=green)
        y = 520
        for v in self.videos:
            n = sum(1 for s in self.shots if s[0] == v.title)
            dr.text((130, y), f"•  {v.title}   ({n}장)", font=f_mid, fill=ink)
            y += 52
        dr.text((110, H - 130), f"{datetime.now():%Y-%m-%d} · Karen · 10초 간격 캡처"
                + (" (같은 장면은 한 장만)" if self.dedupe else ""), font=f_small, fill=dim)
        pages.append(cover)

        top, bottom, side = 90, 80, 70
        box_w, box_h = W - 2 * side, H - top - bottom
        total = len(self.shots)
        for i, (title, t, p) in enumerate(self.shots, 1):
            pg = Image.new("RGB", A4, "white")
            dr = ImageDraw.Draw(pg)
            dr.rectangle([0, 0, W, 8], fill=green)
            dr.text((side, 30), f"{self.course.name} · {self.week}주차 · {title}", font=f_small, fill=dim)
            with Image.open(p) as im:
                im = im.convert("RGB")
                s = min(box_w / im.width, box_h / im.height)
                im = im.resize((int(im.width * s), int(im.height * s)), Image.LANCZOS)
                x0, y0 = (W - im.width) // 2, top + (box_h - im.height) // 2
                dr.rectangle([x0 - 1, y0 - 1, x0 + im.width, y0 + im.height], outline=(220, 224, 222))
                pg.paste(im, (x0, y0))
            dr.text((side, H - 55), f"▶ {_mmss(t)}", font=f_small, fill=green)
            pn = f"{i} / {total}"
            dr.text((W - side - dr.textlength(pn, font=f_small), H - 55), pn, font=f_small, fill=dim)
            pages.append(pg)

        safe = re.sub(r'[\\/:*?"<>|]+', "_", self.course.name)
        out = _unique(self.cfg.semester_dir / self.course.folder / f"{safe}_{self.week}주차_강의캡처.pdf")
        out.parent.mkdir(parents=True, exist_ok=True)
        pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150.0)
        for pg in pages:
            pg.close()
        shutil.rmtree(self.work, ignore_errors=True)
        self.out = out
        fails = [x for x in self.log if x.startswith("실패:")]
        head = (f"{self.label} 캡처 끝! 영상 {self.done}/{self.total}개, 장면 {total}장 PDF로 만들었어."
                if self.done == self.total else
                f"{self.label} 캡처를 일부만 했어 ({self.done}/{self.total}개). 찍은 {total}장은 PDF로 만들었어.")
        self.result_text = "\n".join([head, f"  {out}", *fails])


# ---- 음성 도구 ----
from ...registry import ToolResult, tool  # noqa: E402

_active: WeekCapturer | None = None


def active() -> WeekCapturer | None:
    return _active if _active is not None and _active.running else None


@tool(
    name="capture_lecture_week",
    description=(
        "강의 영상 캡처: 특정 과목의 특정 주차 동영상을 모두 처음부터 끝까지 10초 간격으로 캡처해 "
        "PDF 한 권으로 만들어 그 과목 폴더에 넣는다 (영상을 보는 게 아니라 건너뛰며 찍음). "
        "'컴구 13주차 영상 캡처', '블체프 5주차 캡처해서 PDF로'."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 컴구, 블체프)"},
        "week": {"type": "integer", "description": "주차 번호(예: 13)"},
    },
    required=["course", "week"],
)
def capture_lecture_week(course: str, week: int) -> ToolResult:
    global _active
    from ... import history
    from ... import io as kio
    from ...lms.auth import get_credentials
    from ..organize_files import resolve_course, resolve_course_smart

    if active():
        return ToolResult("이미 캡처하고 있거든. " + _active.status())
    cfg = load_config()
    c = resolve_course_smart(cfg, course or "")
    if c is None:
        return ToolResult(f"'{course}'는 내가 모르는 과목인데? 등록된 과목은 {', '.join(x.name for x in cfg.courses)}야.",
                          ok=False)
    try:
        week = int(week)
    except (TypeError, ValueError):
        return ToolResult("몇 주차인지 숫자로 말해 줘. 예: '컴구 13주차 캡처'", ask=True)
    if get_credentials() is None:
        return ToolResult("사캠 계정이 저장 안 돼 있어. 터미널에서 `python -m karen.lms setpw` 먼저 해 줘.", ok=False)
    _active = w = WeekCapturer(c, week)
    started = time.time()

    def on_end(msg: str) -> None:
        history.record("capture_lecture_week", {"course": c.name, "week": week}, not w.failed, msg, time.time() - started)
        if w.failed:
            kio.error(msg, doc=w.detail_doc())
        else:
            kio.say(msg)
        if w.out:
            kio.emit("link", str(w.out))

    w.on_end = on_end
    w.start()
    return ToolResult(f"{c.name} {week}주차 영상을 10초 간격으로 캡처할게. 끝나면 PDF 어디 있는지 알려 줄게.")


def stop() -> str | None:
    w = active()
    if w is None:
        return None
    w.stop()
    return "영상 캡처 멈췄어. " + (w.summary() if w.finished else "")
