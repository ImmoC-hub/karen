"""마감 알림: 노션 할 일 중 마감이 내일까지인 것을 (전날 아침부터) 캐런 창에 글자로 한 번씩 알린다 (말하지 않음)."""
from __future__ import annotations

import datetime as dt
import json
import threading
import time
import traceback

from .config import ROOT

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
    from .tools.todo import _line

    head = "마감이 코앞이야." if len(tasks) == 1 else f"마감이 코앞인 게 {len(tasks)}개야."
    return "\n".join([f"⏰ {head}", *(f"- {_line(t, now)}" for t in tasks)])


def _load() -> dict[str, str]:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def check(show, now: dt.datetime | None = None, hours: float = 24) -> list[dict]:
    """한 번 확인. 알릴 게 있으면 show(글)을 부르고 기록."""
    from . import notion

    now = now or dt.datetime.now()
    tasks = notion.query_tasks({"property": "상태", "status": {"does_not_equal": "완료"}})
    seen = _load()
    soon = due_soon(tasks, seen, now, hours)
    if soon:
        show(message(soon, now))
        alive = {t["id"] for t in tasks}  # 끝났거나 지운 것의 기록은 버림
        seen = {k: v for k, v in seen.items() if k in alive} | {t["id"]: t["due"] for t in soon}
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(seen, ensure_ascii=False), encoding="utf-8")
    return soon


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
