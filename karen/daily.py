"""매일 한 번 사캠 확인을 알아서 한다.

- 그날 캐런을 처음 켜면 바로
- 켜진 채로 날짜가 넘어갔으면 아침 09시에 (그때 컴퓨터가 자고 있었으면 깨어난 뒤에)
새 소식은 말하지 않고 창에 글자로 띄워 두고(닫거나 새 명령을 할 때까지), 없으면 잠깐만 보인다.
끝까지 돌았을 때만 data/daily.json 에 날짜를 적는다 (도중에 캐런이 꺼지면 다음에 켤 때 다시).
"""
from __future__ import annotations

import datetime as dt
import json
import socket
import threading
import time
import traceback
from urllib.parse import urlsplit

from .config import ROOT

STATE = ROOT / "data" / "daily.json"
EVERY = 30  # 초


def _last() -> str:
    try:
        return str(json.loads(STATE.read_text(encoding="utf-8")).get("lms_check") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def _mark(day: dt.date) -> None:
    try:
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps({"lms_check": day.isoformat()}), encoding="utf-8")
    except OSError:
        traceback.print_exc()


def due(now: dt.datetime, started: dt.date, last: str, hour: int = 9) -> bool:
    """지금 확인할 때인지. started: 캐런을 켠 날, last: 마지막으로 확인한 날(ISO)."""
    if last == now.date().isoformat():
        return False
    return now.date() == started or now.hour >= hour


def online() -> bool:
    """사캠에 닿는지. 켜자마자는 와이파이가 아직 안 붙어 있을 수 있음."""
    from .lms.browser import BASE

    try:
        socket.create_connection((urlsplit(BASE).hostname, 443), timeout=5).close()
        return True
    except OSError:
        return False


def run_once(show, idle, stop: threading.Event) -> bool:
    """사캠 확인을 한 번 하고 결과를 show(확인기)로 보여 줌. 끝까지 돌았으면 True."""
    from .tools import lms_check

    c = lms_check.active()
    if c is not None:  # 이미 (사용자가 시켜서) 하는 중 → 결과는 그쪽에서 보여 줌
        while c.running and not stop.wait(1):
            pass
        return not c.stopped and not c.running
    c = lms_check.begin(auto=True)
    while c.running:
        if stop.wait(1):
            return False
    if c.stopped:
        return False
    while not idle():  # 말하는 중이면 끝난 뒤에
        if stop.wait(1):
            return True
    show(c)
    return True


def start(cfg, show, idle, wait: float = 20) -> threading.Event | None:
    """뒤에서 때를 기다림. 돌려준 Event를 켜면 멈춤."""
    r = cfg.daily
    if not r.get("lms_check", True):
        return None
    hour, started, stop = int(r.get("hour", 9)), dt.date.today(), threading.Event()

    def run() -> None:
        done: dt.date | None = None  # 기록 파일을 못 써도 그날 되풀이하지 않게
        if stop.wait(wait):
            return
        while True:
            now = dt.datetime.now()
            try:
                if done != now.date() and due(now, started, _last(), hour) and online():
                    if run_once(show, idle, stop):
                        done = now.date()
                        _mark(now.date())
            except Exception:
                done = now.date()
                traceback.print_exc()
            if stop.wait(EVERY):
                return

    threading.Thread(target=run, daemon=True).start()
    return stop
