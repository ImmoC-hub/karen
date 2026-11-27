"""사이버캠퍼스 '강의수강'의 미완료 동영상을 차례로 끝까지 재생한다. 규칙 기반(Playwright).

- 대상: [동영상] 항목 중 아직 '완료'가 아니고, 오늘이 학습 기간 안에 있는 것만. 기간 전·후 영상은 건너뛴다.
- 영상은 Panopto 임베드다. Panopto가 사캠 SSO 로그인 팝업을 띄우면 저장된 계정으로 처리한다.
- 정상 속도(1배속)로 재생한다. 진도 인정은 실제 시청 시간 기준이므로 빨리 감지 않는다.
- 백그라운드 스레드에서 돌고, 화면에 보이는 크롬 창으로 재생한다(헤드리스는 재생·진도 기록이 불안정).
  [watch] new_desktop(기본 true)이면 새 가상 데스크톱을 만들어 그 위에서 크롬을 켜고, 사용자는 원래 데스크톱에 남긴다.
- 과목을 안 말하면 등록된 모든 과목의 미완료 영상을 차례로 본다.
- capture=True면 영상마다 슬라이드 PDF를 만든다. 모니터를 찍지 않고 크롬에게 Panopto 영역 그림을 받으므로
  창이 다른 가상 데스크톱에 있거나 가려져 있어도 된다.
- 같은 크롬 프로필을 쓰므로 시청 중에는 lms_download 를 할 수 없다.
"""
from __future__ import annotations

import io
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime

from PIL import Image

from ..config import Course, load_config
from ..lms.auth import get_credentials
from ..lms.browser import ensure_login, open_context, save_cookies
from ..registry import ToolResult, tool
from ..winutil import new_desktop, previous_desktop
from .lms_download import _open_course
from .organize_files import resolve_course

_PERIOD = re.compile(r"(\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2}) ~ (\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2})")
_MINUTES = re.compile(r"(\d+)분(?:\s*\d+초)?\s*/\s*(\d+)분")  # '3분/23분', '6분 12초 / 23분'

_ROWS_JS = r"""() => [...document.querySelectorAll('li.learningRow')].map(r => ({
    id: r.id, week: r.dataset.weekno, state: r.dataset.state,
    badge: ((r.querySelector('.badge')||{}).innerText||'').trim(),
    title: ((r.querySelector('[data-act=titleDetailContents]')||{}).innerText||'').trim(),
    text: r.innerText.replace(/\s+/g, ' ')}))"""

# 재생 상태: <video>가 있으면 그걸, 없으면(Panopto는 재생 전엔 <video>를 안 만든다) 플레이어 화면의 시간 표시로 읽는다
_VIDEO_JS = r"""() => {
    const v = document.querySelector('video');
    if (v && v.duration > 0) return {t: v.currentTime, d: v.duration, paused: v.paused, ended: v.ended};
    const player = document.querySelector('#player');
    if (!player) return null;
    const td = document.querySelector('#playbackControls .time-display') || document.querySelector('.time-display');
    const sec = s => (s || '').trim().split(':').reduce((a, x) => a * 60 + (+x || 0), 0);
    const t = sec(td && td.querySelector('.elapsed') && td.querySelector('.elapsed').innerText);
    const d = sec(td && td.querySelector('.duration') && td.querySelector('.duration').innerText);
    const pp = document.querySelector('#playbackControls .play-pause');
    const paused = player.classList.contains('is-splash') || !pp || (pp.title || '').toLowerCase() === 'play';
    return {t: t, d: d, paused: paused, ended: d > 0 && t >= d};
}"""

# Panopto 재생 버튼들. 'Play' 상태인 것만 누르므로 재생 중인 영상을 멈추지 않는다
_PLAY_BUTTONS = (
    "#playIconContainer",
    "#splashPlayIconContainer .play",
    "#playbackControls .play-pause[title='Play']",
)

_PLAY_JS = r"""() => { const v = document.querySelector('video'); if (v) { v.play().catch(() => {}); } }"""

# 사캠이 화면 안에 띄우는 팝업(부트스트랩 모달, customModal 등)과 누를 버튼
_MODAL_SEL = ".modal.show, .modal[style*='display: block'], .swal2-popup, .customModal"
_MODAL_BTN = r"^\s*(확인|닫기|예|재시도|다시 ?시도|OK)\s*$"
_MODAL_JS = r"""() => {
    const vis = e => e && e.offsetParent !== null && getComputedStyle(e).visibility !== 'hidden';
    for (const m of document.querySelectorAll(%s)) {
        if (!vis(m)) continue;
        const b = [...m.querySelectorAll('button, a.btn')].find(b => vis(b) && /%s/.test(b.innerText));
        if (b) return {text: m.innerText.replace(/\s+/g, ' ').trim(), btn: b.innerText.trim()};
    }
    return null }""" % (repr(_MODAL_SEL), _MODAL_BTN.replace("/", r"\/"))


@dataclass
class Video:
    row_id: str
    week: int
    title: str
    total_min: int
    start: datetime
    end: datetime


def _dt(y: str, mo: str, d: str, h: str, mi: str) -> datetime:
    return datetime(2000 + int(y), int(mo), int(d), int(h), int(mi))


def list_videos(page, week: int | None = None, now: datetime | None = None) -> tuple[list[Video], list[str]]:
    """(볼 영상, 기간 밖이라 건너뛴 영상 설명) 반환."""
    now = now or datetime.now()
    todo: list[Video] = []
    skipped: list[str] = []
    for r in page.evaluate(_ROWS_JS):
        if r["badge"] != "동영상" or not r["id"] or not r["week"] or r["state"] == "F":
            continue
        if week is not None and int(r["week"]) != week:
            continue
        m = _PERIOD.search(r["text"])
        if not m:
            continue
        start, end = _dt(*m.groups()[:5]), _dt(*m.groups()[5:])
        mins = _MINUTES.search(r["text"])
        v = Video(r["id"], int(r["week"]), r["title"], int(mins.group(2)) if mins else 0, start, end)
        if now < start:
            skipped.append(f"{v.week}주차 {v.title} (기간 {start:%m/%d}부터)")
        elif now > end:
            skipped.append(f"{v.week}주차 {v.title} (기간 {end:%m/%d}에 끝남)")
        else:
            todo.append(v)
    return todo, skipped


def select_cnu(popup) -> None:
    """SSO 폼의 '소속대학 선택'에서 충남대학교를 고른다.
    클릭 처리는 <a> 안의 이름 칸(span.clickUniv)에만 걸려 있어서 <a> 가운데(로고)를 누르면 선택이 안 된다."""
    popup.locator(".btn_univ_select").first.click(timeout=5_000)
    univ = popup.locator(".clickUniv[data-univno='CNU']").first
    univ.wait_for(state="visible", timeout=10_000)  # 목록은 열린 뒤 API로 채워진다
    univ.click(timeout=5_000)
    popup.wait_for_function("() => document.loginForm && document.loginForm.univ_no.value", timeout=5_000)


def _sso_login(popup) -> str | None:
    """Panopto가 띄운 사캠 SSO 로그인 팝업을 저장된 계정으로 처리. 성공하면 None, 아니면 이유."""
    try:
        popup.wait_for_load_state("domcontentloaded", timeout=10_000)
        form = popup.locator("form[name=loginForm]")
        if not form.count() or not form.first.is_visible():
            return "로그인 폼 없음"  # 세션이 살아 있어 바로 넘어가는 경우
        creds = get_credentials()
        if creds is None:
            return "저장된 계정 없음"
        select_cnu(popup)
        popup.locator("#user_id").fill(creds[0])
        popup.locator("#user_password").fill(creds[1])
        form.locator("button[type=submit]").first.click()
        return None
    except Exception as e:
        return f"{type(e).__name__}: {str(e).splitlines()[0][:80]}"


def _press_play(frame) -> str | None:
    """Panopto 플레이어의 재생 버튼을 누른다. 누른 버튼 이름, 없으면 <video>.play() 시도 후 None."""
    for sel in _PLAY_BUTTONS:
        btn = frame.locator(sel)
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=3_000)
                return sel
        except Exception:
            pass
    try:
        frame.evaluate(_PLAY_JS)
    except Exception:
        pass
    return None


def _click_panopto_signin(page) -> bool:
    """Panopto 임베드의 'Click to sign in and play video'를 누른다. 눌렀으면 True."""
    for fr in page.frames:
        if "panopto" not in fr.url:
            continue
        btn = fr.locator(".bounce-message-container")
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=5_000)
                return True
        except Exception:
            pass
    return False


def _dump_debug(ctx) -> str:
    """플레이어가 안 뜰 때 모든 탭의 주소·프레임·화면·HTML을 data/watch_debug/<시각>/ 에 저장."""
    from ..config import ROOT

    out = ROOT / "data" / "watch_debug" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for i, p in enumerate(ctx.pages):
        lines.append(f"[page {i}] {p.url}")
        for fr in p.frames:
            lines.append(f"    frame {fr.url[:300]}")
        try:
            p.screenshot(path=str(out / f"page{i}.png"))
        except Exception as e:
            lines.append(f"    screenshot err {e}")
        for k, fr in enumerate(p.frames):
            if k == 0 or "panopto" in fr.url or "SSO" in fr.url or fr.url == "about:blank":  # k==0: 사캠 페이지 자체(팝업 구조 확인용)
                try:
                    (out / f"page{i}_frame{k}.html").write_text(fr.content(), encoding="utf-8")
                except Exception:
                    pass
    (out / "pages.txt").write_text("\n".join(lines), encoding="utf-8")
    return str(out)


class Watcher:
    def __init__(self, courses: Course | list[Course], week: int | None, capture: bool, mute: bool, own_desktop: bool = False):
        self.courses = [courses] if isinstance(courses, Course) else list(courses)
        self.course = self.courses[0]  # 지금 보고 있는 과목 (여러 과목이면 바뀜)
        self.week = week
        self.capture = capture
        self.mute = mute
        self.own_desktop = own_desktop  # True면 새 가상 데스크톱에 크롬 창을 띄우고 사용자는 원래 데스크톱에 남김
        self.log: list[str] = []
        self.current: str | None = None
        self.pos: tuple[float, float] | None = None  # (현재 초, 전체 초)
        self.total = 0
        self.done = 0
        self.finished = False
        self.on_end = None  # 끝나면 부를 함수(요약 문장 1개). Karen은 io.say → 음성으로 알려줌
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---- 바깥에서 부르는 것 ----
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    @property
    def label(self) -> str:
        return self.course.name if len(self.courses) == 1 else f"전체 {len(self.courses)}과목"

    def status(self) -> str:
        head = f"{self.label} 영상 {self.done}/{self.total}개 완료"
        if self.current:
            if self.pos and self.pos[1] > 0:
                t, d = self.pos
                head += f", 지금 '{self.current}' {int(t // 60)}:{int(t % 60):02d}/{int(d // 60)}:{int(d % 60):02d}"
            else:
                head += f", 지금 '{self.current}' 플레이어 기다리는 중"
        tail = "\n".join(f"  {x}" for x in self.log[-8:])
        return head + ("\n" + tail if tail else "")

    # ---- 스레드 본체 ----
    def _run(self) -> None:
        args = ["--autoplay-policy=no-user-gesture-required"] + (["--mute-audio"] if self.mute else [])
        multi = len(self.courses) > 1
        try:
            if self.own_desktop:
                new_desktop()  # 크롬은 지금 이 새 데스크톱에서 켜진다
            try:
                ctx_cm = open_context(headless=False, args=args)
                ctx = ctx_cm.__enter__()
            finally:
                if self.own_desktop:
                    previous_desktop()  # 창이 뜬 뒤엔 사용자를 원래 데스크톱으로 돌려보낸다
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self.attach(ctx, page)
                if not ensure_login(page):
                    self.log.append("사이버캠퍼스 로그인 실패. `python -m karen.lms setpw`로 계정을 확인해 주세요.")
                    return
                # 과목별로 볼 영상을 먼저 모아 전체 개수를 정한다
                plan: list[tuple[Course, Video]] = []
                skipped_all: list[str] = []
                for c in self.courses:
                    if self._stop.is_set():
                        return
                    self.course = c
                    if not _open_course(page, c):
                        self.log.append(f"강의실에서 '{c.name}'을 찾지 못했어요.")
                        continue
                    todo, skipped = list_videos(page, self.week)
                    plan += [(c, v) for v in todo]
                    skipped_all += [f"{c.name} {s}" if multi else s for s in skipped]
                self.total = len(plan)
                if skipped_all:
                    self.log.append(
                        f"기간 밖이라 건너뜀 {len(skipped_all)}개: " + ", ".join(skipped_all[:3]) + (" …" if len(skipped_all) > 3 else "")
                    )
                if not plan:
                    self.log.append("지금 볼 수 있는 미완료 영상이 없어요.")
                    return
                for c, v in plan:
                    if self._stop.is_set():
                        break
                    self.course = c
                    _open_course(page, c)  # 영상마다 깨끗한 강의수강 화면에서 시작
                    self.current = f"{c.name + ' ' if multi else ''}{v.week}주차 {v.title}"
                    ok, why = self._watch_one(ctx, page, v)
                    self.log.append(f"{'완료' if ok else '실패'}: {self.current}{'' if ok else ' (' + why + ')'}")
                    if ok:
                        self.done += 1
                self.current = None
                if not self._stop.is_set():
                    ids = {c.name: {v.row_id for cc, v in plan if cc is c} for c in self.courses}
                    for c in self.courses:
                        if not ids[c.name]:
                            continue
                        self.course = c
                        _open_course(page, c)
                        left, _ = list_videos(page, self.week)
                        still = [x.title for x in left if x.row_id in ids[c.name]]
                        if still:
                            self.log.append(f"사캠에 아직 미완료로 표시된 영상: {', '.join((c.name + ' ' if multi else '') + t for t in still)}")
            finally:
                ctx_cm.__exit__(None, None, None)
        except Exception as e:
            self.log.append(f"오류: {type(e).__name__}: {e}")
        finally:
            self.current = None
            self.finished = True
            if self.on_end and not self._stop.is_set():  # 사용자가 멈춘 경우는 stop 쪽에서 이미 답함
                try:
                    self.on_end(self.summary())
                except Exception:
                    pass

    def summary(self) -> str:
        """끝났을 때 알릴 말. 음성은 첫 줄만 읽으므로 핵심을 첫 줄에."""
        name = self.label
        if self.total == 0:
            why = self.log[-1] if self.log else "볼 영상이 없어요."
            return f"{name} 강의 시청을 못 했어요. {why}"
        fails = [x for x in self.log if x.startswith("실패:")]
        still = [x for x in self.log if x.startswith("사캠에 아직 미완료")]
        if self.done == self.total and not still:
            head = f"{name} 강의 {self.total}개 다 봤어요."
        else:
            head = f"{name} 강의 시청 끝. {self.total}개 중 {self.done}개 완료, 확인이 필요해요."  # '1/2'는 음성이 경로로 보고 건너뜀
        return "\n".join([head, *fails, *still])

    def _collector(self, v: Video):
        """영상 하나용 슬라이드 캡처기. 크롬에게 Panopto 영역 그림을 받아서 쓰므로 창이 다른 데스크톱에 있어도 된다."""
        from ..config import ROOT
        from .lecture_capture import FrameCollector
        from .organize_files import _unique

        cfg = load_config()
        safe = re.sub(r'[\\/:*?"<>|]+', "_", v.title).strip() or v.row_id
        out = _unique(cfg.semester_dir / self.course.folder / f"{self.course.name}_{v.week}주차_{safe}_강의캡쳐.pdf")
        return FrameCollector(cfg, out, ROOT / "data" / f"capture_{v.row_id}_{int(time.time())}")

    def _grab(self, page, col) -> None:
        try:
            png = page.locator("iframe[src*='panopto']").first.screenshot(timeout=5_000)
            col.feed(Image.open(io.BytesIO(png)).convert("RGB"))
        except Exception:
            pass  # 한 장 놓쳐도 다음 장면에서 다시 잡힘

    def attach(self, ctx, page) -> None:
        """브라우저 알림창(alert/confirm) 처리기를 단다. 기본 동작은 confirm을 '취소'로 닫아 버린다."""
        page.on("dialog", self._on_dialog)
        ctx.on("page", lambda p: p.on("dialog", self._on_dialog))

    def _note(self, msg: str) -> None:
        if not self.log or self.log[-1] != msg:  # 같은 경고가 반복되면 한 번만
            self.log.append(msg)

    def _on_dialog(self, d) -> None:
        self._note(f"사이트 알림창: {' '.join(d.message.split())[:80]} → 확인")
        try:
            d.accept()
        except Exception:
            pass

    def _dismiss_modal(self, page) -> None:
        """사캠 화면 안에 뜬 팝업('인터넷 끊김' 등)을 확인/닫기/재시도로 닫는다."""
        try:
            info = page.evaluate(_MODAL_JS)
        except Exception:
            info = None
        if info:
            self._note(f"사캠 팝업: {info['text'][:80]} → '{info['btn']}'")
            try:
                page.locator(_MODAL_SEL).filter(visible=True).locator("button, a.btn").filter(
                    has_text=re.compile(_MODAL_BTN)
                ).first.click(timeout=3_000)
                return
            except Exception:
                pass
        # 모양이 다른 팝업('인터넷 끊김!' 등): 학습 화면에 보이는 '확인' 버튼은 팝업 버튼뿐이므로 그냥 누른다
        ok = page.get_by_role("button", name="확인", exact=True).filter(visible=True)
        try:
            if ok.count():
                text = ok.first.evaluate(
                    "b => { let e = b; for (let i = 0; i < 6 && e.parentElement; i++) e = e.parentElement;"
                    " return e.innerText.replace(/\\s+/g, ' ').trim() }"
                )
                self._note(f"사캠 팝업: {text[:80]} → '확인'")
                ok.first.click(timeout=3_000)
        except Exception:
            pass

    def _finish_study(self, page) -> None:
        """사캠 학습 화면의 '학습종료'를 눌러 진도를 저장. 확인 창이 뜨면 '확인'."""
        btn = page.get_by_role("button", name="학습종료")
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=5_000)  # 브라우저 확인창은 _on_dialog가 '확인'
                self.log.append("'학습종료' 누름")
                for _ in range(3):  # 사캠 자체 확인 팝업('종료하시겠습니까?' → 확인, '저장됨' → 확인 등)
                    page.wait_for_timeout(1500)
                    self._dismiss_modal(page)
                    yes = page.get_by_role("button", name="예", exact=True).filter(visible=True)
                    if yes.count():
                        yes.first.click(timeout=3_000)
        except Exception as e:
            self.log.append(f"'학습종료' 누르기 실패: {type(e).__name__}")

    def _watch_one(self, ctx, page, v: Video, max_seconds: float | None = None) -> tuple[bool, str]:
        col = self._collector(v) if self.capture else None
        try:
            return self._watch_loop(ctx, page, v, max_seconds, col)
        finally:
            if col is not None:
                self.log.append(col.finish().text)

    def _watch_loop(self, ctx, page, v: Video, max_seconds: float | None, col) -> tuple[bool, str]:
        """max_seconds를 주면 그만큼 재생이 진행됐을 때 성공으로 끝낸다(테스트용)."""
        self.pos = None
        page.locator(f"#{v.row_id} [data-act=titleDetailContents]").click(timeout=10_000)
        handled: set[int] = set()
        first_t: float | None = None
        limit = time.time() + max(v.total_min, 1) * 60 * 1.5 + 300  # 넉넉한 상한
        last_t, last_move = -1.0, time.time()
        tries: dict[int, int] = {}
        clicks, last_click = 0, 0.0
        recoveries = 0
        last_play, played_once = 0.0, False
        self._stop.wait(5)  # Panopto가 먼저 조용히 로그인(숨은 iframe)을 시도할 시간
        while not self._stop.is_set():
            if time.time() > limit:
                return False, "시간 초과"
            self._dismiss_modal(page)  # '인터넷 끊김' 같은 사캠 팝업
            # 재생하다가 멈췄거나 플레이어가 사라졌으면(끊김 등) 강의를 다시 열어 이어 본다
            stalled = time.time() - last_move > (90 if first_t is not None else 10**9)
            if stalled:
                if recoveries >= 3:
                    where = _dump_debug(ctx)
                    return False, f"재생이 멈춰 3번 다시 열었지만 복구 안 됨 (진단 자료: {where})"
                recoveries += 1
                self.log.append(f"재생이 멈춰 강의를 다시 엶 ({recoveries}/3)")
                limit += 180
                try:
                    _open_course(page, self.course)
                    page.locator(f"#{v.row_id} [data-act=titleDetailContents]").click(timeout=10_000)
                except Exception as e:
                    self.log.append(f"다시 열기 실패: {type(e).__name__}")
                last_move, last_t, clicks, last_click = time.time(), -1.0, 0, 0.0
                self._stop.wait(5)
                continue
            for p in ctx.pages:
                if p is page:
                    continue
                # 로그인을 마친 팝업이 닫히지 않고 Panopto 홈으로 가면, 닫고 영상 칸의 sign in을 다시 누른다
                # (이젠 Panopto에 로그인돼 있어 팝업이 바로 닫히고 재생됨)
                if "panopto.com" in p.url and "/Auth/" not in p.url and "oauth2" not in p.url and "Embed" not in p.url:
                    try:
                        p.close()
                    except Exception:
                        pass
                    self.log.append("로그인 후 열린 Panopto 창 닫음")
                    last_click = 0.0
                    clicks = min(clicks, 2)  # 다시 누를 기회를 남겨 둔다
                    continue
                # Panopto가 연 로그인 팝업이 사캠 SSO 폼까지 오면 저장된 계정으로 로그인
                if "SSOService" not in p.url or tries.get(id(p), 0) >= 3 or id(p) in handled:
                    continue
                tries[id(p)] = tries.get(id(p), 0) + 1
                err = _sso_login(p)
                if err is None:
                    handled.add(id(p))
                    self.log.append("Panopto 로그인 팝업에 계정 입력함")
                else:
                    self._note(f"Panopto 로그인 팝업 처리 실패 ({tries[id(p)]}/3): {err}")
            st, frame = None, None
            for fr in page.frames:
                if "panopto" in fr.url:
                    try:
                        st = fr.evaluate(_VIDEO_JS)
                    except Exception:
                        st = None
                    if st:
                        frame = fr
                        break
            if st and frame:
                d, t = st["d"] or 0, st["t"] or 0
                self.pos = (t, d)
                if d > 0:  # 상한은 플레이어의 실제 남은 길이 기준 (사캠 목록의 'N분'은 이어 보기 중이면 못 읽을 때가 있음)
                    limit = max(limit, time.time() + (d - t) * 1.5 + 300)
                if first_t is None:  # 처음 재생됨 = Panopto 로그인 완료. 다음 실행에서 팝업이 안 뜨게 바로 저장
                    first_t = t
                    try:
                        save_cookies(ctx)
                    except Exception:
                        pass
                if max_seconds is not None and t - first_t >= max_seconds:
                    return True, f"{t - first_t:.0f}초 재생 확인 (전체 {d / 60:.0f}분)"
                # 끝나면 Panopto가 0:00 시작 화면으로 돌아감 → 3초 간격이라 끝 순간을 놓칠 수 있으니
                # '끝 근처까지 봤는데 앞으로 되돌아감'도 끝으로 본다 (안 그러면 재생 버튼을 눌러 처음부터 다시 봄)
                wrapped = d > 0 and last_t >= d - 30 and t < last_t - 10
                if st["ended"] or wrapped or (d > 0 and t >= d - 1.5):
                    self._stop.wait(5)  # 마지막 진도 전송 여유
                    self._finish_study(page)
                    return True, ""
                if st["paused"]:
                    if time.time() - last_play > 5:  # 누른 뒤 반영될 시간을 준다
                        last_play = time.time()
                        how = _press_play(frame)
                        if how and not played_once:
                            played_once = True
                            self.log.append(f"재생 버튼 누름 ({how})")
                elif col is not None and col.due():  # 재생 중일 때만 슬라이드 캡처
                    self._grab(page, col)
                if abs(t - last_t) > 0.5:  # 앞으로든 뒤로든(이어 보기·되감기) 움직였으면 멈춘 게 아님
                    last_t, last_move = t, time.time()
            else:
                # "Click to sign in and play video" 버튼: 진짜 클릭이어야 로그인 팝업이 열린다(자동 팝업은 브라우저가 막음)
                if clicks < 4 and time.time() - last_click > 25 and _click_panopto_signin(page):
                    clicks += 1
                    last_click = last_move = time.time()
                    self.log.append(f"Panopto 'sign in' 버튼 누름 ({clicks}번째)")
                elif first_t is None and time.time() - last_move > 120:  # 한 번도 재생 못 함
                    where = _dump_debug(ctx)
                    return False, f"영상 플레이어가 뜨지 않음 (진단 자료: {where})"
            self._stop.wait(min(3.0, col.interval) if col is not None else 3.0)
        return False, "중지됨"


def test_playback(course: Course, row_id: str, seconds: float = 30, mute: bool = True) -> str:
    """이미 완료한 영상 하나를 잠깐 틀어서 Panopto 로그인·재생이 되는지만 확인한다."""
    args = ["--autoplay-policy=no-user-gesture-required"] + (["--mute-audio"] if mute else [])
    w = Watcher(course, None, capture=False, mute=mute)
    with open_context(headless=False, args=args) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        w.attach(ctx, page)
        if not ensure_login(page):
            return "사캠 로그인 실패"
        if not _open_course(page, course):
            return "과목 열기 실패"
        title = page.locator(f"#{row_id} [data-act=titleDetailContents]").inner_text().strip()
        ok, why = w._watch_one(ctx, page, Video(row_id, 0, title, 1, datetime.now(), datetime.now()), max_seconds=seconds)
    return "\n".join(w.log + [f"{'성공' if ok else '실패'}: {title} — {why}"])


_active: Watcher | None = None


def is_watching() -> bool:
    return _active is not None and _active.running


@tool(
    name="start_watch_lecture",
    description=(
        "충남대 사이버캠퍼스 강의수강의 미완료 동영상 강의를 차례로 끝까지 재생(출석용 시청)한다. "
        "학습 기간이 지금인 영상만 본다. 과목을 말하지 않으면 등록된 모든 과목을 훑는다. "
        "'블체프 강의 틀어줘', '시프 13주차 영상 봐줘', '캡처하면서 강의 돌려줘', '강의 다 틀어줘'."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 블체프, 시프). 말하지 않았으면 생략(전체 과목)."},
        "week": {"type": "integer", "description": "특정 주차만 볼 때 주차 번호. 말하지 않았으면 생략."},
        "capture": {"type": "boolean", "description": "보는 동안 슬라이드를 캡처해 PDF로 만들라고 했으면 true."},
    },
    required=[],
)
def start_watch_lecture(course: str | None = None, week: int | None = None, capture: bool = False) -> ToolResult:
    global _active
    if is_watching():
        return ToolResult("이미 강의를 틀어 두고 있어요. '시청 상태'로 확인하거나 '시청 그만'이라고 해주세요.")
    cfg = load_config()
    if course and course.strip():
        c = resolve_course(cfg, course)
        if c is None:
            names = ", ".join(x.name for x in cfg.courses)
            return ToolResult(f"'{course}' 과목을 모르겠어요. 등록된 과목: {names}")
        courses = [c]
    else:
        courses = list(cfg.courses)
    if get_credentials() is None:
        return ToolResult("사캠 계정이 저장돼 있지 않아요. 터미널에서 `python -m karen.lms setpw` 먼저 해주세요.")
    from .. import io as kio  # 이 파일의 io(표준 라이브러리)와 구분

    _active = Watcher(courses, week, capture, bool(cfg.watch.get("mute", True)), bool(cfg.watch.get("new_desktop", True)))
    _active.on_end = lambda msg: kio.say(msg)  # main이 나중에 바꿔 끼운 say도 쓰이게  # 다 보면 먼저 말 걸기 (화면 출력 + 음성 + 로그)
    _active.start()
    what = f"{week}주차" if week else "지금 기간인"
    where = "새 데스크톱 창에서" if _active.own_desktop else "크롬 창에서"
    return ToolResult(f"{_active.label} {what} 미완료 영상을 {where} 틀기 시작할게요. 진행은 '시청 상태'로 물어봐 주세요.")


@tool(name="watch_lecture_status", description="틀어 둔 사캠 강의 시청이 어디까지 됐는지 알려준다. '시청 상태', '강의 다 봤어?'.")
def watch_lecture_status() -> ToolResult:
    if _active is None:
        return ToolResult("틀어 둔 강의가 없어요.")
    return ToolResult(("끝났어요. " if _active.finished else "") + _active.status())


@tool(name="stop_watch_lecture", description="틀어 둔 사캠 강의 시청을 멈춘다. '시청 그만', '강의 그만 틀어'.")
def stop_watch_lecture() -> ToolResult:
    global _active
    if _active is None or not _active.running:
        return ToolResult("틀어 둔 강의가 없어요.")
    w, _active = _active, None
    w.stop()
    return ToolResult("멈췄어요. " + w.status())


def shutdown() -> str | None:
    """프로그램 종료 시 시청 중이면 멈추고 상태를 알려준다."""
    global _active
    if _active is None or not _active.running:
        return None
    w, _active = _active, None
    w.stop()
    return "강의 시청을 멈췄어요. " + w.status()
