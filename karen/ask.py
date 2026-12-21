"""되묻기: 도구가 "어느 거?" 하고 물었을 때, 다음 말을 그 후보 안에서 고르는 답으로 받아들인다 (LLM 안 거침).

잘못 고르면 엉뚱한 걸 완료·삭제하게 되므로, 말 전체가 답으로 풀릴 때만 답으로 친다.
("1번 말고", "내일 할 일 뭐 있어?"처럼 남는 말이 있으면 답이 아니라 새 명령으로 넘긴다)
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

EXPIRE = 3 * 60  # 이만큼(초) 지나면 되물은 걸 잊음


@dataclass
class Question:
    text: str
    options: list[dict[str, Any]] = field(default_factory=list)  # 고르면 원래 호출 인자에 덮어쓸 값
    # 말 → 맞는 후보 번호들(0부터). 답으로 볼 수 없는 말이면 None
    match: Callable[[str], list[int] | None] | None = None
    again: Callable[[list[int]], "Question"] | None = None  # 좁혀진 후보로 다시 묻기
    call: Any = None  # 되물은 호출 (main이 채움)
    until: float = 0.0


_queue: list[Question] = []  # 한 말에 되물을 게 여러 개면 하나씩 차례로


def push(q: Question, call: Any) -> bool:
    """되물음을 기억. 지금 바로 물어볼 차례면 True."""
    q.call, q.until = call, time.time() + EXPIRE
    _queue.append(q)
    return len(_queue) == 1


def current() -> Question | None:
    if _queue and time.time() > _queue[0].until:
        _queue.clear()
    return _queue[0] if _queue else None


def clear() -> None:
    _queue.clear()


def done() -> Question | None:
    """맨 앞 되물음을 끝내고, 다음에 물을 것을 돌려줌."""
    _queue.pop(0)
    if _queue:
        _queue[0].until = time.time() + EXPIRE
    return current()


def replace(q: Question) -> None:
    q.call, q.until = _queue[0].call, time.time() + EXPIRE
    _queue[0] = q


_ORD = {"첫": 1, "한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9,
        "일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}
_END = r"\s*(?:거|것|꺼|걸로|껄로|으로|로|이요|요|이야|야)?\s*(?:할게|할래|해\s*줘|해)?"
_NTH = re.compile(rf"(\d{{1,2}}|{'|'.join(sorted(_ORD, key=len, reverse=True))})\s*번(?:\s*째)?{_END}")
_LAST = re.compile(rf"(?:맨\s*)?(?:마지막|끝)(?:\s*번째)?{_END}")
_CANCEL = re.compile(r"취소(?:해|해\s*줘|할게)?|아니(?:야|아)?|아냐|됐어|그만|아무것도(?:\s*아니야|\s*아냐)?|안\s*할래|하지\s*마")
_YES = re.compile(r"응|어|예|네|맞아|그래|그거|그거야|응\s*그거|어\s*그거|응\s*맞아|어\s*맞아|좋아|좋지|응\s*좋아|그래\s*줘")
_BOTH = re.compile(r"(?:둘|셋|넷|두\s*개|세\s*개|전부|모두)\s*다(?:\s*해\s*줘)?|전부|모두|다")


def answer(q: Question, text: str) -> int | list[int] | str | None:
    """번호(고름) / 번호 목록(좁혀졌지만 여러 개) / 'cancel' / 'range' / 'both' / None(답이 아님)."""
    s = re.sub(r"[.!?~,…]+", " ", text or "").strip()
    s = re.sub(r"\s+", " ", s)
    n = len(q.options)
    if not s or not n:
        return None
    if _CANCEL.fullmatch(s):
        return "cancel"
    if n == 1 and _YES.fullmatch(s):
        return 0
    if n > 1 and _BOTH.fullmatch(s):
        return "both"
    if m := _NTH.fullmatch(s):
        k = int(m[1]) if m[1].isdigit() else _ORD[m[1]]
        return k - 1 if 1 <= k <= n else "range"
    if _LAST.fullmatch(s):
        return n - 1
    hits = q.match(s) if q.match else None
    if re.fullmatch(r"\d{1,2}", s):  # 숫자만: 번호일 수도, 이름의 숫자('Malloclab 2')일 수도 → 다르면 다시 물음
        k = int(s) - 1
        both = sorted({*(hits or []), *([k] if 0 <= k < n else [])})
        if not both:
            return "range"
        return both[0] if len(both) == 1 else both
    if not hits:
        return None
    return hits[0] if len(hits) == 1 else hits
