"""공지 본문(HTML)을 짧게 요약한다 (llm.ask: 게이트웨이 → 로컬 Ollama, 둘 다 안 되면 앞부분 자르기)."""
from __future__ import annotations

import html
import re

PROMPT = (
    "다음은 대학 강의 공지사항이에요. 학생이 알아야 할 핵심(날짜·시간·장소·마감·해야 할 일)만 "
    "한국어 한두 문장, 100자 이내로 요약하세요. 인사말·서명은 빼고 요약문만 쓰세요.\n\n제목: {title}\n\n{body}"
)


def html_to_text(s: str) -> str:
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</tr>", "\n", s or "")
    s = re.sub(r"<[^>]+>", "", s)
    s = html.unescape(s).replace("\xa0", " ")
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in s.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _fallback(body: str) -> str:
    one = " ".join(body.split())
    return one[:110] + ("…" if len(one) > 110 else "")


def summarize(title: str, body_html: str, cfg) -> str:
    body = html_to_text(body_html)[:3000]
    if not body:
        return "(본문 없음)"
    from ..llm import ask

    return ask(PROMPT.format(title=title, body=body), cfg, max_tokens=200) or _fallback(body)
