"""다운로드 폴더의 강의자료를 과목 폴더로 옮긴다. 규칙 기반, 되돌리기 지원."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from ..config import ROOT, Config, Course, load_config
from ..registry import ToolResult, tool

LOG = ROOT / "data" / "moves.jsonl"


def _norm(s: str) -> str:
    return re.sub(r"[\s_\-]+", "", s).lower()


def resolve_course(cfg: Config, text: str) -> Course | None:
    """text 안에 과목명/별칭이 있으면 그 과목. 여러 개면 가장 긴 별칭이 이긴다."""
    t = _norm(text)
    best: tuple[int, Course] | None = None
    for c in cfg.courses:
        for a in (c.name, *c.aliases):
            na = _norm(a)
            if na and na in t and (best is None or len(na) > best[0]):
                best = (len(na), c)
    return best[1] if best else None


def resolve_course_fuzzy(cfg: Config, text: str) -> Course | None:
    """소리가 비슷하게 잘못 적힌 과목명: '컴꾸'→컴구, '블채프'→블체프, '알고리즌'→알고리즘. 두 과목이 똑같이 비슷하면 None."""
    from ..phonetic import sound_gap

    t = _norm(text)
    gaps: list[tuple[int, Course]] = []
    for c in cfg.courses:
        g = [d for a in (c.name, *c.aliases) if re.search(r"[가-힣]", a) and (d := sound_gap(t, _norm(a))) is not None]
        if g:
            gaps.append((min(g), c))
    gaps.sort(key=lambda x: x[0])
    if not gaps or (len(gaps) > 1 and gaps[0][0] == gaps[1][0]):
        return None
    return gaps[0][1]


_llm_cache: dict[str, str | None] = {}


def resolve_course_smart(cfg: Config, text: str) -> Course | None:
    """사용자가 말한 과목: 등록된 이름·별칭이 들어 있으면 바로(규칙), 소리가 비슷하면 그것, 아니면 LLM이 어느 과목인지 해석.
    ('객체 지향', '알고', '컴퓨터 구조론' 처럼 별칭 목록에 없는 말도 알아듣게.) 파일명 분류에는 쓰지 않는다."""
    c = resolve_course(cfg, text or "") or resolve_course_fuzzy(cfg, text or "")
    if c is not None or not (text or "").strip():
        return c
    key = _norm(text)
    if key not in _llm_cache:
        from ..llm import ask

        names = "\n".join(f"- {x.name} (별칭: {', '.join(x.aliases)})" for x in cfg.courses)
        ans = ask(
            "다음은 대학생이 수강 중인 과목 목록이에요.\n" + names +
            f"\n\n학생이 '{text.strip()}'라고 했어요. 줄임말·띄어쓰기·오타를 감안해서 어느 과목을 말한 건지 "
            "목록의 과목명 그대로 하나만 답하세요. 어느 것도 아니면 '없음'이라고만 답하세요.",
            cfg, max_tokens=30, timeout=30)
        _llm_cache[key] = next((x.name for x in cfg.courses if _norm(x.name) in _norm(ans)), None)
    name = _llm_cache[key]
    return next((x for x in cfg.courses if x.name == name), None)


def _subdir(cfg: Config, course: Course, filename: str, hint: str = "", default: str | None = None) -> str:
    """과목 폴더 아래 첫 단계 하위폴더(Theory/Practice/Homework/"" 등).
    1) 과목별 정규식 규칙(파일명) 2) 전역 키워드(파일명, 그다음 hint=사캠 항목 제목) 3) default 4) 과목 기본값."""
    stem = Path(filename).stem  # 확장자 제외 (hw가 .hwp에 걸리는 것 방지)
    for sub, pats in course.subdir_rules:
        if any(re.search(p, stem, re.I) for p in pats):
            return sub
    for text in (stem, hint):
        low = text.lower()
        for sub, kws in cfg.subdir_keywords.items():
            if low and any(k.lower() in low for k in kws):
                return sub
    if default is not None:
        return default
    return cfg.default_subdir if course.default_subdir is None else course.default_subdir


_SKIP_DIRS = {"claude outputs", "백업", "제출", "backup"}


def _week_of(text: str) -> int | None:
    m = re.search(r"(\d{1,2})\s*주차", text) or re.search(r"(\d{1,2})\s*week", text, re.I)
    return int(m.group(1)) if m else None


def dest_dir(cfg: Config, course: Course, filename: str, hint: str = "", week: int | None = None,
             default: str | None = None) -> Path:
    """파일을 넣을 폴더. _subdir로 고른 폴더 안에 이름이 파일명/항목 제목에 들어 있는 하위폴더(예: Practice/ShellLab)가
    있으면 그 안으로, 거기에 다시 'N주차' 폴더가 있으면 그 안으로 들어간다. 없는 폴더는 새로 만들지 않는다."""
    d = cfg.semester_dir / course.folder
    sub = _subdir(cfg, course, filename, hint, default)
    if sub:
        d = d / sub
    key = _norm(f"{Path(filename).stem} {hint}").lower()
    if d.is_dir():
        kids = [k for k in d.iterdir() if k.is_dir() and k.name.lower() not in _SKIP_DIRS
                and len(_norm(k.name)) >= 3 and not re.fullmatch(r"\d+주차", k.name)]
        hit = max((k for k in kids if _norm(k.name).lower() in key), key=lambda k: len(k.name), default=None)
        if hit is not None:
            d = hit
        w = week if week is not None else _week_of(f"{Path(filename).stem} {hint}")
        if w is not None and (d / f"{w}주차").is_dir():
            d = d / f"{w}주차"
    return d


def _unique(dst: Path) -> Path:
    if not dst.exists():
        return dst
    i = 1
    while True:
        cand = dst.with_name(f"{dst.stem} ({i}){dst.suffix}")
        if not cand.exists():
            return cand
        i += 1


def _plan(cfg: Config, target: Course | None) -> tuple[list[tuple[Path, Path]], list[Path]]:
    moves: list[tuple[Path, Path]] = []
    left: list[Path] = []
    now = time.time()
    if not cfg.downloads.is_dir():
        return moves, left
    for f in sorted(cfg.downloads.iterdir()):
        if not f.is_file() or f.name.startswith("."):
            continue
        if f.suffix.lower() in cfg.skip_suffixes or now - f.stat().st_mtime < cfg.min_age_seconds:
            continue
        course = resolve_course(cfg, f.stem)
        if course is None and target is not None and f.suffix.lower() in cfg.lecture_suffixes:
            course = target
        if course is None:
            left.append(f)
            continue
        if target is not None and course is not target:
            left.append(f)  # 다른 과목 파일은 건드리지 않음
            continue
        moves.append((f, _unique(dest_dir(cfg, course, f.name) / f.name)))
    return moves, left


@tool(
    name="organize_files",
    description=(
        "다운로드 폴더에 있는 강의자료 파일(pdf, ppt, zip 등)을 과목별 강의자료 폴더로 옮겨 정리한다. "
        "'다운로드 정리해줘', '다운로드 폴더 치워줘', '받은 파일 강의 폴더로 옮겨줘' 같은 요청. "
        "course를 말하면 그 과목 자료만, 안 말하면 파일명에 과목명이 들어간 파일만 옮긴다."
    ),
    parameters={
        "course": {
            "type": "string",
            "description": "정리할 과목명(줄임말 가능, 예: 컴구, 알고리즘). 특정 과목을 말하지 않았으면 생략.",
        }
    },
    confirm=True,
)
def organize_files(course: str | None = None, dry_run: bool = False) -> ToolResult:
    cfg = load_config()
    target = None
    if course:
        target = resolve_course_smart(cfg, course)
        if target is None:
            names = ", ".join(c.name for c in cfg.courses)
            return ToolResult(f"'{course}'는 내가 모르는 과목인데? 등록된 과목은 {names}야.", ok=False)

    moves, left = _plan(cfg, target)
    if not moves:
        msg = "정리할 강의자료가 없네. 웬일로 다운로드 폴더가 깔끔하다?"
        if left:
            msg += f" (어느 과목인지 모르는 파일 {len(left)}개는 그대로 뒀어)"
        return ToolResult(msg)

    lines = [f"파일 {len(moves)}개 이렇게 옮길게:" if dry_run else f"파일 {len(moves)}개 강의 폴더에 정리해 놨어:"]
    for src, dst in moves:
        lines.append(f"  {src.name}  ->  {dst.parent.relative_to(cfg.lectures_root)}")
    if left:
        lines.append(f"(어느 과목인지 모르는 파일 {len(left)}개는 그대로 뒀어)")
    if dry_run:
        return ToolResult("\n".join(lines), changed=True)

    batch = int(time.time())
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as log:
        for src, dst in moves:
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dst))
            log.write(json.dumps({"batch": batch, "src": str(src), "dst": str(dst)}, ensure_ascii=False) + "\n")
    return ToolResult("\n".join(lines), changed=True)


@tool(
    name="undo_organize",
    description="방금 한 파일 정리를 취소하고 파일들을 다운로드 폴더로 되돌린다.",
)
def undo_organize() -> ToolResult:
    if not LOG.exists():
        return ToolResult("되돌릴 정리 기록이 없어.")
    rows = [json.loads(l) for l in LOG.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        return ToolResult("되돌릴 정리 기록이 없어.")
    last = rows[-1]["batch"]
    batch = [r for r in rows if r["batch"] == last]
    restored = skipped = 0
    for r in batch:
        src, dst = Path(r["src"]), Path(r["dst"])
        if dst.exists() and not src.exists():
            shutil.move(str(dst), str(src))
            restored += 1
        else:
            skipped += 1
    rest = [r for r in rows if r["batch"] != last]
    LOG.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rest), encoding="utf-8")
    msg = f"파일 {restored}개 다운로드 폴더로 되돌려 놨어."
    if skipped:
        msg += f" ({skipped}개는 이미 옮겨졌거나 원래 자리에 파일이 있어서 건너뛰었어)"
    return ToolResult(msg, changed=restored > 0)
