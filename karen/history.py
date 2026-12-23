"""작업 이력: 도구를 실행할 때마다 data/history.log 에 한 줄(JSON)씩 남긴다.

실패(예외 또는 ToolResult.ok=False)도 같이 남아서, 나중에 '언제 뭐가 왜 안 됐는지' 볼 수 있다.
파일이 너무 커지면 최근 기록만 남기고 줄인다.
"""
from __future__ import annotations

import json
import time

from .config import ROOT

LOG = ROOT / "data" / "history.log"
MAX_BYTES = 1_000_000
KEEP_LINES = 1000


def record(tool: str, args: dict, ok: bool, text: str, secs: float, by: str | None = None) -> None:
    row = {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tool": tool,
        "args": args,
        "ok": ok,
        "secs": round(secs, 1),
        "text": (text or "")[:500],
    }
    if by:
        row["by"] = by  # claude: 클로드가 시킨 일, auto: 매일 하는 자동 확인
    try:
        LOG.parent.mkdir(parents=True, exist_ok=True)
        if LOG.exists() and LOG.stat().st_size > MAX_BYTES:
            lines = LOG.read_text(encoding="utf-8").splitlines()[-KEEP_LINES:]
            LOG.write_text("\n".join(lines) + "\n", encoding="utf-8")
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    except OSError:
        pass  # 기록이 안 돼도 작업은 계속
