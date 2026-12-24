"""사캠 강의 시청 본체: 크롬을 띄워 영상을 차례로 끝까지 재생하는 Watcher (백그라운드 스레드)."""
from __future__ import annotations

import io
import re
import threading
import time
from datetime import datetime


from ... import remind
from ...config import Course, load_config
from ...lms.browser import BrowserClosed, LoggedOut, ensure_login, is_closed_error, on_login_page, open_context, save_cookies
from ...winutil import close_desktop, go_desktop, new_desktop
from ..lms_download import _open_course
from .panopto import click_signin, dump_debug, press_play, read_player_state, seek_to, sso_login
from .videos import Video, list_videos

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

EXTRA_SECONDS = 180  # 영상이 끝난 뒤 더 듣는 시간


class Watcher:
    def __init__(self, courses: Course | list[Course], week: int | None, mute: bool, own_desktop: bool = False):
        self.courses = [courses] if isinstance(courses, Course) else list(courses)
        self.course = self.courses[0]  # 지금 보고 있는 과목 (여러 과목이면 바뀜)
        self.week = week
        self.mute = mute
        self.own_desktop = own_desktop  # True면 새 가상 데스크톱에 크롬 창을 띄우고 사용자는 원래 데스크톱에 남김
        self.desk: str | None = None  # 캐런이 만든 데스크톱 (끝나면 닫음)
        self.logged_out = ""  # 도중에 로그인이 풀렸으면 그 보고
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
        home = None
        try:
            if self.own_desktop:
                self.desk, home = new_desktop()  # 크롬은 지금 이 새 데스크톱에서 켜진다
            try:
                ctx_cm = open_context(headless=False, args=args)
                ctx = ctx_cm.__enter__()
            finally:
                if self.own_desktop:
                    go_desktop(home)  # 창이 뜬 뒤엔 사용자를 원래 데스크톱으로 돌려보낸다
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self.attach(ctx, page)
                if not ensure_login(page):
                    self.log.append("사이버캠퍼스 로그인 실패. `python -m karen.lms setpw`로 계정 확인해 줘.")
                    return
                # 과목별로 볼 영상을 먼저 모아 전체 개수를 정한다
                plan: list[tuple[Course, Video]] = []
                skipped_all: list[str] = []
                for c in self.courses:
                    if self._stop.is_set():
                        return
                    self.course = c
                    if not self._open(page, c):
                        self.log.append(f"강의실에서 '{c.name}'을 못 찾았어.")
                        continue
                    todo, skipped = list_videos(page, self.week, skip_no_attend=False)
                    plan += [(c, v) for v in todo]
                    skipped_all += [f"{c.name} {s}" if multi else s for s in skipped]
                if skipped_all:
                    self.log.append(
                        f"기간 밖이라 건너뜀 {len(skipped_all)}개: " + ", ".join(skipped_all[:3]) + (" …" if len(skipped_all) > 3 else "")
                    )
                plan = self._choose_no_attend(plan, multi)
                self.total = len(plan)
                if not plan:
                    self.log.append("지금 볼 수 있는 미완료 영상이 없어.")
                    return
                for c, v in plan:
                    if self._stop.is_set():
                        break
                    self.course = c
                    self._open(page, c)  # 영상마다 깨끗한 강의수강 화면에서 시작
                    self.current = f"{c.name + ' ' if multi else ''}{v.week}주차 {v.title}"
                    ok, why = self._watch_one(ctx, page, v)
                    self.log.append(f"{'완료' if ok else '실패'}: {self.current}{'' if ok else ' (' + why + ')'}")
                    if ok:
                        self.done += 1
                        remind.video_done(c.name, v.row_id)
                self.current = None
                if not self._stop.is_set():
                    ids = {c.name: {v.row_id for cc, v in plan if cc is c} for c in self.courses}
                    for c in self.courses:
                        if not ids[c.name]:
                            continue
                        self.course = c
                        self._open(page, c)
                        left, _ = list_videos(page, self.week, skip_no_attend=False)
                        still = [x.title for x in left if x.row_id in ids[c.name]]
                        if still:
                            self.log.append(f"사캠에 아직 미완료로 표시된 영상: {', '.join((c.name + ' ' if multi else '') + t for t in still)}")
            finally:
                ctx_cm.__exit__(None, None, None)
        except LoggedOut:
            self._report_logout("강의 시청")
        except Exception as e:
            if is_closed_error(e):
                self._report_closed("강의 시청")
            else:
                self.log.append(f"오류: {type(e).__name__}: {e}")
        finally:
            self.current = None
            self._close_desk()
            self.finished = True
            if self.on_end and not self._stop.is_set():  # 사용자가 멈춘 경우는 stop 쪽에서 이미 답함
                try:
                    self.on_end(self.summary())
                except Exception:
                    pass

    def _choose_no_attend(self, plan: list, multi: bool) -> list:
        """'출석 미반영' 영상: 참고용일 수도, 진짜 보라고 올린 것일 수도 있다. 볼지 한 번 물어본다.
        (답은 기억하지 않아서 다음에 시청을 시키면 또 묻는다)"""
        extra = [(c, v) for c, v in plan if v.no_attend]
        if not extra:
            return plan
        names = ", ".join(f"{c.name + ' ' if multi else ''}{v.week}주차 {v.title}" for c, v in extra[:3])
        names += " …" if len(extra) > 3 else ""
        from ... import io as kio

        more = "더 " if len(extra) < len(plan) else ""
        q = f"출석 미반영 영상이 {len(extra)}개 {more}있어 ({names}). 봐줄까?"
        try:
            yes = bool(kio.confirm(q))
        except Exception:
            yes = False
        if yes:
            self.log.append(f"출석 미반영 {len(extra)}개도 같이 봄")
            return plan
        self.log.append(f"출석 미반영 {len(extra)}개는 안 봄 (네가 보지 말라고 함): {names}")
        return [x for x in plan if not x[1].no_attend]

    # ---- 로그인 풀림·데스크톱 정리 (캡처도 같이 씀) ----
    def _check_login(self, page) -> None:
        if page.is_closed():  # 사용자가 캐런의 브라우저 창을 닫음 → 기다리지 말고 바로 멈춤
            raise BrowserClosed
        if on_login_page(page):
            raise LoggedOut

    def _open(self, page, course: Course) -> bool:
        """과목 열기. 로그인 페이지로 쫓겨났으면 LoggedOut (다시 로그인하지 않음)."""
        try:
            ok = _open_course(page, course)
        except Exception:
            self._check_login(page)
            raise
        if not ok:
            self._check_login(page)
        return ok

    def _where(self) -> str:
        """지금 하던 영상과 위치 (멈췄다고 알릴 때 붙임)."""
        where = ""
        if self.current:
            where = f" '{self.current}'"
            if self.pos and self.pos[1] > 0:
                where += f" {int(self.pos[0] // 60)}분 {int(self.pos[0] % 60)}초까지 했어."
            else:
                where += " 하던 중이었어."
        return where

    def _report_closed(self, what: str) -> None:
        self.logged_out = (f"캐런이 쓰던 브라우저 창이 닫혀서 {what} 멈췄어.{self._where()} "
                           "로그인 창이 떠도 캐런이 알아서 처리하니 끝날 때까지 닫지 말아 줘. 다시 시키면 이어 할게.")
        self.log.append(f"창 닫힘: {datetime.now():%H:%M:%S} 브라우저 창이 바깥에서 닫힘")

    def _report_logout(self, what: str) -> None:
        self.logged_out = (f"사캠 로그인이 풀려서 {what} 멈췄어.{self._where()} "
                           "다른 데서 로그인했다면 그것 때문일 수 있어. 다시 시키면 로그인해서 이어 할게.")
        self.log.append(f"로그인 풀림: {datetime.now():%H:%M:%S} 사캠이 로그인 페이지로 돌려보냄")

    def _close_desk(self) -> None:
        """끝나면(정상·오류·중지 모두) 캐런이 만든 데스크톱을 닫음."""
        try:
            why = close_desktop(self.desk)
        except Exception as e:
            why = f"{type(e).__name__}: {e}"
        if why:
            self.log.append(f"쓰던 데스크톱을 못 닫음: {why}")

    @property
    def failed(self) -> bool:
        """끝났을 때 실패로 알릴지(붉은 글씨): 로그인 실패·오류, 못 본 영상, 사캠에 미완료로 남은 영상이 있으면 True.
        '볼 영상이 없음'은 실패가 아니다."""
        bad = ("실패:", "오류:", "사이버캠퍼스 로그인 실패", "사캠에 아직 미완료", "강의실에서 ")
        return bool(self.logged_out) or any(x.startswith(bad) for x in self.log) or (self.total > 0 and self.done < self.total)

    def summary(self) -> str:
        """끝났을 때 알릴 말. 음성은 첫 줄만 읽으므로 핵심을 첫 줄에."""
        if self.logged_out:
            return self.logged_out
        name = self.label
        if self.total == 0:
            why = self.log[-1] if self.log else "볼 영상이 없어."
            return f"{name} 강의 시청을 못 했어. {why}"
        fails = [x for x in self.log if x.startswith("실패:")]
        still = [x for x in self.log if x.startswith("사캠에 아직 미완료")]
        if self.done == self.total and not still:
            head = f"{name} 강의 {self.total}개 다 봤어."
        else:
            head = f"{name} 강의 시청 끝. {self.total}개 중 {self.done}개 완료, 확인 좀 해 봐."  # '1/2'는 음성이 경로로 보고 건너뜀
        return "\n".join([head, *fails, *still])

    def detail_doc(self) -> dict:
        """실패했을 때 '자세히 보기': 요약 + 진행 기록 전체."""
        from ...errors import make_doc

        doc = make_doc(self.summary())
        doc["rows"].append(("h", "진행 기록", None))
        doc["rows"] += make_doc("\n".join(self.log))["rows"][1:]
        return doc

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

    def _handle_popups(self, ctx, page, handled: set, tries: dict) -> bool:
        """Panopto 로그인 팝업 처리. 로그인 후 Panopto 홈 창을 닫았으면 True (sign in을 다시 눌러야 함)."""
        reopened = False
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
                reopened = True
                continue
            # Panopto가 연 로그인 팝업이 사캠 SSO 폼까지 오면 저장된 계정으로 로그인
            if "SSOService" not in p.url or tries.get(id(p), 0) >= 3 or id(p) in handled:
                continue
            tries[id(p)] = tries.get(id(p), 0) + 1
            err = sso_login(p)
            if err is None:
                handled.add(id(p))
                self.log.append("Panopto 로그인 팝업에 계정 입력함")
            else:
                self._note(f"Panopto 로그인 팝업 처리 실패 ({tries[id(p)]}/3): {err}")
        return reopened

    def _listen_extra(self, page) -> bool:
        """영상이 끝난 뒤 EXTRA_SECONDS만큼 학습 화면을 연 채 다시 재생한다. 도중에 멈추라고 하면 False.
        사캠은 화면을 열어 둔 시간으로 완료를 따져서, 영상이 끝나자마자 닫으면 몇 초 모자라 미완료로 남을 수 있다."""
        self.log.append(f"영상 끝, 시간이 모자라지 않게 {EXTRA_SECONDS // 60}분 더 재생")
        until = time.time() + EXTRA_SECONDS
        last_play = 0.0
        while not self._stop.is_set() and time.time() < until:
            self._check_login(page)
            self._dismiss_modal(page)
            st, frame = read_player_state(page)
            if st and frame and (st["paused"] or st["ended"]) and time.time() - last_play > 5:
                last_play = time.time()
                press_play(frame)
            self._stop.wait(3.0)
        return not self._stop.is_set()

    def _watch_one(self, ctx, page, v: Video, max_seconds: float | None = None) -> tuple[bool, str]:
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
        # 이어 보기는 Panopto가 알아서 한다(지난번 위치부터 재생). 사캠의 'N분/M분'은 화면을 열어 둔 시간이라 위치로 못 씀.
        # 여기선 재생이 멈춰 다시 열었을 때 Panopto가 앞에서부터 틀면 이번에 본 데까지만 옮긴다
        resume_at = 0
        resumed = False
        self._stop.wait(5)  # Panopto가 먼저 조용히 로그인(숨은 iframe)을 시도할 시간
        while not self._stop.is_set():
            if time.time() > limit:
                return False, "시간 초과"
            self._check_login(page)  # 로그인이 풀렸으면 바로 멈추고 보고
            self._dismiss_modal(page)  # '인터넷 끊김' 같은 사캠 팝업
            # 재생하다가 멈췄거나 플레이어가 사라졌으면(끊김 등) 강의를 다시 열어 이어 본다
            stalled = time.time() - last_move > (90 if first_t is not None else 10**9)
            if stalled:
                if recoveries >= 3:
                    where = dump_debug(ctx)
                    return False, f"재생이 멈춰 3번 다시 열었지만 복구 안 됨 (진단 자료: {where})"
                recoveries += 1
                self.log.append(f"재생이 멈춰 강의를 다시 엶 ({recoveries}/3)")
                limit += 180
                try:
                    if self.pos:
                        resume_at = max(resume_at, int(self.pos[0]))
                    resumed = False
                    _open_course(page, self.course)
                    page.locator(f"#{v.row_id} [data-act=titleDetailContents]").click(timeout=10_000)
                except Exception as e:
                    self.log.append(f"다시 열기 실패: {type(e).__name__}")
                last_move, last_t, clicks, last_click = time.time(), -1.0, 0, 0.0
                self._stop.wait(5)
                continue
            if self._handle_popups(ctx, page, handled, tries):
                last_click = 0.0
                clicks = min(clicks, 2)  # 다시 누를 기회를 남겨 둔다
            st, frame = read_player_state(page)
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
                # 다시 연 뒤 앞에서부터 틀면 이번에 본 데서 1분 앞으로 옮긴다
                if not resumed and max_seconds is None and not st["paused"] and resume_at - 60 > t + 30 and d > 0:
                    target = resume_at - 60
                    if seek_to(frame, target):
                        resumed = True
                        self.log.append(f"다시 열어서 본 데까지 건너뜀: {int(t // 60)}분 → {int(target // 60)}분")
                        last_t, last_move = target, time.time()
                        self._stop.wait(3.0)
                        continue
                if max_seconds is not None and t - first_t >= max_seconds:
                    return True, f"{t - first_t:.0f}초 재생 확인 (전체 {d / 60:.0f}분)"
                # 끝나면 Panopto가 0:00 시작 화면으로 돌아감 → 3초 간격이라 끝 순간을 놓칠 수 있으니
                # '끝 근처까지 봤는데 앞으로 되돌아감'도 끝으로 본다 (안 그러면 재생 버튼을 눌러 처음부터 다시 봄)
                wrapped = d > 0 and last_t >= d - 30 and t < last_t - 10
                if st["ended"] or wrapped or (d > 0 and t >= d - 1.5):
                    self._stop.wait(5)  # 마지막 진도 전송 여유
                    if not self._listen_extra(page):
                        return False, "중지됨"
                    self._finish_study(page)
                    return True, ""
                if st["paused"]:
                    if time.time() - last_play > 5:  # 누른 뒤 반영될 시간을 준다
                        last_play = time.time()
                        how = press_play(frame)
                        if how and not played_once:
                            played_once = True
                            self.log.append(f"재생 버튼 누름 ({how})")
                if abs(t - last_t) > 0.5:  # 앞으로든 뒤로든(이어 보기·되감기) 움직였으면 멈춘 게 아님
                    last_t, last_move = t, time.time()
            else:
                # "Click to sign in and play video" 버튼: 진짜 클릭이어야 로그인 팝업이 열린다(자동 팝업은 브라우저가 막음)
                if clicks < 4 and time.time() - last_click > 25 and click_signin(page):
                    clicks += 1
                    last_click = last_move = time.time()
                    self.log.append(f"Panopto 'sign in' 버튼 누름 ({clicks}번째)")
                elif first_t is None and time.time() - last_move > 120:  # 한 번도 재생 못 함
                    where = dump_debug(ctx)
                    return False, f"영상 플레이어가 뜨지 않음 (진단 자료: {where})"
            self._stop.wait(3.0)
        return False, "중지됨"


def test_playback(course: Course, row_id: str, seconds: float = 30, mute: bool = True) -> str:
    """이미 완료한 영상 하나를 잠깐 틀어서 Panopto 로그인·재생이 되는지만 확인한다."""
    args = ["--autoplay-policy=no-user-gesture-required"] + (["--mute-audio"] if mute else [])
    w = Watcher(course, None, mute=mute)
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
