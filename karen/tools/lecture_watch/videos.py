"""사캠 '강의수강' 화면에서 볼 동영상 목록을 읽는다 (학습 기간 안의 미완료 [동영상], 출석 미반영 제외)."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

_PERIOD = re.compile(r"(\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2}) ~ (\d{2})-(\d{2})-(\d{2}) (\d{2}):(\d{2})")
_MINUTES = re.compile(r"(\d+)분(?:\s*(\d+)초)?\s*/\s*(\d+)분")  # '3분/23분', '6분 12초 / 23분'

_ROWS_JS = r"""() => [...document.querySelectorAll('li.learningRow')].map(r => ({
    id: r.id, week: r.dataset.weekno, state: r.dataset.state,
    badge: ((r.querySelector('.badge')||{}).innerText||'').trim(),
    title: ((r.querySelector('[data-act=titleDetailContents]')||{}).innerText||'').trim(),
    text: r.innerText.replace(/\s+/g, ' ')}))"""


@dataclass
class Video:
    row_id: str
    week: int
    title: str
    total_min: int
    start: datetime
    end: datetime
    no_attend: bool = False
    watched_sec: int = 0  # 사캠에 기록된 본 시간 ('50분 / 90분'의 50분). 이어 보기에 씀  # '출석 미반영' (교수님이 참고용으로 올렸을 수도, 보라고 올렸을 수도 있음)


def _dt(y: str, mo: str, d: str, h: str, mi: str) -> datetime:
    return datetime(2000 + int(y), int(mo), int(d), int(h), int(mi))


def list_videos(page, week: int | None = None, now: datetime | None = None,
                skip_no_attend: bool = True) -> tuple[list[Video], list[str]]:
    """(볼 영상, 기간 밖이라 건너뛴 영상 설명) 반환. '출석 미반영' 영상은 기본으로 뺀다."""
    now = now or datetime.now()
    todo: list[Video] = []
    skipped: list[str] = []
    for r in page.evaluate(_ROWS_JS):
        if r["badge"] != "동영상" or not r["id"] or not r["week"] or r["state"] == "F":
            continue
        if week is not None and int(r["week"]) != week:
            continue
        no_attend = "출석 미반영" in r["text"]
        if skip_no_attend and no_attend:  # 출석에 안 들어가는 영상은 안 봐도 됨
            continue
        m = _PERIOD.search(r["text"])
        if not m:
            continue
        start, end = _dt(*m.groups()[:5]), _dt(*m.groups()[5:])
        mins = _MINUTES.search(r["text"])
        seen = int(mins.group(1)) * 60 + int(mins.group(2) or 0) if mins else 0
        v = Video(r["id"], int(r["week"]), r["title"], int(mins.group(3)) if mins else 0, start, end, no_attend, seen)
        if now < start:
            skipped.append(f"{v.week}주차 {v.title} (기간 {start:%m/%d}부터)")
        elif now > end:
            skipped.append(f"{v.week}주차 {v.title} (기간 {end:%m/%d}에 끝남)")
        else:
            todo.append(v)
    return todo, skipped
