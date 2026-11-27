"""스킬을 실행/저장/조회/삭제하는 도구. 실제 단계 실행은 main.run_calls 가 맡는다."""
from __future__ import annotations

import shutil
import time
from typing import Any

from .. import registry, skills
from ..registry import ToolResult, tool
from ..router import Call


def _run_skill_hook(s: dict[str, Any]) -> dict[str, Any]:
    all_ = skills.load_all()
    if all_:
        s["description"] += " 저장된 스킬: " + "; ".join(f"'{k.name}' = {k.description}" for k in all_)
        s["input_schema"]["properties"]["name"]["enum"] = [k.name for k in all_]
    else:
        s["description"] += " (지금은 저장된 스킬이 없음)"
    return s


@tool(
    name="run_skill",
    description="사용자가 저장해 둔 스킬(여러 작업 묶음)을 실행한다.",
    parameters={"name": {"type": "string", "description": "실행할 스킬 이름"}},
    required=["name"],
    schema_hook=_run_skill_hook,
)
def run_skill(name: str) -> ToolResult:
    # main.run_calls 가 run_skill 을 단계들로 펼쳐서 실행하므로 여기까지 오면 직접 호출된 경우뿐
    return ToolResult("run_skill은 main에서 펼쳐서 실행돼요.")


def _save_skill_hook(s: dict[str, Any]) -> dict[str, Any]:
    names = [t.name for t in registry.all_tools() if t.name not in skills.RESERVED]
    s["input_schema"]["properties"]["steps"]["items"]["properties"]["tool"]["enum"] = names
    return s


@tool(
    name="save_skill",
    description=(
        "자주 하는 작업 묶음을 스킬로 저장한다. '앞으로 ~라고 하면 ~하고 ~해줘', '이걸 스킬로 저장해' 같은 요청. "
        "각 단계는 다른 도구 이름과 그 도구에 넘길 인자다."
    ),
    parameters={
        "name": {"type": "string", "description": "스킬 이름 (짧게, 예: 수업준비)"},
        "description": {"type": "string", "description": "스킬이 하는 일 한 줄 설명"},
        "triggers": {
            "type": "array",
            "items": {"type": "string"},
            "description": "이 말을 하면 바로 실행할 문구들 (예: ['수업 준비', '수업준비'])",
        },
        "steps": {
            "type": "array",
            "description": "순서대로 실행할 도구 호출들",
            "items": {
                "type": "object",
                "properties": {
                    "tool": {"type": "string", "description": "도구 이름"},
                    "args": {"type": "object", "description": "그 도구의 인자 (없으면 빈 객체)"},
                },
                "required": ["tool"],
            },
        },
    },
    required=["name", "description", "steps"],
    confirm=True,
    schema_hook=_save_skill_hook,
)
def save_skill(
    name: str, description: str, steps: list[dict], triggers: list[str] | None = None, dry_run: bool = False
) -> ToolResult:
    calls = [Call(st.get("tool", ""), dict(st.get("args") or {})) for st in steps]
    sk = skills.Skill(name=name.strip(), description=description.strip(), triggers=list(triggers or [name]), steps=calls)
    errs = skills.validate_steps(calls)
    if errs:
        return ToolResult("스킬을 저장할 수 없어요:\n  " + "\n  ".join(errs), ok=False)
    exists = skills.find(sk.name) is not None
    preview = skills.describe(sk)
    if dry_run:
        return ToolResult(("(같은 이름의 스킬을 덮어써요)\n" if exists else "") + preview, changed=True)
    path = skills.save(sk)
    return ToolResult(f"기억해 둘게요! →{path.name}\n{preview}", changed=True)


@tool(name="list_skills", description="저장된 스킬 목록을 보여준다. '스킬 뭐 있어?', '내 스킬 목록'.")
def list_skills() -> ToolResult:
    all_ = skills.load_all()
    if not all_:
        return ToolResult("저장된 스킬이 없어요. '앞으로 ~라고 하면 ~해줘'라고 말하면 만들 수 있어요.")
    return ToolResult("\n".join(skills.describe(s) for s in all_))


@tool(
    name="delete_skill",
    description="저장된 스킬을 삭제한다. '수업준비 스킬 지워줘'.",
    parameters={"name": {"type": "string", "description": "삭제할 스킬 이름"}},
    required=["name"],
    confirm=True,
)
def delete_skill(name: str, dry_run: bool = False) -> ToolResult:
    s = skills.find(name)
    if s is None or s.path is None:
        names = ", ".join(k.name for k in skills.load_all()) or "없음"
        return ToolResult(f"'{name}' 스킬은 아직 없어요. 저장된 스킬은 {names}예요.", ok=False)
    if dry_run:
        return ToolResult("삭제할 스킬:\n" + skills.describe(s), changed=True)
    trash = skills.SKILLS_DIR / "_deleted"  # 완전 삭제 대신 휴지통 폴더로 이동
    trash.mkdir(parents=True, exist_ok=True)
    shutil.move(str(s.path), str(trash / f"{int(time.time())}_{s.path.name}"))
    return ToolResult(f"'{s.name}' 스킬을 지웠어요. (skills/_deleted 에 보관)", changed=True)
