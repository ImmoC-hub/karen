"""대화 기억: 최근 몇 턴만 기억하고, 한동안 말이 없으면 잊는다.

- 대화 모드(chat)는 이걸 그대로 앞 대화로 넣는다 → "아까 그거" 같은 말을 알아들음
- 라우터는 참고용 요약(context_text)만 받는다 → "그거 다시 해줘"를 이해하되, 예전 명령을 다시 부르진 않게
"""
from __future__ import annotations

import threading
import time

MAX_TURNS = 6  # 사용자 말 + 캐런 대답 한 쌍 = 1턴
IDLE_RESET = 10 * 60  # 이만큼(초) 말이 없으면 새 대화

_lock = threading.Lock()
_msgs: list[dict[str, str]] = []  # {"role": "user"|"assistant", "content": ...}
_last = 0.0


def _expire() -> None:
    global _msgs
    if _msgs and time.time() - _last > IDLE_RESET:
        _msgs = []


def add(role: str, content: str) -> None:
    global _last, _msgs
    content = (content or "").strip()
    if not content:
        return
    with _lock:
        _expire()
        if _msgs and _msgs[-1]["role"] == role:  # 같은 쪽이 연달아 말하면 (도구 여러 개 결과) 한 칸에 합침
            _msgs[-1]["content"] += "\n" + content
        else:
            _msgs.append({"role": role, "content": content})
        _msgs = _msgs[-MAX_TURNS * 2:]
        _last = time.time()


def messages() -> list[dict[str, str]]:
    with _lock:
        _expire()
        out = [dict(m) for m in _msgs]
    while out and out[0]["role"] != "user":  # 대화는 사용자 말로 시작해야 함 (API 규칙)
        out.pop(0)
    return out


def context_text(limit: int = 4) -> str:
    """라우터용 짧은 요약 (최근 limit개 발화, 각 120자)."""
    rows = messages()[-limit:]
    who = {"user": "사용자", "assistant": "캐런"}
    return "\n".join(f"{who[m['role']]}: {m['content'][:120]}" for m in rows)


def clear() -> None:
    global _msgs
    with _lock:
        _msgs = []
