"""마감 알림: 노션 할 일 중 마감이 내일까지인 것과 내일까지 있을 일정을 (전날 아침부터) 캐런 창에 글자로 알린다 (말하지 않음).

사용자가 닫거나 새 명령을 할 때까지 떠 있고, 그때 비로소 '알림'으로 기록한다 (못 보고 꺼졌으면 다음에 다시 뜸).
볼 영상·시험/퀴즈 마감은 마지막 사캠 확인 때 본 것(data/lms_due.json, lms_quiz.json)을 쓴다.
"""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback

from .config import ROOT

VIDEOS = ROOT / "data" / "lms_due.json"  # {과목: [{id, title, due}]} 사캠 확인이 적어 둔 볼 영상
QUIZZES = ROOT / "data" / "lms_quiz.json"  # {과목: [{id, title, due}]} 사캠 확인이 적어 둔 시험·퀴즈
_lock = threading.Lock()
_shown: dict[str, str] = {}  # 지금 창에 떠 있고 아직 확인 안 한 것
STATE = ROOT / "data" / "reminded.json"  # 이미 알린 것 {할 일 id: 마감}. 마감이 바뀌면 다시 알림


def deadline(due: str | None) -> dt.datetime | None:
    """마감 시각. 날짜만 있으면 그날 23:59."""
    from .tools.todo import _due_dt

    d = _due_dt(due)
    if d is not None and "T" not in (due or ""):
        d = d.replace(hour=23, minute=59)
    return d


def opens(d: dt.datetime, hours: float = 24) -> dt.datetime:
    """언제부터 알릴지: 마감 24시간 전과 전날 아침 9시 중 이른 쪽 (23:59 마감을 전날 자정 직전에 알리지 않게)."""
    morning = (d - dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    return min(d - dt.timedelta(hours=hours), morning)


def due_soon(tasks: list[dict], seen: dict[str, str], now: dt.datetime, hours: float = 24) -> list[dict]:
    """알릴 때가 됐고 마감이 지나지 않은 것 중 아직 안 알린 것."""
    out = []
    for t in tasks:
        d = deadline(t.get("due"))
        if (d is not None and t.get("status") != "완료" and opens(d, hours) <= now <= d
                and seen.get(t["id"]) != t["due"]):
            out.append(t)
    return sorted(out, key=lambda t: deadline(t["due"]))


def message(tasks: list[dict], now: dt.datetime) -> str:
    from .tools.todo import _line, is_event

    todos, events = [t for t in tasks if not is_event(t)], [t for t in tasks if is_event(t)]
    out = []
    if todos:
        out += ["⏰ 마감이 코앞이야." if len(todos) == 1 else f"⏰ 마감이 코앞인 게 {len(todos)}개야.", *(f"- {_line(t, now)}" for t in todos)]
    if events:
        out += ["📅 곧 있을 일정이야." if len(events) == 1 else f"📅 곧 있을 일정이 {len(events)}개야.", *(f"- {_line(t, now)}" for t in events)]
    return "\n".join(out)


def _load() -> dict[str, str]:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _videos(path=None) -> dict[str, list[dict]]:
    try:
        d = json.loads((path or VIDEOS).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write(path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def save_videos(course: str, videos) -> None:
    """사캠 확인에서 본 '볼 영상'(출석 반영·기간 안·미완료)을 적어 둠."""
    with _lock:
        d = _videos()
        d[course] = [{"id": v.row_id, "title": f"{course} {v.week}주차 영상 · {v.title}", "due": v.end.isoformat()}
                     for v in videos]
        _write(VIDEOS, d)


def video_done(course: str, row_id: str) -> None:
    """캐런이 다 본 영상은 알릴 것에서 뺌."""
    with _lock:
        d = _videos()
        if course in d:
            d[course] = [v for v in d[course] if v["id"] != row_id]
            _write(VIDEOS, d)


def video_tasks() -> list[dict]:
    with _lock:
        return [{**v, "id": f"video|{c}|{v['id']}", "status": "할 일"} for c, vs in _videos().items() for v in vs]


def save_quizzes(course: str, rows: list[dict]) -> None:
    """사캠 확인에서 본 시험·퀴즈 (아직 완료가 아닌 것). rows: [{id, title, due}]"""
    with _lock:
        d = _videos(QUIZZES)
        d[course] = [{**r, "title": f"{course} {r['title']}"} for r in rows]
        _write(QUIZZES, d)


def quiz_tasks() -> list[dict]:
    with _lock:
        return [{**q, "id": f"quiz|{c}|{q['id']}", "status": "할 일"} for c, qs in _videos(QUIZZES).items() for q in qs]


def acknowledge() -> None:
    """떠 있던 알림을 사용자가 확인함 → 다시 안 알림."""
    with _lock:
        if _shown:
            _write(STATE, _load() | _shown)
            _shown.clear()


def check(show, now: dt.datetime | None = None, hours: float = 24) -> list[dict]:
    """한 번 확인. 알릴 게 새로 있으면 show(글)을 부름. 기록은 acknowledge()에서."""
    from . import notion

    now = now or dt.datetime.now()
    tasks = notion.query_tasks({"property": "상태", "status": {"does_not_equal": "완료"}}) + video_tasks() + quiz_tasks()
    with _lock:
        soon = due_soon(tasks, _load(), now, hours)
        new = [t for t in soon if _shown.get(t["id"]) != t["due"]]
        if new:
            _shown.clear()
            _shown.update({t["id"]: t["due"] for t in soon})
    if new:  # 떠 있던 것까지 합쳐 다시 보여 줌
        show(message(soon, now))
    return new


def start(cfg, show, idle) -> None:
    """뒤에서 주기적으로 확인. idle(): 지금 알려도 되는지 (듣거나 생각하는 중이면 미룸)."""
    r = cfg.remind
    if not r.get("enabled", True):
        return

    def run() -> None:
        time.sleep(20)
        while True:
            try:
                while not idle():
                    time.sleep(5)
                check(show, hours=float(r.get("hours", 24)))
            except Exception:  # 인터넷이 끊겼거나 노션 토큰이 없음 → 조용히 다음에 다시
                traceback.print_exc()
            time.sleep(60 * float(r.get("every_min", 10)))

    threading.Thread(target=run, daemon=True).start()
