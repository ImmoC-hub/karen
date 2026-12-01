"""도구 레지스트리.

도구 추가 = tools/ 에 함수 하나 만들고 @tool 붙이기. 라우터는 여기서 스키마를 읽는다.

도구 묶음(group): 관련 도구가 많으면 group()으로 묶음을 만들고 @tool(group=...)로 넣는다.
라우터 1단계에는 묶음이 인자 없는 짧은 도구 하나로만 보이고(프롬프트 절약), 그게 골리면
2단계에서 같은 말을 그 묶음의 자세한 도구들만 넣고 다시 고른다 (router.py).
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any, Callable


@dataclass
class ToolResult:
    text: str
    changed: bool = False  # dry_run일 때 "실제로 바뀔 게 있는가"
    ok: bool = True  # False면 실패 — 창에 붉은 글씨로 뜨고 작업 이력에 실패로 남음
    ask: Any = None  # 되묻는 말이면 ask.Question(후보 있음) 또는 True. 실패가 아님
    exc: BaseException | None = None  # 실패 원인 예외 ('자세히 보기'에 원문이 들어감)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON Schema의 properties
    fn: Callable[..., ToolResult]
    required: list[str] = field(default_factory=list)
    confirm: bool = False  # True면 fn(dry_run=True)로 미리보기 후 사용자 확인
    # 스키마를 호출 시점에 바꿔야 하는 도구용 (예: 스킬 목록을 enum으로 넣기)
    schema_hook: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    group: str | None = None  # 묶음 이름 (있으면 라우터 2단계에서만 보임)

    def schema(self) -> dict[str, Any]:
        s = {
            "name": self.name,
            "description": self.description,
            "input_schema": {
                "type": "object",
                "properties": self.parameters,
                "required": self.required,
            },
        }
        return self.schema_hook(copy.deepcopy(s)) if self.schema_hook else s


_TOOLS: dict[str, Tool] = {}


@dataclass
class Group:
    name: str
    description: str  # 1단계 라우터에 보이는 한 줄
    hint: str = ""  # 2단계 시스템 프롬프트에 덧붙일 규칙
    keywords: str = ""  # 이 정규식이 말에 있으면 1단계를 건너뛰고 바로 2단계 (router.two_stage)


_GROUPS: dict[str, Group] = {}


def group(name: str, description: str, hint: str = "", keywords: str = "") -> str:
    if name in _GROUPS or name in _TOOLS:
        raise ValueError(f"duplicate group: {name}")
    _GROUPS[name] = Group(name, description, hint, keywords)
    return name


def get_group(name: str) -> Group | None:
    return _GROUPS.get(name)


def groups() -> list[Group]:
    return list(_GROUPS.values())


def tool(
    name: str,
    description: str,
    parameters: dict[str, Any] | None = None,
    required: list[str] | None = None,
    confirm: bool = False,
    schema_hook: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    group: str | None = None,
):
    def deco(fn: Callable[..., ToolResult]):
        if name in _TOOLS or name in _GROUPS:
            raise ValueError(f"duplicate tool: {name}")
        if group is not None and group not in _GROUPS:
            raise ValueError(f"unknown group: {group}")
        _TOOLS[name] = Tool(name, description, parameters or {}, fn, required or [], confirm, schema_hook, group)
        return fn

    return deco


def get(name: str) -> Tool:
    return _TOOLS[name]


def has(name: str) -> bool:
    return name in _TOOLS


def all_tools() -> list[Tool]:
    return list(_TOOLS.values())


def schemas(group: str | None = None) -> list[dict[str, Any]]:
    """group=None: 1단계 라우터용 (묶이지 않은 도구 + 묶음마다 인자 없는 도구 하나). group=이름: 그 묶음의 도구들."""
    if group is not None:
        return [t.schema() for t in _TOOLS.values() if t.group == group]
    out = [t.schema() for t in _TOOLS.values() if t.group is None]
    # 인자 없는 도구로 두면 karen-9b가 가끔 깨진 <parameter>를 내서 Ollama가 500 → 짧은 인자 하나 (값은 안 씀)
    out += [{"name": g.name, "description": g.description,
             "input_schema": {"type": "object", "properties": {"request": {"type": "string", "description": "요청 요약"}},
                              "required": []}}
            for g in _GROUPS.values()]
    return out
