"""사이버캠퍼스(dcs-learning.cnu.ac.kr) '강의수강'의 주차별 [자료] 첨부파일을 과목 폴더로 내려받는다.

규칙 기반 브라우저 자동화(Playwright). 로그인은 `python -m karen.lms login`으로 미리 해둔 세션을 쓴다.
이미 과목 폴더 어딘가에 같은 이름·같은 크기의 파일이 있으면 건너뛴다. 이름이 같고 크기가 다르면 그 자리에 덮어쓴다.
새 파일을 넣을 곳은 organize_files.dest_dir 규칙.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..config import ROOT, Config, Course, load_config
from ..lms.browser import BASE, ensure_login, open_context
from ..registry import ToolResult, tool
from .local_files import LocalFiles, write_over
from .organize_files import dest_dir, resolve_course, resolve_course_smart


@dataclass
class Item:
    row_id: str
    week: int
    title: str


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s)


def _open_course(page, course: Course) -> bool:
    """강의실 목록에서 과목 카드를 눌러 '강의수강' 페이지까지 이동."""
    page.goto(f"{BASE}/std/myLecture", wait_until="networkidle")
    try:  # 과목 카드는 API 응답 후 늦게 그려진다
        page.wait_for_selector('li.title.link[data-act="moveLecture"]', state="attached", timeout=15000)
    except Exception:
        return False
    names = page.eval_on_selector_all(
        'li.title.link[data-act="moveLecture"]', "els => els.map(e => e.dataset.coursenm)"
    )
    target = next((n for n in names if _norm(n) == _norm(course.name)), None)
    if target is None:
        return False
    page.locator(f'li.title.link[data-act="moveLecture"][data-coursenm="{target}"]').first.click()
    page.wait_for_load_state("networkidle")
    page.get_by_role("link", name="강의수강", exact=True).first.click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1000)
    # 지난 주차는 접혀 있어 클릭이 안 되므로 전체 주차를 펼친다
    btn = page.locator('button[data-act="showAllWeek"][data-status="open"]')
    if btn.count() and btn.first.is_visible():
        btn.first.click()
        page.wait_for_timeout(800)
    return True


def _list_items(page) -> list[Item]:
    rows = page.evaluate(
        """() => [...document.querySelectorAll('li.learningRow')].map(r => ({
            id: r.id, week: r.dataset.weekno,
            type: ((r.querySelector('.badge')||{}).innerText||'').trim(),
            title: ((r.querySelector('[data-act=titleDetailContents]')||{}).innerText||'').trim()}))"""
    )
    return [Item(r["id"], int(r["week"]), r["title"]) for r in rows if r["id"] and r["week"] and r["type"] == "자료"]


def _open_item(page, item: Item, timeout: float = 10.0):
    """항목을 눌러 자료 상세(archiveView 프레임)를 열고 그 프레임을 반환."""
    page.locator(f"#{item.row_id} [data-act=titleDetailContents]").click(timeout=5000)
    end = time.time() + timeout
    while time.time() < end:
        for fr in page.frames:
            if "archiveView" in fr.url:
                try:
                    if fr.locator("#boardItemTitle").inner_text(timeout=500).strip() == item.title:
                        fr.locator("#attachFileList").wait_for(state="attached", timeout=3000)
                        return fr
                except Exception:
                    pass
        page.wait_for_timeout(300)
    raise TimeoutError(f"'{item.title}' 자료 화면이 안 열렸어")


def _close_item(page) -> None:
    """자료 상세 팝업을 닫는다('학습종료' 버튼). 안 닫으면 팝업이 목록을 가려 다음 항목 클릭이 5초 뒤 실패하고,
    강의실을 처음부터 다시 여느라(약 6초) 항목마다 10초 넘게 버리게 된다. Esc로는 안 닫힌다."""
    btn = page.locator("#btnPreviewClose")
    try:
        if btn.count() and btn.first.is_visible():
            btn.first.click(timeout=3_000)
            page.locator("#previewFrame").first.wait_for(state="hidden", timeout=5_000)
    except Exception:
        pass  # 못 닫았으면 다음 항목에서 예전처럼 강의실을 다시 열어 복구


# 항목별 첨부파일 {이름: 크기} 캐시. 지난 주차 자료는 거의 안 바뀌므로, 이미 다 받은 항목은 다시 열지 않는다.
ITEMS_CACHE = ROOT / "data" / "lms_items.json"
FRESH_WEEKS = 2  # 최근 이만큼의 주차는 캐시가 있어도 항상 다시 연다(교수님이 파일을 더 올릴 수 있음)
PLAN_TTL = 600  # 미리보기 결과를 실제 실행에 재사용하는 시간(초)
_plans: dict[tuple, tuple[float, dict[str, list[tuple[Item, str, Path]]]]] = {}


def _load_cache() -> dict[str, dict[str, int | None]]:
    try:
        return json.loads(ITEMS_CACHE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cache(cache: dict[str, dict[str, int | None]]) -> None:
    try:
        ITEMS_CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _remote_size(page, file_path: str) -> int | None:
    try:
        r = page.request.head(f"{BASE}/file{file_path}", timeout=15_000)
        n = r.headers.get("content-length")
        return int(n) if r.ok and n and n.isdigit() else None
    except Exception:
        return None


def _progress(text: str) -> None:
    """GUI 상태 줄에 진행 상황 표시('알고리즘 확인 중 (2/7)'). 빈 문자열이면 지움."""
    from .. import io as kio

    kio.emit("progress", text)


@dataclass
class CourseRes:
    course: Course
    planned: list[tuple[Item, str, Path]] = field(default_factory=list)  # (항목, 파일명, 저장경로)
    updated: set[str] = field(default_factory=set)  # planned 중 크기가 달라 갱신하는 파일명
    skipped: list[str] = field(default_factory=list)  # 이미 있는 파일
    notes: list[str] = field(default_factory=list)  # 갱신 못 한 것 등
    note: str | None = None  # 과목을 못 찾음 등


def _run(cfg: Config, courses: list[Course], week: int | None, all_weeks: bool, dry_run: bool,
         every: bool = False) -> ToolResult:
    """every: 과목을 안 말해서 전체 과목을 훑는 중 (사캠 학기가 바뀌었으면 새 과목 목록으로)."""
    from .. import semester

    key = (tuple(c.name for c in courses), week, all_weeks)
    multi = len(courses) > 1
    plan = None
    if not dry_run:  # 방금 미리보기를 했으면 다시 훑지 않고 받을 것만 받는다
        saved = _plans.pop(key, None)
        if saved and time.time() - saved[0] < PLAN_TTL:
            plan = saved[1]
            courses = [c for c in courses if plan.get(c.name)]
    cache = _load_cache()
    results: list[CourseRes] = []
    term_note = None
    try:
        with open_context(headless=True) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            _progress("사이버캠퍼스 로그인 확인 중")
            if not ensure_login(page):
                return ToolResult(
                    "사이버캠퍼스 로그인에 실패했어. 계정을 저장 안 했거나 비밀번호 바꿨으면 "
                    "터미널에서 `python -m karen.lms setpw`, 아니면 `python -m karen.lms login` 하고 다시 시켜 줘.",
                    ok=False,
                )
            try:
                term_note = semester.sync(page)
            except semester.AgreementRequired as e:
                return ToolResult(str(e), ok=False)
            except Exception as e:  # 학기 확인만 실패하면 예전 목록으로 계속
                print(f"[semester] {type(e).__name__}: {e}")
            if term_note:
                cfg = load_config()
                if every:
                    courses = list(cfg.courses)
                    multi = len(courses) > 1
            for n, course in enumerate(courses, 1):  # 과목을 안 말했으면 전부 한 브라우저로 훑는다
                _progress(f"{course.name} {'확인' if dry_run else '받는'} 중 ({n}/{len(courses)})")
                try:
                    todo = plan.get(course.name) if plan else None
                    results.append(_run_course(cfg, page, course, week, all_weeks, dry_run, cache, todo))
                except Exception as e:
                    if not multi:
                        raise
                    results.append(CourseRes(course, note=f"오류 {type(e).__name__}: {str(e).splitlines()[0][:80]}"))
    finally:
        _save_cache(cache)
        _progress("")
    if dry_run:
        _plans[key] = (time.time(), {r.course.name: r.planned for r in results if r.planned})
    res = _format(cfg, results, dry_run, multi)
    if term_note:
        res.text = term_note + "\n" + res.text
    return res


def _format(cfg: Config, results: list[CourseRes], dry_run: bool, multi: bool) -> ToolResult:
    total = sum(len(r.planned) for r in results)
    skipped = [x for r in results for x in r.skipped]
    if not multi:  # 한 과목: 예전과 같은 모양
        if not results:
            return ToolResult("새로 올라온 자료는 없어.")
        r = results[0]
        if r.note:
            return ToolResult(f"{r.course.name}: {r.note}", ok="오류" not in r.note and "찾지 못" not in r.note)
        lines = [f"{r.course.name} 자료 {total}개를 {'받을게' if dry_run else '받아 왔어'}:"] if total else [f"{r.course.name}에는 새로 올라온 자료가 없어."]
    else:  # 음성은 첫 줄만 읽으므로 첫 줄에 요약
        n = sum(1 for r in results if r.planned)
        lines = [f"{n}과목에서 자료 {total}개를 {'받을게' if dry_run else '받아 왔어'}:"] if total else ["새로 올라온 자료는 없어."]
    for r in results:
        head = f"{r.course.name} " if multi else ""
        for item, name, dest in r.planned:
            tag = " (크기가 달라 덮어씀)" if name in r.updated else ""
            lines.append(f"  [{head}{item.week}주차 {item.title}] {name}  ->  {dest.parent.relative_to(cfg.lectures_root)}{tag}")
    if multi:
        empty = [r.course.name for r in results if not r.planned and not r.note]
        if empty:
            lines.append(f"새 자료 없음: {', '.join(empty)}")
        lines += [f"{r.course.name}: {r.note}" for r in results if r.note]
    lines += [f"{r.course.name + ': ' if multi else ''}{n}" for r in results for n in r.notes]
    if skipped:
        lines.append(f"(이미 받아 둔 파일 {len(skipped)}개는 건너뛰었어: {', '.join(skipped[:5])}{' …' if len(skipped) > 5 else ''})")
    return ToolResult("\n".join(lines), changed=bool(total), ok=not any(r.note and "오류" in r.note for r in results))


def _run_course(
    cfg: Config,
    page,
    course: Course,
    week: int | None,
    all_weeks: bool,
    dry_run: bool,
    cache: dict[str, dict[str, int | None]],
    todo: list[tuple[Item, str, Path]] | None = None,
) -> CourseRes:
    """todo를 주면(미리보기에서 정해 둔 목록) 그 항목만 열어 그 파일만 받는다."""
    course_dir = cfg.semester_dir / course.folder
    have = LocalFiles(course_dir)
    res = CourseRes(course)
    if not _open_course(page, course):
        res.note = "사이버캠퍼스 강의실에서 과목을 못 찾았어."
        return res
    wanted: dict[str, set[str]] | None = None
    use_cache, latest = False, 0
    if todo is not None:
        items = list({it.row_id: it for it, _, _ in todo}.values())
        wanted = {}
        for it, name, _ in todo:
            wanted.setdefault(it.row_id, set()).add(name)
    else:
        items = _list_items(page)
        if not items:
            res.note = "강의수강에 [자료] 항목이 없어."
            return res
        latest = max(i.week for i in items)
        if week is not None:
            items = [i for i in items if i.week == week]
            if not items:
                res.note = f"{week}주차에는 [자료]가 없어."
                return res
        elif not all_weeks:
            items = [i for i in items if i.week == latest]
        use_cache = all_weeks and week is None

    def other_sizes(name: str, ck: str) -> set[int]:
        """같은 과목 다른 항목에 같은 이름 첨부가 있으면 그 크기도 '사캠에 있는 버전'으로 친다(서로 덮어쓰기 방지)."""
        return {v[name] for k, v in cache.items() if k != ck and k.startswith(f"{course.name}|")
                and isinstance(v, dict) and isinstance(v.get(name), int)}

    for item in items:
        ck = f"{course.name}|{item.row_id}"
        old = cache.get(ck)
        if use_cache and item.week <= latest - FRESH_WEEKS and isinstance(old, dict) and all(
                have.check(n, sz)[0] == "same" for n, sz in old.items()):
            res.skipped += list(old)  # 지난 주차이고 같은 파일이 다 있음 → 열어 볼 필요 없음
            continue
        try:
            fr = _open_item(page, item)
        except Exception:
            _open_course(page, course)  # 모달 등으로 막히면 페이지를 다시 열고 한 번 더
            fr = _open_item(page, item)
        links = fr.locator("a[data-act=downloadFile]")
        # 링크 옆 '바로보기' 버튼에 서버 경로가 있음 → HEAD로 크기만 확인 (같은 이름 파일이 있을 때만)
        paths = fr.eval_on_selector_all(
            "#attachFileList li", "lis => lis.map(li => (li.querySelector('.btn_filedown')||{getAttribute:()=>null}).getAttribute('file_path'))")
        names = [links.nth(k).inner_text().strip() for k in range(links.count())]
        sizes: dict[str, int | None] = {}
        for k, name in enumerate(names):
            sz = None
            if name in have and k < len(paths) and paths[k]:
                sz = _remote_size(page, paths[k])
            sizes[name] = sz
            state, old_path = have.check(name, ({sz} | other_sizes(name, ck)) if sz is not None else None)
            if state == "same":
                res.skipped.append(name)
                continue
            if state == "ambiguous":
                res.notes.append(f"'{name}'이(가) 사캠에서 바뀐 것 같은데 같은 이름 파일이 여러 군데 있어서 안 바꿨어.")
                continue
            if wanted is not None and name not in wanted.get(item.row_id, ()):
                continue  # 미리보기 뒤에 새로 올라온(바뀐) 파일은 확인받지 않았으니 받지 않음
            dest = old_path if state == "changed" else dest_dir(cfg, course, name, hint=item.title, week=item.week) / name
            if state == "changed":
                res.updated.add(name)
            if not dry_run:
                with page.expect_download(timeout=120_000) as dl:
                    links.nth(k).click()
                write_over(dest, lambda tmp: dl.value.save_as(str(tmp)))
                have.add(dest)
            res.planned.append((item, name, dest))
        cache[ck] = sizes
        _close_item(page)
    return res


@tool(
    name="lms_download",
    description=(
        "충남대 사이버캠퍼스(LMS)의 강의수강 페이지에서 주차별 강의자료 첨부파일(pdf 등)을 내려받아 과목 폴더에 저장한다. "
        "주차를 말하지 않으면 가장 최근 주차, '전체/다'라고 하면 모든 주차 중 아직 없는 파일만 받는다. "
        "과목을 말하지 않으면 등록된 모든 과목을 훑는다."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 컴구, 알고리즘). 말하지 않았으면 생략(전체 과목)."},
        "week": {"type": "integer", "description": "특정 주차 번호(예: 13). 말하지 않았으면 생략."},
        "all_weeks": {"type": "boolean", "description": "모든 주차 자료를 받으라고 했으면 true."},
    },
    required=[],
    confirm=True,
)
def lms_download(course: str | None = None, week: int | None = None, all_weeks: bool = False, dry_run: bool = False) -> ToolResult:
    from .lecture_watch import is_watching  # 순환 import 피하려고 여기서

    if is_watching():
        return ToolResult("강의를 틀어 두는 동안은 같은 크롬 프로필을 써서 자료를 못 받아. 시청 끝나면 다시 시켜 줘.", ok=False)
    cfg = load_config()
    if course and course.strip():
        c = resolve_course_smart(cfg, course)
        if c is None:
            names = ", ".join(x.name for x in cfg.courses)
            return ToolResult(f"'{course}'는 내가 모르는 과목인데? 등록된 과목은 {names}야.", ok=False)
        courses = [c]
    else:
        courses = list(cfg.courses)
    try:
        return _run(cfg, courses, week, all_weeks, dry_run, every=not (course and course.strip()))
    except Exception as e:
        return ToolResult(f"앗, 사이버캠퍼스에서 작업하다 문제가 생겼어. ({type(e).__name__}: {e})", ok=False, exc=e)
