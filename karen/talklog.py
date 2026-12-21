"""대화 기록: 사용자가 한 말 한 번마다 data/talk.jsonl 에 한 줄 (클로드가 정기 점검할 때 읽음. 내 컴퓨터에만 남음).

들은 말 → 고친 말 → 라우터가 고른 도구 → guard가 거른 뒤 실제로 실행한 도구 / 대화 대답. 실행 결과는 history.log 에.
python -m karen.talklog          점검할 때가 됐으면 새 기록을 보여 줌 (새 말 10번 이상, 또는 지난 점검에서 7일)
python -m karen.talklog done     여기까지 점검했다고 표시
"""
from __future__ import annotations

import json
import sys
import threading
import time

from .config import ROOT

LOG = ROOT / "data" / "talk.jsonl"
STATE = ROOT / "data" / "talk_review.json"  # {"last": 마지막으로 점검한 기록의 ts, "at": 점검한 시각, "shown": 보여 준 마지막 ts}
MAX_BYTES = 2_000_000
KEEP_LINES = 3000
EVERY = 10
DAYS = 7
_last_ts = 0.0
_lock = threading.Lock()  # 본체와 클로드 답 스레드가 동시에 쓰면 Windows에서 줄이 서로 덮여 깨짐


def record(**row) -> None:
    from .errors import redact

    row = {k: v for k, v in row.items() if v not in (None, "", [])}
    for k in ("heard", "text", "reply", "claude_q"):
        if k in row:
            row[k] = redact(str(row[k]))[:500]
    global _last_ts
    with _lock:
        now = _last_ts = max(time.time(), _last_ts + 0.001)  # 시계가 15ms 단위라 같은 시각이 나오면 점검에서 빠짐
        _write({"ts": now, "time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)), **row})


def _write(row: dict) -> None:
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
            lines = LOG.read_text(encoding="utf-8", errors="replace").splitlines()[-KEEP_LINES:]
            LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # 기록이 안 돼도 작업은 계속


def rows() -> list[dict]:
    out = []
    try:
        for ln in LOG.read_text(encoding="utf-8", errors="replace").splitlines():  # 깨진 줄은 json에서 걸러짐
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
    except OSError:
        pass
    return out


def _state() -> dict:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def due(now: float | None = None) -> list[dict]:
    """점검할 때가 됐으면 아직 점검 안 한 기록, 아니면 []."""
    now = now or time.time()
    st = _state()
    new = [r for r in rows() if r.get("ts", 0) > st.get("last", 0)]
    if not new:
        return []
    since = st.get("at") or new[0]["ts"]  # 처음이면 첫 기록부터 7일
    return new if sum("heard" in r for r in new) >= EVERY or now - since >= DAYS * 86400 else []


def show() -> list[dict]:
    new = due()
    if new:
        STATE.write_text(json.dumps(_state() | {"shown": new[-1]["ts"]}), encoding="utf-8")
    return new


def done() -> None:
    """show()로 보여 준 데까지 점검한 것으로 (점검하는 사이에 생긴 말은 다음에)."""
    st = _state()
    STATE.write_text(json.dumps(st | {"last": st.get("shown", st.get("last", 0)), "at": time.time()}), encoding="utf-8")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    if sys.argv[1:] == ["done"]:
        done()
        print("점검 표시함")
    else:
        new = show()
        print("\n".join(json.dumps(r, ensure_ascii=False) for r in new) if new else "NOT_DUE")
