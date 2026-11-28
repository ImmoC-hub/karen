"""사용자 정보·기억 (data/profile.json, git에 안 올라감).

- user  : 이름·학교·학과 등 고정 정보 (직접 고치거나 '기억해'로 추가)
- facts : '~ 기억해'로 저장한 것들 (최근 MAX_FACTS개만 대화에 넣음 — 길면 로컬 모델이 느려짐)
수강 과목은 config.toml 의 [[courses]] 에서 바로 읽는다.
"""
from __future__ import annotations

import datetime as dt
import json

from .config import ROOT

PATH = ROOT / "data" / "profile.json"
MAX_FACTS = 15


def load() -> dict:
    try:
        d = json.loads(PATH.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save(d: dict) -> None:
    PATH.parent.mkdir(parents=True, exist_ok=True)
    PATH.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")


def facts() -> list[str]:
    return [f["text"] for f in load().get("facts", []) if isinstance(f, dict) and f.get("text")]


def add_fact(text: str) -> bool:
    """새로 저장했으면 True, 이미 있던 거면 False."""
    text = " ".join(text.split()).strip().rstrip(".")
    d = load()
    lst = d.setdefault("facts", [])
    if any(f.get("text") == text for f in lst):
        return False
    lst.append({"text": text, "at": dt.date.today().isoformat()})
    save(d)
    return True


def forget_fact(keyword: str) -> list[str]:
    """keyword가 들어간 기억을 지우고, 지운 것들을 돌려줌."""
    d = load()
    keep, gone = [], []
    for f in d.get("facts", []):
        (gone if keyword and keyword in f.get("text", "") else keep).append(f)
    if gone:
        d["facts"] = keep
        save(d)
    return [f["text"] for f in gone]


def _courses() -> list[str]:
    try:
        from .config import load_config

        return [c.name for c in load_config().courses]
    except Exception:
        return []


def prompt_text() -> str:
    """대화 프롬프트에 넣을 사용자 정보 (없으면 '')."""
    d = load()
    u = d.get("user", {}) if isinstance(d.get("user"), dict) else {}
    lines = []
    labels = {"name": "이름", "school": "학교", "major": "학과", "year": "학년", "semester": "이번 학기"}
    info = [f"{labels.get(k, k)} {v}" for k, v in u.items() if v]
    if info:
        lines.append("- " + ", ".join(info))
    cs = _courses()
    if cs:
        lines.append("- 이번 학기 수강 과목: " + ", ".join(cs))
    for f in facts()[-MAX_FACTS:]:
        lines.append(f"- {f}")
    if not lines:
        return ""
    return "네가 아는 사용자 정보 (물어보거나 대화에 필요할 때만 자연스럽게 써라. 부를 땐 이름 말고 '너'):\n" + "\n".join(lines)
