"""사이버캠퍼스(dcs-learning.cnu.ac.kr) '강의수강'의 주차별 [자료] 첨부파일을 과목 폴더로 내려받는다.

규칙 기반 브라우저 자동화(Playwright). 로그인은 `python -m karen.lms login`으로 미리 해둔 세션을 쓴다.
이미 과목 폴더 어딘가에 같은 이름의 파일이 있으면 건너뛴다.
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass
from pathlib import Path

from ..config import Config, Course, load_config
from ..lms.browser import BASE, ensure_login, open_context
from ..registry import ToolResult, tool
from .organize_files import _subdir, resolve_course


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
    raise TimeoutError(f"'{item.title}' 자료 화면이 열리지 않았어요")


def _existing_names(folder: Path) -> set[str]:
    return {p.name for p in folder.rglob("*") if p.is_file()} if folder.exists() else set()


def _run(cfg: Config, course: Course, week: int | None, all_weeks: bool, dry_run: bool) -> ToolResult:
    course_dir = cfg.semester_dir / course.folder
    have = _existing_names(course_dir)
    with open_context(headless=True) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        if not ensure_login(page):
            return ToolResult(
                "사이버캠퍼스 로그인에 실패했어요. 계정을 저장하지 않았거나 비밀번호가 바뀌었으면 "
                "터미널에서 `python -m karen.lms setpw`, 아니면 `python -m karen.lms login` 후 다시 시켜주세요."
            )
        if not _open_course(page, course):
            return ToolResult(f"사이버캠퍼스 강의실에서 '{course.name}' 과목을 찾지 못했어요.")
        items = _list_items(page)
        if not items:
            return ToolResult(f"{course.name} 강의수강에 [자료] 항목이 없어요.")
        if week is not None:
            items = [i for i in items if i.week == week]
            if not items:
                return ToolResult(f"{course.name} {week}주차에는 [자료]가 없어요.")
        elif not all_weeks:
            latest = max(i.week for i in items)
            items = [i for i in items if i.week == latest]

        planned: list[tuple[Item, int, str, Path]] = []  # (항목, 링크순번, 파일명, 저장경로)
        skipped: list[str] = []
        for n, item in enumerate(items):
            try:
                fr = _open_item(page, item)
            except Exception:
                _open_course(page, course)  # 모달 등으로 막히면 페이지를 다시 열고 한 번 더
                fr = _open_item(page, item)
            links = fr.locator("a[data-act=downloadFile]")
            for k in range(links.count()):
                name = links.nth(k).inner_text().strip()
                if name in have:
                    skipped.append(name)
                    continue
                sub = _subdir(cfg, course, name)
                dest = (course_dir / sub / name) if sub else (course_dir / name)
                if dry_run:
                    planned.append((item, k, name, dest))
                    continue
                dest.parent.mkdir(parents=True, exist_ok=True)
                with page.expect_download(timeout=120_000) as dl:
                    links.nth(k).click()
                dl.value.save_as(str(dest))
                have.add(name)
                planned.append((item, k, name, dest))
            if n < len(items) - 1:
                _open_course(page, course)  # 다음 항목은 깨끗한 페이지에서

    verb = "받을 파일" if dry_run else "받은 파일"
    lines = [f"{course.name} {verb} {len(planned)}개:"] if planned else [f"{course.name}: 새로 받을 파일이 없어요."]
    for item, _, name, dest in planned:
        lines.append(f"  [{item.week}주차 {item.title}] {name}  ->  {dest.parent.relative_to(cfg.lectures_root)}")
    if skipped:
        lines.append(f"(이미 있는 파일 {len(skipped)}개 건너뜀: {', '.join(skipped[:5])}{' …' if len(skipped) > 5 else ''})")
    return ToolResult("\n".join(lines), changed=bool(planned))


@tool(
    name="lms_download",
    description=(
        "충남대 사이버캠퍼스(LMS)의 강의수강 페이지에서 주차별 강의자료 첨부파일(pdf 등)을 내려받아 과목 폴더에 저장한다. "
        "주차를 말하지 않으면 가장 최근 주차, '전체/다'라고 하면 모든 주차 중 아직 없는 파일만 받는다."
    ),
    parameters={
        "course": {"type": "string", "description": "과목명(줄임말 가능, 예: 컴구, 알고리즘)"},
        "week": {"type": "integer", "description": "특정 주차 번호(예: 13). 말하지 않았으면 생략."},
        "all_weeks": {"type": "boolean", "description": "모든 주차 자료를 받으라고 했으면 true."},
    },
    required=["course"],
    confirm=True,
)
def lms_download(course: str, week: int | None = None, all_weeks: bool = False, dry_run: bool = False) -> ToolResult:
    from .lecture_watch import is_watching  # 순환 import 피하려고 여기서

    if is_watching():
        return ToolResult("강의를 틀어 두는 동안은 같은 크롬 프로필을 써서 자료를 받을 수 없어요. 시청이 끝난 뒤 다시 시켜주세요.")
    cfg = load_config()
    c = resolve_course(cfg, course)
    if c is None:
        names = ", ".join(x.name for x in cfg.courses)
        return ToolResult(f"'{course}' 과목을 모르겠어요. 등록된 과목: {names}")
    try:
        return _run(cfg, c, week, all_weeks, dry_run)
    except Exception as e:
        return ToolResult(f"사이버캠퍼스 작업 중 오류: {type(e).__name__}: {e}")
