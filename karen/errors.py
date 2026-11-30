"""오류를 사람이 알아들을 한두 문장으로 요약하고, 자세히 보기에 넣을 글을 만든다.

LLM을 쓰지 않는다 (Ollama가 꺼져서 난 오류도 설명해야 하므로). 비밀번호·토큰은 가린다.
자세히 보기 문서(doc) = {"title": 제목, "rows": [(모양, 글, 링크 또는 None), ...]}  모양: h / p / dim / err
"""
from __future__ import annotations

import re
import time
import traceback

# (찾을 말, 무슨 일인지 + 어떻게 하면 되는지). 위에서부터 먼저 맞는 것
_RULES: list[tuple[str, str]] = [
    (r"Ollama에 연결할 수 없|Ollama.*(?:10061|refused)", "Ollama가 꺼져 있는 것 같아. Ollama를 켜고 다시 시켜 줘."),
    (r"Ollama \d{3}", "AI 모델이 대답을 제대로 못 만들었어. 한 번만 다시 말해 줘."),
    (r"로그인이 풀", "사캠 로그인이 풀렸어. 다른 데서 로그인했다면 그것 때문일 수 있어."),
    (r"net::|ERR_INTERNET|ERR_NAME|ERR_CONNECTION|getaddrinfo|ECONN|URLError|ConnectionError|네트워크 문제|WinError 100[56]\d",
     "인터넷 연결에 문제가 있는 것 같아. 인터넷 확인해 봐."),
    (r"로그인에? ?실패|로그인 실패", "사캠 로그인이 안 됐어. 비밀번호를 바꿨으면 다시 등록해 줘."),
    (r"TimeoutError|Timeout \d+ms|시간 초과|timed out", "응답이 너무 늦어서 그만뒀어. 잠시 뒤에 다시 시켜 줘."),
    (r"PermissionError|WinError (?:5|32)\b", "파일이 열려 있거나 권한이 없어. 열어 둔 파일을 닫고 다시 시켜 줘."),
    (r"노션 등록 실패", "노션에 올리지 못한 게 있어. 자세히 보기로 확인해 봐."),
]


def redact(text: str) -> str:
    """비밀번호·토큰·쿠키 값을 가린다."""
    try:
        from .lms.auth import get_credentials

        creds = get_credentials()
        if creds and len(creds[1]) >= 4:
            text = text.replace(creds[1], "●●●●")
    except Exception:
        pass
    text = re.sub(r"(?i)\b(bearer)\s+[\w.\-~+/]+=*", r"\1 ●●●●", text)
    text = re.sub(r"\b(?:ntn_|secret_|sk-)[\w-]{8,}", "●●●●", text)
    return re.sub(r"""(?i)((?:password|passwd|token|api_?key|secret|cookie|jsessionid|user_password)["']?\s*[=:]\s*["']?)[^\s"'&,;)]+""",
                  r"\1●●●●", text)


def _reason(text: str) -> str:
    for pat, say in _RULES:
        if re.search(pat, text):
            return say
    return ""


def summarize(text: str, exc: BaseException | None = None) -> str:
    """캐런이 말할 한두 문장. text: 지금까지 하던 말(첫 줄이 '무슨 일을 하다가'), exc: 예외가 있으면 그것."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    head = lines[0] if lines else "문제가 생겼어."
    if exc is not None:
        why = _reason(f"{type(exc).__name__}: {exc}")
        head = re.sub(r"\s*\((?:\w+:|[^)]*\)\s*$).*$", "", head)
        return redact(f"{head} {why}".strip() if why else head)
    raw = re.compile(r"\w*(?:Error|Exception)\b")
    if len(lines) <= 5 and not any(raw.search(ln) or ln.startswith(("실패:", "오류:", "• [실패]")) for ln in lines):
        return redact("\n".join(lines))  # 이미 사람 말로 된 짧은 안내 ('어느 거?' 목록 등)
    why = _reason(text)
    m = raw.search(head)
    if m:  # 첫 줄에 예외 원문이 섞여 있으면 그 앞까지만
        head = head[: m.start()].rstrip(" (:,·") or "하다가 문제가 생겼어"
        head = re.sub(r"\s*오류$", "하다가 오류가 났어", head)
        head += "" if head.endswith((".", "!", "?")) else "."
    return redact(f"{head} {why}" if why and why not in head else head)


OOPS = ["웁스…", "어라…", "아이고, 이런.", "음… 꼬였어.", "이런."]


def oops(summary: str) -> str:
    """진짜 실패(예외·작업 실패)를 말할 때 앞에 붙이는 한마디. '어느 과목?' 같은 되묻기에는 안 씀."""
    import random

    body = re.sub(r"^앗,?\s*", "", summary)
    body = re.sub(r"^하다가 ", "시킨 거 하다가 ", body)
    return f"{random.choice(OOPS)} {body}"


def make_doc(text: str, exc: BaseException | None = None) -> dict:
    """오류 하나의 자세히 보기 문서."""
    rows: list[tuple[str, str, str | None]] = [("dim", time.strftime("%Y-%m-%d %H:%M:%S"), None)]
    for ln in redact(text).splitlines():
        if ln.strip():
            rows.append(("err" if "실패" in ln or "오류" in ln else "p", ln.strip(), None))
    if exc is not None:
        rows.append(("h", "오류 원문", None))
        rows.append(("err", redact(f"{type(exc).__name__}: {exc}"), None))
        rows.append(("h", "발생한 위치", None))
        rows.append(("dim", redact("".join(traceback.format_exception(exc)).rstrip()), None))
    return {"title": "오류 자세히 보기", "rows": rows}


_OPEN = re.compile(r"^(?:(?:오류|에러|좀|그거|그럼|야|캐런아?)\s*)*(?:좀\s*)?(?:더\s*)?자세(?:히|하게|한\s*(?:내용|거|것|걸))\s*(?:좀\s*)?"
                   r"(?:보기|봐|볼래|볼게|보자|보여\s*(?:줘|줄래|달라고)?|보여|열어\s*(?:줘)?|알려\s*(?:줘)?|말해\s*(?:줘)?)?(?:\s*(?:열어|보여)\s*줘)?$")


def wants_detail(text: str) -> bool:
    """'자세히 보여줘' 같은 말인지 (오류가 떠 있을 때만 씀)."""
    return bool(_OPEN.match(re.sub(r"[.!?~,…]+", " ", text or "").strip()))
