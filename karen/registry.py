"""도구 레지스트리.

도구 추가 = tools/ 에 함수 하나 만들고 @tool 붙이기. 라우터는 여기서 스키마를 읽는다.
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


def tool(
    name: str,
    description: str,
    parameters: dict[str, Any] | None = None,
    required: list[str] | None = None,
    confirm: bool = False,
    schema_hook: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
):
    def deco(fn: Callable[..., ToolResult]):
        if name in _TOOLS:
            raise ValueError(f"duplicate tool: {name}")
        _TOOLS[name] = Tool(name, description, parameters or {}, fn, required or [], confirm, schema_hook)
        return fn

    return deco


def get(name: str) -> Tool:
    return _TOOLS[name]


def has(name: str) -> bool:
    return name in _TOOLS


def all_tools() -> list[Tool]:
    return list(_TOOLS.values())


def schemas() -> list[dict[str, Any]]:
    return [t.schema() for t in _TOOLS.values()]
