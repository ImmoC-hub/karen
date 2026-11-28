"""현황보고: 캐런이 지금 뒤에서 하고 있는 일(사캠 확인·강의 시청·영상 캡처·화면 캡처)을 알려준다."""
from __future__ import annotations

from ..registry import ToolResult, tool


def lines() -> list[str]:
    from . import lecture_capture, lms_check
    from .lecture_watch import commands as watch
    from .lecture_watch import week_capture

    out: list[str] = []
    c = lms_check.active()
    if c:
        out.append(c.status())
    w = watch._active
    if w is not None and w.running:
        out.append("강의 시청 중: " + w.status().splitlines()[0])
    k = week_capture.active()
    if k:
        out.append(k.status())
    if lecture_capture._active is not None:
        cap = lecture_capture._active
        out.append(f"화면 캡처 중: 장면 {len(cap.frames)}장 모음 ('캡처 끝'이라고 하면 PDF로 만들어요)")
    return out


def _last_done() -> str | None:
    """가장 최근에 끝난 작업 (작업 이력에서)."""
    import json

    from .. import history

    try:
        tail = history.LOG.read_text(encoding="utf-8").splitlines()[-30:]
    except OSError:
        return None
    for ln in reversed(tail):
        try:
            r = json.loads(ln)
        except ValueError:
            continue
        if r.get("tool") == "karen_status":
            continue
        first = ((r.get("text") or "").splitlines() or [""])[0][:80]
        return f"마지막으로 끝낸 일 ({(r.get('time') or '')[5:16]}): {first}"
    return None


@tool(
    name="karen_status",
    description="현황보고: 캐런이 지금 무슨 작업을 하고 있는지(사캠 확인, 강의 시청, 영상 캡처 등) 설명한다. '지금 뭐 해?', '현황보고', '진행 상황'.",
)
def karen_status() -> ToolResult:
    now = lines()
    if not now:
        last = _last_done()
        return ToolResult("지금은 뒤에서 하고 있는 일이 없어요." + (f"\n{last}" if last else ""))
    head = f"지금 {len(now)}가지 하고 있어요." if len(now) > 1 else "지금 하고 있는 일이에요."
    return ToolResult("\n".join([head, *now]))
