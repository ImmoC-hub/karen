"""'~ 기억해' / '~ 잊어버려' — 사용자 정보를 data/profile.json 에 저장·삭제."""
from __future__ import annotations

from .. import profile
from ..registry import ToolResult, tool


@tool(
    name="remember",
    description=(
        "사용자에 대한 사실을 기억해 둔다. '내 생일은 3월 5일이야 기억해', '나 수요일엔 알바 있어, 기억해 둬' 같은 요청. "
        "사용자가 '기억해/기억해 둬/외워 둬'라고 직접 말했을 때만 호출한다."
    ),
    parameters={"fact": {"type": "string", "description": "기억할 내용을 한 문장으로 (예: '사용자 생일은 3월 5일')"}},
    required=["fact"],
)
def remember(fact: str) -> ToolResult:
    fact = (fact or "").strip()
    if not fact:
        return ToolResult("뭘 기억하라는 건지 모르겠어. 다시 말해 줘.", ask=True)
    if profile.add_fact(fact):
        return ToolResult(f"알았어, 기억해 둘게. ({fact})", changed=True)
    return ToolResult("그거 이미 알고 있거든.")


@tool(
    name="forget",
    description="기억해 둔 사용자 정보를 지운다. '내 생일 기억한 거 지워', '알바 얘기 잊어버려' 같은 요청.",
    parameters={"keyword": {"type": "string", "description": "지울 기억에 들어 있는 핵심 단어 (예: '생일')"}},
    required=["keyword"],
)
def forget(keyword: str) -> ToolResult:
    gone = profile.forget_fact((keyword or "").strip())
    if not gone:
        return ToolResult(f"'{keyword}' 관련해서 기억하는 게 없는데?", ok=False)
    return ToolResult("알았어, 잊어버릴게. (" + "; ".join(gone) + ")", changed=True)
