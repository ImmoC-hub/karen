"""사캠 확인: 수강 중인 모든 과목을 한 번에 훑는다 (백그라운드 스레드, 규칙 기반 Playwright).

과목마다
- 자료실 + 과제란의 첨부파일 중 아직 과목 폴더에 없는 것을 내려받는다. 이름이 같아도 크기가 다르면 그 자리에서
  덮어쓴다(사캠 쪽이 바뀐 경우만. 내가 필기해서 크기가 달라진 파일은 그대로 둠). 넣을 곳은 organize_files.dest_dir 규칙(실습 하위폴더·주차 폴더 포함).
  목록은 사캠 화면이 부르는 API 응답(JSON)을 엿들어 읽고, 파일은 그 경로(/file/...)를 로그인 세션으로 직접 받는다.
- 첨부를 다 가지고 있는데 사캠에 '미완료'로 남은 [자료] 항목은 완료로 바꾼다.
- 새 과제(아직 마감 전, 처음 보는 것)는 노션 '할 일 목록' DB에 올린다.
- 새 공지는 요약해서, 새 영상은 제목만 보고한다. 자세한 내용(링크 포함)은 HTML 보고서로 남긴다.
- 접속·다운로드 실패(네트워크 등)는 따로 모아 보고한다.

'처음 보는 것'은 data/lms_seen.json 으로 판단한다. 처음 실행하면 기존 공지는 최근 7일 것만, 영상은 보고 없이 기록만 한다.
시청(start_watch_lecture)과 동시에 돌 수 있게 별도 크롬 프로필('check')을 쓴다.
"""
from __future__ import annotations

import html
import json
import re
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from .. import remind
from ..config import ROOT, Config, Course, load_config
from ..lms.browser import BASE, ensure_login, on_login_page, open_context
from ..registry import ToolResult, tool
from .local_files import LocalFiles, write_over
from .organize_files import dest_dir

SEEN = ROOT / "data" / "lms_seen.json"
REPORTS = ROOT / "data" / "reports"
REPORT_DAYS = 7  # 보고서를 남겨 두는 날수
PROFILE = "check"
COMPLETE_TRIES = 3  # 사캠이 완료로 안 바꿔 주는 [자료]를 다시 시도하는 횟수


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def _safe(s: str) -> str:
    return re.sub(r'[\\/:*?"<>|]+', "_", s).strip() or "file"


def short_name(c: Course) -> str:
    """노션 제목용 줄임말 (시스템프로그래밍 → 시프). 한글 2글자 이상인 가장 짧은 별칭."""
    if c.short:
        return c.short
    cands = [a for a in c.aliases if len(a) >= 2 and re.search(r"[가-힣]", a)]
    return min(cands, key=len) if cands else c.name


def _is_network(e: Exception) -> bool:
    s = f"{type(e).__name__} {e}"
    return any(k in s for k in ("net::", "ERR_INTERNET", "ERR_NAME", "ERR_CONNECTION", "ERR_TIMED_OUT", "ECONN",
                                "getaddrinfo", "ConnectionError", "URLError"))


@dataclass
class Found:
    """한 과목에서 찾은 것들."""
    course: Course
    downloaded: list[tuple[str, Path]] = field(default_factory=list)  # (어디서, 저장경로)
    updated: set[Path] = field(default_factory=set)  # downloaded 중 크기가 달라 갱신한 것
    completed: list[str] = field(default_factory=list)  # 사캠에서 완료로 바꾼 [자료] 제목
    notes: list[str] = field(default_factory=list)  # 실패는 아니지만 끝나고 알릴 것 (기간이 지나 완료로 못 바꾼 자료 등)
    tasks: list[dict] = field(default_factory=list)  # 새 과제 (노션 결과 포함)
    notices: list[dict] = field(default_factory=list)  # 새 공지 (요약 포함)
    videos: list[dict] = field(default_factory=list)  # 새 영상
    unwatched: int = 0  # 지금 봐야 할(출석 반영·기간 안·미완료) 영상 수
    errors: list[str] = field(default_factory=list)  # 진짜 오류만 (네트워크·시간초과·로그인 풀림·저장 불가 등)


def _load_seen() -> dict:
    try:
        return json.loads(SEEN.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_seen(seen: dict) -> None:
    try:
        SEEN.parent.mkdir(parents=True, exist_ok=True)
        SEEN.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _grab(page, match, action, timeout: float = 20_000):
    """action()을 하는 동안 사캠이 부르는 API 중 match(url)에 맞는 응답 JSON을 받아 온다."""
    with page.expect_response(lambda r: match(r.url) and r.request.method == "POST", timeout=timeout) as info:
        action()
    data = info.value.json()
    return (data or {}).get("body") or {}


def _prune_reports() -> None:
    """REPORT_DAYS일이 지난 사캠 확인 보고서를 지운다 (다른 파일은 건드리지 않음)."""
    old = time.time() - REPORT_DAYS * 86400
    for p in REPORTS.glob("사캠확인_*.html"):
        try:
            if p.stat().st_mtime < old:
                p.unlink()
        except OSError:
            pass  # 열려 있는 등 → 다음 확인 때 다시


def _period_end(text: str) -> str:
    """강의수강 행의 '26-09-29 00:00 ~ 26-10-05 23:59'에서 끝 시각(ISO). 못 읽으면 ''."""
    m = re.search(r"~\s*(\d\d-\d\d-\d\d \d\d:\d\d)", text or "")
    try:
        return datetime.strptime(m.group(1), "%y-%m-%d %H:%M").isoformat() if m else ""
    except ValueError:
        return ""


_QUIZ_BADGE = re.compile(r"시험|퀴즈|quiz|exam", re.I)
QUIZ_SAMPLE = ROOT / "data" / "lms_quiz_sample.json"  # 시험/퀴즈 목록 응답 견본 (아직 꼴을 몰라서 모아 둠)


def quiz_rows(rows: list[dict], now: datetime) -> list[dict]:
    """강의수강 행 중 마감이 남은 미완료 시험·퀴즈. 항목은 열지 않는다 (응시가 시작될 수 있음)."""
    out = []
    for r in rows:
        end = _period_end(r["text"])
        if r["id"] and r["state"] != "F" and _QUIZ_BADGE.search(r["badge"]) and end and datetime.fromisoformat(end) >= now:
            week = f"{r['week']}주차 " if r.get("week") else ""
            out.append({"id": r["id"], "title": f"{week}{r['badge']} · {r['title']}", "due": end})
    return out


NOTICES = ROOT / "data" / "lms_notices.json"  # 최근 공지 100개 (클로드가 읽음)


def save_notice(course: str, n: dict) -> None:
    try:
        rows = json.loads(NOTICES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rows = []
    rows.append({"course": course, "title": n["title"], "date": n["date"], "summary": n["summary"]})
    try:
        NOTICES.write_text(json.dumps(rows[-100:], ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _menu(page, path: str):
    return lambda: page.locator(f"a[href='{path}']").first.click()


class Checker:
    def __init__(self, cfg: Config, courses: list[Course]):
        self.cfg = cfg
        self.courses = courses
        self.results: list[Found] = []
        self.fatal: str | None = None
        self.term_note: str | None = None  # 사캠 학기·과목이 바뀌어 목록을 맞췄으면 그 안내
        self.now_doing = "시작 준비 중"
        self.idx = 0
        self.report_path: Path | None = None
        self.on_end = None
        self.started = time.time()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    # ---- 바깥 ----
    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=30)

    @property
    def stopped(self) -> bool:
        return self._stop.is_set()

    @property
    def news(self) -> bool:
        """알려 줄 새 소식이 있는지."""
        return bool(self.term_note) or any(r.tasks or r.notices or r.videos or r.downloaded or r.completed or r.notes
                                           for r in self.results)

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def status(self) -> str:
        el = int(time.time() - self.started)
        done = f"{self.idx}/{len(self.courses)}과목, " if self.idx else ""  # 학기 확인 전에는 과목 수가 바뀔 수 있음
        return f"사캠 확인 중: {self.now_doing} ({done}{el // 60}분 {el % 60}초째)"

    # ---- 본체 ----
    def _run(self) -> None:
        seen = _load_seen()
        first_run = not seen
        for k in ("files", "tasks", "notices", "videos"):
            seen.setdefault(k, [])
        seen.setdefault("sizes", {})  # '과목|파일명' → 마지막으로 받았을(같았을) 때의 사캠 크기들
        # 완료로 바꾸려 했지만 사캠이 안 바꿔 준 [자료]: '과목|행 id' → {학습기간 끝, 시도 횟수}
        if not isinstance(seen.get("complete_tried"), dict):  # 예전 형식(목록)은 버리고 다시 시도
            seen["complete_tried"] = {}
        try:
            with open_context(headless=True, profile=PROFILE) as ctx:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                self.now_doing = "로그인 확인"
                try:
                    ok = ensure_login(page)
                except Exception as e:
                    self.fatal = ("사캠에 접속을 못 했어 (네트워크 확인해 봐). " if _is_network(e) else "사캠 접속 오류: ") + \
                        f"{type(e).__name__}: {str(e).splitlines()[0][:100]}"
                    return
                if not ok:
                    self.fatal = ("사캠 로그인에 실패했어. 비밀번호 바꿨으면 터미널에서 "
                                  "`python -m karen.lms setpw` 해 줘.")
                    return
                self.now_doing = "학기 확인"
                if not self._sync_semester(page):
                    return
                for i, c in enumerate(self.courses, 1):
                    if self._stop.is_set():
                        break
                    self.idx = i
                    f = Found(c)
                    try:
                        self._course(page, c, f, seen, first_run)
                    except Exception as e:
                        kind = "네트워크 문제" if _is_network(e) else "오류"
                        f.errors.append(f"{kind}로 확인을 못 끝냈어 ({type(e).__name__}: {str(e).splitlines()[0][:90]})")
                    self.results.append(f)
                    _save_seen(seen)
                    if f.errors and on_login_page(page):  # 로그인이 풀림 → 남은 과목은 헛일이라 멈추고 보고
                        f.errors.append("사캠 로그인이 풀려서 여기서 멈췄어.")
                        break
        except Exception as e:
            self.fatal = f"사캠 확인 중 오류: {type(e).__name__}: {str(e).splitlines()[0][:120]}"
        finally:
            _save_seen(seen)
            self.now_doing = "마무리"
            try:
                self.report_path = self._write_report()
            except Exception:
                self.report_path = None
            if self.on_end and not self._stop.is_set():
                try:
                    self.on_end(self.summary(), self.report_path, self.failed)
                except Exception:
                    pass

    def _sync_semester(self, page) -> bool:
        """사캠의 현재 학기·과목을 읽어 과목 목록을 맞춤. 동의가 필요해서 강의실을 못 쓰면 False."""
        from .. import semester

        try:
            self.term_note = semester.sync(page)
        except semester.AgreementRequired as e:
            self.fatal = str(e)
            return False
        except Exception as e:  # 학기 확인만 실패하면 예전 목록으로 계속
            print(f"[semester] {type(e).__name__}: {e}")
            return True
        if self.term_note:
            self.cfg = load_config()
            self.courses = list(self.cfg.courses)
        return True

    def _course(self, page, c: Course, f: Found, seen: dict, first_run: bool) -> None:
        from .lms_download import _open_course

        self.now_doing = f"{c.name} 여는 중"
        if not _open_course(page, c):
            f.errors.append("사캠 강의실에서 과목을 못 찾았어.")
            return
        cdir = self.cfg.semester_dir / c.folder
        have = LocalFiles(cdir)

        ctx = dict(cdir=cdir, have=have, seen=seen, first_run=first_run, now=datetime.now())
        self._undone: list[tuple[str, str, str]] = []  # 미완료 [자료] (행 id, 제목, 학습기간 끝 또는 "")
        self._pending: list[tuple[dict, str, dict]] = []  # (첨부, 어디서, dest_dir 인자) — 자료실·과제를 다 모은 뒤 받는다
        self._section(f, "영상 목록", lambda: self._videos(page, c, f, **ctx))
        self._section(f, "자료실", lambda: self._archive(page, c, f, **ctx))
        self._section(f, "과제", lambda: self._tasks(page, c, f, **ctx))
        self._section(f, "자료 받기", lambda: self._fetch_all(page, c, f, have, seen))
        self._section(f, "공지", lambda: self._notices(page, c, f, **ctx))
        self._quiz_sample(page, c)
        self._section(f, "자료 완료 처리", lambda: self._complete(page, c, f, have, seen))

    def _videos(self, page, c: Course, f: Found, cdir: Path, have: LocalFiles, seen: dict, first_run: bool, now: datetime) -> None:
        from .lecture_watch.videos import list_videos

        # 1) 영상: 강의수강 화면(지금 열려 있음)
        rows = page.evaluate(r"""() => [...document.querySelectorAll('li.learningRow')].map(r => ({
            id: r.id, week: r.dataset.weekno, state: r.dataset.state,
            badge: ((r.querySelector('.badge')||{}).innerText||'').trim(),
            title: ((r.querySelector('[data-act=titleDetailContents]')||{}).innerText||'').trim(),
            text: r.innerText.replace(/\s+/g, ' ')}))""")
        todo, _ = list_videos(page)
        f.unwatched = len(todo)
        remind.save_videos(c.name, todo)
        remind.save_quizzes(c.name, quiz_rows(rows, now))
        self._undone = [(r["id"], r["title"], _period_end(r["text"])) for r in rows
                        if r["badge"] == "자료" and r["id"] and r["state"] != "F"]
        for r in rows:
            if r["badge"] != "동영상" or not r["id"]:
                continue
            key = f"{c.name}|{r['id']}"
            if key in seen["videos"]:
                continue
            seen["videos"].append(key)
            if not first_run:
                f.videos.append({"week": r["week"], "title": r["title"], "done": r["state"] == "F",
                                 "no_attend": "출석 미반영" in r["text"]})

    def _archive(self, page, c: Course, f: Found, cdir: Path, have: LocalFiles, seen: dict, first_run: bool, now: datetime) -> None:
        # 2) 자료실 (여러 쪽)
        self.now_doing = f"{c.name} 자료실"
        is_list = lambda u: u.endswith("/api/v1/archive/list")  # noqa: E731
        items = _grab(page, is_list, _menu(page, "/std/archive")).get("list") or []
        for _ in range(30):
            for it in items:
                title = it.get("boarditem_title", "")
                week = it.get("week_no")
                for a in it.get("attach_file_list") or []:
                    self._pending.append((a, f"자료실 · {title}", dict(
                        hint=title, week=int(week) if str(week or "").isdigit() and int(week) > 0 else None)))
            page.wait_for_timeout(300)
            nxt = self._next_page(page)
            if nxt is None:
                break
            items = _grab(page, is_list, nxt).get("list") or []

    def _tasks(self, page, c: Course, f: Found, cdir: Path, have: LocalFiles, seen: dict, first_run: bool, now: datetime) -> None:
        # 3) 과제 (첨부 + 새 과제)
        self.now_doing = f"{c.name} 과제"
        tasks = _grab(page, lambda u: u.endswith("/api/v1/task/stdList"), _menu(page, "/std/task")).get("list") or []
        for t in tasks:
            for a in t.get("attach_file_list") or []:  # 교수님이 올린 첨부만 (내가 낸 파일은 apply_file_list)
                # 규칙(과목 규칙·키워드·실습 하위폴더)에 안 걸리면 Homework
                self._pending.append((a, f"과제 · {t.get('report_nm', '')}",
                                      dict(hint=t.get("report_nm", ""), default="Homework")))
            key = f"{c.name}|{t.get('report_no')}"
            if key in seen["tasks"]:
                continue
            due = self._due(t)
            if due is not None and due < now:  # 이미 마감 → 노션에 올릴 필요 없음
                seen["tasks"].append(key)
                continue
            if t.get("apply_yn") == "Y":
                seen["tasks"].append(key)
                continue
            info = self._to_notion(c, t, due)
            f.tasks.append(info)
            if info.get("ok"):
                seen["tasks"].append(key)

    def _notices(self, page, c: Course, f: Found, cdir: Path, have: LocalFiles, seen: dict, first_run: bool, now: datetime) -> None:
        # 4) 공지 (첫 쪽 = 최근 것들)
        self.now_doing = f"{c.name} 공지"
        notices = _grab(page, lambda u: u.endswith("/api/v1/board/notice/list"), _menu(page, "/std/notice")).get("list") or []
        week_ago = (now - timedelta(days=7)).strftime("%Y-%m-%d")
        for n in notices:
            no = n.get("boarditem_no")
            key = f"{c.name}|{no}"
            if not no or key in seen["notices"]:
                continue
            seen["notices"].append(key)
            if first_run and (n.get("insert_dt") or "") < week_ago:
                continue
            url = f"{BASE}/std/noticeDetail?no={no}&curPage=1"
            content = ""
            try:
                info = _grab(page, lambda u: u.endswith("/api/v1/board/notice/info"),
                             lambda: page.goto(url, wait_until="domcontentloaded"))
                content = info.get("boarditem_content") or ""
            except Exception as e:
                f.errors.append(f"공지 '{n.get('boarditem_title')}' 본문을 못 읽었어 ({type(e).__name__})")
            from ..lms.summary import summarize

            self.now_doing = f"{c.name} 공지 요약"
            f.notices.append({
                "title": n.get("boarditem_title", ""), "date": n.get("insert_dt_addtime") or n.get("insert_dt", ""),
                "writer": n.get("writeruser_name", ""), "url": url,
                "summary": summarize(n.get("boarditem_title", ""), content, self.cfg) if content else "(본문을 못 읽음)",
            })
            save_notice(c.name, f.notices[-1])
            page.go_back(wait_until="domcontentloaded")

    def _quiz_sample(self, page, c: Course) -> None:
        """시험/퀴즈 '목록' 화면의 응답을 견본으로 한 번 저장한다. 실패해도 사캠 확인에는 영향 없음."""
        if self._stop.is_set() or QUIZ_SAMPLE.exists():
            return
        try:
            body = _grab(page, lambda u: "/api/v1/exam" in u, _menu(page, "/std/exam"), timeout=8_000)
            if isinstance(body, dict) and body.get("list"):
                QUIZ_SAMPLE.write_text(json.dumps({"course": c.name, "body": body}, ensure_ascii=False, indent=1), encoding="utf-8")
        except Exception as e:
            print(f"(시험/퀴즈 목록 견본 못 읽음: {type(e).__name__})", flush=True)

    def _section(self, f: Found, label: str, fn) -> None:
        if self._stop.is_set():
            return
        try:
            fn()
        except Exception as e:
            msg = str(e).splitlines()[0][:90] if str(e) else ""
            kind = "네트워크 문제" if _is_network(e) else "오류"
            f.errors.append(f"{label} 확인 실패 — {kind} ({type(e).__name__}: {msg})")

    def _next_page(self, page):
        """자료실 목록(#listPage)의 다음 쪽 버튼을 누르는 함수. 마지막 쪽이면 None."""
        cur = page.locator("#listPage li.active a[data-page]")
        if not cur.count():
            return None
        n = int(cur.first.get_attribute("data-page") or 0) + 1
        nxt = page.locator(f"#listPage a[data-page='{n}']")
        if nxt.count():
            return lambda: nxt.first.click(timeout=10_000)
        more = page.locator("#listPage li:not(.disabled) a[aria-label='Next']")
        if more.count() and page.locator("#listPage a[data-page]").count() >= 5:  # 다음 묶음(6쪽~)
            return lambda: more.first.click(timeout=10_000)
        return None

    def _fetch_all(self, page, c: Course, f: Found, have: LocalFiles, seen: dict) -> None:
        self.now_doing = f"{c.name} 자료 받기"
        sizes: dict[str, set[int]] = {}  # 같은 이름 첨부가 여러 개(과제마다 같은 양식)일 수 있어 크기를 모아 둔다
        for a, _, _ in self._pending:
            sz = a.get("file_size")
            if a.get("file_name") and (isinstance(sz, int) or str(sz or "").isdigit()):
                sizes.setdefault(a["file_name"], set()).add(int(sz))
        done: set[str] = set()
        for a, where, kw in self._pending:
            name = a.get("file_name")
            if name and name not in done:  # 같은 이름은 한 번만 (두 번 받으면 서로 덮어씀)
                done.add(name)
                self._fetch(page, c, f, have, a, where, sizes.get(name, set()), seen["sizes"], **kw)

    def _fetch(self, page, c: Course, f: Found, have: LocalFiles, a: dict, where: str, sizes: set[int], known: dict,
               hint: str = "", week: int | None = None, default: str | None = None) -> None:
        """첨부 하나: 없으면 규칙대로 넣을 곳에 받고, 이름이 같은데 크기가 다르면(사캠 쪽이 바뀌었으면) 덮어쓴다."""
        name, path = a.get("file_name"), a.get("save_name")
        if not name or not path:
            return
        key, remote = f"{c.name}|{name}", sorted(sizes)
        state, old = have.check(name, sizes)
        if state == "same":
            known[key] = remote
            return
        if state != "new" and known.get(key) == remote:
            return  # 사캠 파일은 그대로 → 내 파일이 필기 등으로 바뀐 것이니 건드리지 않음
        if state == "ambiguous":
            msg = f"'{name}'이(가) 사캠에서 바뀐 것 같은데 같은 이름 파일이 여러 군데 있어서 안 바꿨어."
            if msg not in f.notes:
                f.notes.append(msg)
            return
        if state == "changed":
            if self._download(page, path, old, f, f"덮어씀 · {where}"):
                f.updated.add(old)
                known[key] = remote
            return
        dest = dest_dir(self.cfg, c, name, hint=hint, week=week, default=default) / name
        if self._download(page, path, dest, f, where):
            have.add(dest)
            known[key] = remote

    def _complete(self, page, c: Course, f: Found, have: LocalFiles, seen: dict) -> None:
        """사캠은 글 안에서 첨부를 받고 '학습종료'로 닫아야 완료로 친다. 파일은 이미 있으니 받은 것은 버린다."""
        from .lms_download import Item, _close_item, _open_course, _open_item

        tried = seen["complete_tried"]

        def tries(row_id: str, end: str) -> int:
            """지금 학습기간으로 시도해 본 횟수 (교수님이 기간을 바꾸면 처음부터 다시 센다)."""
            t = tried.get(f"{c.name}|{row_id}") or {}
            return t.get("n", 0) if t.get("end") == end else 0

        todo = [(i, t, end) for i, t, end in self._undone if tries(i, end) < COMPLETE_TRIES]
        if not todo:
            return
        self.now_doing = f"{c.name} 자료 완료 처리"
        ready = False  # 강의수강 화면이 열려 있는지 (앞 항목이 실패했으면 다시 연다)
        for row_id, title, end in todo:
            if self._stop.is_set():
                return
            if not ready and not _open_course(page, c):
                raise RuntimeError("강의수강 화면을 못 열었어")
            ready = False
            try:
                fr = _open_item(page, Item(row_id, 0, title))
                links = fr.locator("a[data-act=downloadFile]")
                try:  # 첨부 링크는 화면보다 늦게 그려질 수 있다
                    links.first.wait_for(state="attached", timeout=3_000)
                    page.wait_for_timeout(500)
                except Exception:
                    if on_login_page(page):
                        raise
                names = [links.nth(k).inner_text().strip() for k in range(links.count())]
                if any(n not in have for n in names):  # 아직 못 받은 첨부가 있으면 완료로 바꾸지 않음
                    _close_item(page)
                    ready = True
                    continue
                for k in range(len(names)):
                    with page.expect_download(timeout=120_000) as dl:
                        links.nth(k).click()
                    dl.value.path()  # 끝까지 받아질 때까지 기다림
                    dl.value.delete()
                _close_item(page)
                if self._is_done(page, c, row_id):
                    f.completed.append(title)
                    tried.pop(f"{c.name}|{row_id}", None)
                else:
                    n = tries(row_id, end) + 1
                    tried[f"{c.name}|{row_id}"] = {"end": end, "n": n}
                    if not names:
                        if n == 1:
                            f.notes.append(f"'{title}' 받을 첨부가 안 보여서 완료로 못 바꿨어.")
                    elif end and datetime.fromisoformat(end) < datetime.now():  # 어쩔 수 없는 것 → 처음 한 번만 알림
                        if n == 1:
                            f.notes.append(f"'{title}' 학습기간({end[5:10].replace('-', '/')}까지)이 지나 완료로 못 바꿨어.")
                    elif n == 1:
                        f.notes.append(f"'{title}' 파일은 있는데 사캠에서 완료로 안 바뀌었어.")
                ready = True
            except Exception as e:
                f.errors.append(f"'{title}' 완료 처리 실패 ({type(e).__name__})")

    def _is_done(self, page, c: Course, row_id: str) -> bool:
        """항목이 완료로 바뀌었는지. 화면 갱신이 늦을 수 있어, 안 바뀌었으면 강의실을 다시 열어 한 번 더 본다."""
        from .lms_download import _open_course

        done = page.locator(f"[id='{row_id}'][data-state='F']")
        try:
            done.wait_for(state="attached", timeout=8_000)
            return True
        except Exception:
            if on_login_page(page):
                raise
        if not _open_course(page, c):
            raise RuntimeError("강의수강 화면을 못 열었어")
        return done.count() > 0

    def _download(self, page, path: str, dest: Path, f: Found, where: str) -> bool:
        url = f"{BASE}/file{path}"
        try:
            r = page.request.get(url, timeout=120_000)
            ctype = (r.headers.get("content-type") or "").lower()
            if not r.ok or "text/html" in ctype:
                f.errors.append(f"'{dest.name}' 받기 실패 (HTTP {r.status})")
                return False
            body = r.body()
            write_over(dest, lambda tmp: tmp.write_bytes(body))
            f.downloaded.append((where, dest))
            return True
        except PermissionError:
            f.errors.append(f"'{dest.name}' 파일이 열려 있어서 저장을 못 했어. 닫고 다시 확인시켜 줘.")
            return False
        except Exception as e:
            kind = "네트워크 문제" if _is_network(e) else type(e).__name__
            f.errors.append(f"'{dest.name}' 받기 실패 ({kind})")
            return False

    @staticmethod
    def _due(t: dict) -> datetime | None:
        try:
            return datetime.strptime(f"{t.get('apply_end_dt')} {t.get('apply_end_tm') or '23:59'}", "%Y-%m-%d %H:%M")
        except (TypeError, ValueError):
            return None

    def _to_notion(self, c: Course, t: dict, due: datetime | None) -> dict:
        from .. import notion
        from ..lms.summary import html_to_text

        name = t.get("report_nm") or "과제"
        period = f"{t.get('apply_str_dt', '')} {t.get('apply_str_tm', '')} ~ {t.get('apply_end_dt', '')} {t.get('apply_end_tm', '')}".strip()
        if t.get("add_apply_end_dt"):
            period += f" (추가 제출 ~{t['add_apply_end_dt']})"
        content = html_to_text(t.get("report_content") or "")
        files = [a.get("file_name") for a in t.get("attach_file_list") or [] if a.get("file_name")]
        info = {"course": c.name, "name": name, "due": due.strftime("%m/%d %H:%M") if due else "마감 미정",
                "ok": False, "url": None, "note": ""}
        try:
            existing = notion.find_task(name, (c.name, *c.aliases, short_name(c)), self.cfg)
            if existing:
                info.update(ok=True, url=existing, note="이미 노션에 있음")
                return info
            memo = " ".join(content.split())[:150] or name
            info["url"] = notion.add_task(
                f"{short_name(c)} {name}" if "과제" in name else f"{short_name(c)} 과제 ({name})", due.strftime("%Y-%m-%dT%H:%M:00+09:00") if due else None,
                memo, c.name, period, content, files, f"{BASE}/std/task", self.cfg)
            info.update(ok=True, note="노션에 올림")
        except Exception as e:
            info["note"] = f"노션 등록 실패: {e}"
        return info

    # ---- 결과 ----
    @property
    def failed(self) -> bool:
        return bool(self.fatal) or any(r.errors for r in self.results) or any(
            not t["ok"] for r in self.results for t in r.tasks)

    def summary(self) -> str:
        """음성은 첫 줄만 읽으므로 첫 줄에 요약."""
        if self.fatal:
            return self.fatal
        R = self.results
        nd = sum(len(r.downloaded) for r in R)
        nt = sum(len(r.tasks) for r in R)
        nn = sum(len(r.notices) for r in R)
        nv = sum(len(r.videos) for r in R)
        uw = sum(r.unwatched for r in R)
        parts = []
        if nd:
            nu = sum(len(r.updated) for r in R)
            parts.append(f"자료 {nd}개 받음" + (f"(덮어씀 {nu}개)" if nu else ""))
        nc = sum(len(r.completed) for r in R)
        if nc:
            parts.append(f"자료 {nc}개 완료 처리")
        if nt:
            parts.append(f"새 과제 {nt}개")
        if nn:
            parts.append(f"새 공지 {nn}개")
        if nv:
            parts.append(f"새 영상 {nv}개")
        na = sum(len(r.notes) for r in R)
        if na:
            parts.append(f"알림 {na}개")
        head = "사캠 확인 끝: " + (", ".join(parts) if parts else "새로운 건 없어") + "."
        if uw:
            head += f" 볼 영상 {uw}개 남았어."
        if self.term_note:
            head = self.term_note + " " + head
        lines = [head]
        for r in R:
            for t in r.tasks:
                lines.append(f"• [과제] {r.course.name} {t['name']} (~{t['due']}) — {t['note']}")
        for r in R:
            for n in r.notices:
                lines.append(f"• [공지] {r.course.name} {n['title']}: {n['summary']}")
        for r in R:
            for v in r.videos:
                lines.append(f"• [영상] {r.course.name} {v['week']}주차 {v['title']}")
        for r in R:
            for where, p in r.downloaded:
                lines.append(f"• [자료{' 덮어씀' if p in r.updated else ''}] {r.course.name} {p.name}")
        for r in R:
            for t in r.completed:
                lines.append(f"• [완료 처리] {r.course.name} {t}")
        for r in R:
            for t in r.notes:
                lines.append(f"• [알림] {r.course.name}: {t}")
        for r in R:
            for e in r.errors:
                lines.append(f"• [실패] {r.course.name}: {e}")
        return "\n".join(lines)

    def detail_doc(self) -> dict:
        """캐런 창 '자세히 보기'에 넣을 내용 (errors.py의 doc 꼴)."""
        from ..errors import redact

        R = self.results
        rows: list[tuple[str, str, str | None]] = [("dim", time.strftime("%Y-%m-%d %H:%M"), None)]

        def block(title: str, items: list[list[tuple[str, str, str | None]]]) -> None:
            if items:
                rows.append(("h", f"{title} {len(items)}", None))
                for it in items:
                    rows.extend(it)

        if self.fatal:
            rows.append(("err", redact(self.fatal), None))
        block("실패", [[("err", redact(f"{r.course.name}: {x}"), None)] for r in R for x in r.errors])
        block("새 과제", [
            [("p" if t["ok"] else "err", f"{r.course.name} · {t['name']}", None),
             ("dim", redact(f"마감 {t['due']} · {t['note']}"), None)]
            + ([("dim", "노션에서 열기", t["url"])] if t.get("url") else [])
            + [("dim", "사캠 과제 열기", f"{BASE}/std/task")]
            for r in R for t in r.tasks])
        block("새 공지", [
            [("p", f"{r.course.name} · {n['title']}", n["url"]), ("dim", f"{n['date']} · {n['writer']}", None),
             ("p", n["summary"], None)]
            for r in R for n in r.notices])
        block("새 영상", [
            [("p", f"{r.course.name} {v['week']}주차 {v['title']}" + (" · 출석 미반영" if v["no_attend"] else "")
              + (" · 완료" if v["done"] else ""), None)]
            for r in R for v in r.videos])
        block("받은 자료", [
            [("p", f"{r.course.name} · {p.name}", str(p)), ("dim", f"{w} → 폴더 열기", str(p.parent))]
            for r in R for w, p in r.downloaded])
        block("완료 처리한 자료", [[("p", f"{r.course.name} · {t}", None)] for r in R for t in r.completed])
        block("알림", [[("p", f"{r.course.name} · {t}", None)] for r in R for t in r.notes])
        block("볼 영상 (출석 반영·기간 안·미완료)", [
            [("p", f"{r.course.name} {r.unwatched}개", None)] for r in R if r.unwatched])
        quiet = [r.course.name for r in R if not (r.errors or r.tasks or r.notices or r.videos or r.downloaded or r.completed or r.notes)]
        if quiet:
            rows.append(("dim", "새 소식 없음: " + ", ".join(quiet), None))
        return {"title": "사캠 확인 자세히 보기", "rows": rows}

    def _write_report(self) -> Path:
        """링크를 눌러 볼 수 있는 HTML 보고서 (기록용. 캐런 창은 detail_doc을 보여 줌)."""
        e = html.escape
        REPORTS.mkdir(parents=True, exist_ok=True)
        out = REPORTS / f"사캠확인_{time.strftime('%Y%m%d_%H%M')}.html"
        sec: list[str] = []

        def block(title: str, rows: list[str]) -> None:
            if rows:
                sec.append(f"<h2>{e(title)} <span class=n>{len(rows)}</span></h2><ul>" + "".join(rows) + "</ul>")

        R = self.results
        if self.fatal:
            sec.append(f"<p class=err>{e(self.fatal)}</p>")
        block("실패", [f"<li class=err><b>{e(r.course.name)}</b> {e(x)}</li>" for r in R for x in r.errors])
        block("새 과제", [
            f"<li><b>{e(r.course.name)}</b> {e(t['name'])} <span class=d>마감 {e(t['due'])}</span><br>"
            f"<span class=d>{e(t['note'])}</span>"
            + (f" · <a href='{e(t['url'])}'>노션에서 열기</a>" if t.get("url") else "")
            + f" · <a href='{BASE}/std/task'>사캠 과제</a></li>"
            for r in R for t in r.tasks])
        block("새 공지", [
            f"<li><b>{e(r.course.name)}</b> <a href='{e(n['url'])}'>{e(n['title'])}</a> "
            f"<span class=d>{e(n['date'])} · {e(n['writer'])}</span><br>{e(n['summary'])}</li>"
            for r in R for n in r.notices])
        block("새 영상", [
            f"<li><b>{e(r.course.name)}</b> {e(str(v['week']))}주차 {e(v['title'])}"
            f"<span class=d>{' · 출석 미반영' if v['no_attend'] else ''}{' · 완료' if v['done'] else ''}</span></li>"
            for r in R for v in r.videos])
        block("받은 자료", [
            f"<li><b>{e(r.course.name)}</b> <a href='{e(p.as_uri())}'>{e(p.name)}</a> "
            f"<span class=d>{e(w)} → <a href='{e(p.parent.as_uri())}'>폴더 열기</a></span></li>"
            for r in R for w, p in r.downloaded])
        block("완료 처리한 자료", [f"<li><b>{e(r.course.name)}</b> {e(t)}</li>" for r in R for t in r.completed])
        block("알림", [f"<li><b>{e(r.course.name)}</b> {e(t)}</li>" for r in R for t in r.notes])
        block("볼 영상 (출석 반영·기간 안·미완료)", [
            f"<li><b>{e(r.course.name)}</b> {r.unwatched}개</li>" for r in R if r.unwatched])
        quiet = [r.course.name for r in R if not (r.errors or r.tasks or r.notices or r.videos or r.downloaded or r.completed or r.notes)]
        if quiet:
            sec.append(f"<p class=d>새 소식 없음: {e(', '.join(quiet))}</p>")
        out.write_text(f"""<!doctype html><html lang=ko><meta charset=utf-8>
<title>사캠 확인 {time.strftime('%m/%d %H:%M')}</title>
<style>
body{{font-family:'Malgun Gothic',sans-serif;max-width:820px;margin:32px auto;padding:0 16px;background:#0f1410;color:#d8f5dc}}
h1{{color:#5bff8a;font-size:22px}} h2{{color:#9fe8b0;font-size:16px;border-bottom:1px solid #284a31;padding-bottom:4px;margin-top:28px}}
.n{{background:#1f3a27;border-radius:9px;padding:0 8px;font-size:12px}} li{{margin:8px 0;line-height:1.55}}
a{{color:#7cc7ff}} .d{{color:#8aa892;font-size:13px}} .err{{color:#ff8080}} p.note{{color:#8aa892;font-size:12px}}
</style>
<h1>사캠 확인 · {time.strftime('%Y-%m-%d %H:%M')}</h1>
{''.join(sec) or '<p>새로운 건 없어.</p>'}
<p class=note>공지 링크는 사캠에서 그 과목 강의실이 열려 있어야 바로 보여 (아니면 사캠 홈으로 갈 수 있어).</p>
</html>""", encoding="utf-8")
        _prune_reports()
        return out


_active: Checker | None = None


def active() -> Checker | None:
    return _active if _active is not None and _active.running else None


@tool(
    name="lms_check",
    description=(
        "사캠 확인: 충남대 사이버캠퍼스의 수강 중인 모든 과목을 훑어서 자료실·과제란의 새 첨부파일을 과목 폴더로 받고, "
        "새 과제는 노션 할 일 목록에 올리고, 새 공지(요약)·새 영상을 보고한다. "
        "'사캠 확인', '사캠 새 거 있어?', '사이버캠퍼스 확인해줘'."
    ),
)
def lms_check() -> ToolResult:
    if active():
        return ToolResult(_active.status())
    begin()
    return ToolResult("사캠 확인 시작할게. 끝나면 알려 줄게.")  # 과목 수는 학기 확인 뒤에 정해짐


def begin(auto: bool = False) -> Checker:
    """뒤에서 시작. auto: 매일 하는 자동 확인 → 이력만 남기고, 보여 주는 것은 부른 쪽(daily.py)이 함."""
    global _active
    from .. import history
    from .. import io as kio

    cfg = load_config()
    _active = Checker(cfg, list(cfg.courses))
    c = _active

    def on_end(msg: str, report: Path | None, failed: bool) -> None:
        history.record("lms_check", {}, not failed, msg, time.time() - c.started, by="auto" if auto else None)
        if auto:
            return
        if failed:
            kio.error(msg, doc=c.detail_doc())
        else:
            kio.say(msg)
            kio.emit("doc", c.detail_doc())

    c.on_end = on_end
    c.start()
    return c


def shutdown() -> str | None:
    c = active()
    if c is None:
        return None
    c.stop()
    return "사캠 확인 멈췄어."
