"""스킬 = 자주 쓰는 도구 호출 묶음. skills/*.toml 로 로컬에 저장된다.

- 말한 문장이 스킬 트리거와 일치하면 LLM을 거치지 않고 바로 실행 (빠르고, 무료, 오프라인 가능)
- 일치하지 않으면 라우터(LLM)가 run_skill 도구로 스킬을 고를 수 있다
"""
from __future__ import annotations

import json
import re
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 (CK 서버)
    import tomli as tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import registry
from .config import ROOT
from .router import Call

SKILLS_DIR = ROOT / "skills"
RESERVED = {"run_skill", "save_skill", "list_skills", "delete_skill"}  # 스킬 단계로 못 쓰는 도구

# 트리거 뒤에 붙어도 되는 말 ("수업 준비 해줘", "카렌 수업준비 ㄱㄱ")
_FILLER = re.compile(r"(해주세요|해줘요|해줘|부탁해|부탁|하자|할게|시작|좀|해|줘|ㄱㄱ|고고|카렌|karen|[.!?~,]+)")


@dataclass
class Skill:
    name: str
    description: str
    triggers: list[str] = field(default_factory=list)
    steps: list[Call] = field(default_factory=list)
    path: Path | None = None


def _norm(s: str) -> str:
    return re.sub(r"\s+", "", s).lower()


def _safe_filename(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "skill"


def load_all() -> list[Skill]:
    out: list[Skill] = []
    if not SKILLS_DIR.is_dir():
        return out
    for p in sorted(SKILLS_DIR.glob("*.toml")):
        try:
            raw = tomllib.loads(p.read_text(encoding="utf-8"))
            out.append(
                Skill(
                    name=raw["name"],
                    description=raw.get("description", ""),
                    triggers=list(raw.get("triggers", [])),
                    steps=[Call(s["tool"], dict(s.get("args", {}))) for s in raw.get("steps", [])],
                    path=p,
                )
            )
        except Exception as e:  # 깨진 파일 하나 때문에 전체가 죽지 않게
            print(f"(스킬 파일 무시: {p.name} — {e})")
    return out


def find(name: str) -> Skill | None:
    n = _norm(name)
    for s in load_all():
        if _norm(s.name) == n:
            return s
    return None


def match_trigger(text: str) -> Skill | None:
    """문장이 '트리거 + 군더더기 말'로만 이뤄졌을 때만 매칭. ('수업준비 스킬 지워줘'는 매칭 안 됨)"""
    t = _norm(text)
    best: tuple[int, Skill] | None = None
    for s in load_all():
        for trig in s.triggers:
            nt = _norm(trig)
            if nt and nt in t and not _FILLER.sub("", t.replace(nt, "", 1)):
                if best is None or len(nt) > best[0]:
                    best = (len(nt), s)
    return best[1] if best else None


def validate_steps(steps: list[Call]) -> list[str]:
    errs: list[str] = []
    if not steps:
        errs.append("단계가 하나도 없어요.")
    for i, st in enumerate(steps, 1):
        if st.name in RESERVED:
            errs.append(f"{i}단계: '{st.name}'은 스킬 안에서 쓸 수 없어요.")
        elif not registry.has(st.name):
            errs.append(f"{i}단계: '{st.name}'이라는 도구가 없어요.")
        else:
            allowed = set(registry.get(st.name).parameters)
            bad = set(st.args) - allowed
            if bad:
                errs.append(f"{i}단계: {st.name}에 없는 인자 {sorted(bad)}")
    return errs


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)  # JSON 문자열 이스케이프 = TOML 기본 문자열과 호환


def to_toml(s: Skill) -> str:
    lines = [
        f"name = {_toml_value(s.name)}",
        f"description = {_toml_value(s.description)}",
        f"triggers = {_toml_value(s.triggers)}",
    ]
    for st in s.steps:
        lines += ["", "[[steps]]", f"tool = {_toml_value(st.name)}"]
        if st.args:
            inner = ", ".join(f"{k} = {_toml_value(v)}" for k, v in st.args.items())
            lines.append(f"args = {{ {inner} }}")
    return "\n".join(lines) + "\n"


def save(s: Skill) -> Path:
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    old = find(s.name)
    path = old.path if old and old.path else SKILLS_DIR / f"{_safe_filename(s.name)}.toml"
    path.write_text(to_toml(s), encoding="utf-8")
    return path


def describe(s: Skill) -> str:
    lines = [f"스킬 '{s.name}': {s.description}"]
    if s.triggers:
        lines.append("  트리거: " + ", ".join(f"'{t}'" for t in s.triggers))
    for i, st in enumerate(s.steps, 1):
        lines.append(f"  {i}. {st.name}({json.dumps(st.args, ensure_ascii=False) if st.args else ''})")
    return "\n".join(lines)
