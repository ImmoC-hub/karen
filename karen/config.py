from __future__ import annotations

import os
try:
    import tomllib
except ModuleNotFoundError:  # Python 3.10 (CK 서버): pip install tomli
    import tomli as tomllib
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Course:
    name: str
    folder: str
    aliases: tuple[str, ...]
    default_subdir: str | None = None  # None이면 전역 기본값 사용
    short: str | None = None  # 노션 제목 등에 쓰는 줄임말 (없으면 가장 짧은 한글 별칭)
    # 과목별 하위폴더 규칙: ((하위폴더, (정규식, ...)), ...). 파일명(확장자 제외)에 맞으면 전역 키워드보다 먼저 적용
    subdir_rules: tuple[tuple[str, tuple[str, ...]], ...] = ()


@dataclass(frozen=True)
class Config:
    downloads: Path
    lectures_root: Path
    semester: str
    router_model: str
    router_base_url: str | None
    router_backend: str
    local_model: str
    local_base_url: str
    chat_model: str | None
    keep_alive: str
    chat_style: str
    stt_model: str
    stt_language: str
    stt: dict
    capture: dict
    watch: dict
    wake: dict
    min_age_seconds: int
    skip_suffixes: tuple[str, ...]
    lecture_suffixes: tuple[str, ...]
    default_subdir: str
    subdir_keywords: dict[str, tuple[str, ...]]
    courses: tuple[Course, ...]
    notion: dict = field(default_factory=dict)
    remind: dict = field(default_factory=dict)
    claude: dict = field(default_factory=dict)

    @property
    def semester_dir(self) -> Path:
        return self.lectures_root / self.semester


def load_config(path: Path | None = None) -> Config:
    path = path or Path(os.environ.get("KAREN_CONFIG") or ROOT / "config.toml")
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    org = raw["organize"]
    return Config(
        downloads=Path(raw["paths"]["downloads"]),
        lectures_root=Path(raw["paths"]["lectures_root"]),
        semester=raw["paths"]["semester"],
        router_model=raw["router"]["model"],
        router_base_url=raw["router"].get("base_url"),
        router_backend=raw["router"].get("backend", "api"),
        local_model=raw["router"].get("local_model", "qwen3.5:4b"),
        local_base_url=raw["router"].get("local_base_url", "http://localhost:11434"),
        chat_model=raw["router"].get("chat_model"),
        keep_alive=str(raw["router"].get("keep_alive", "5m")),
        chat_style=str(raw["router"].get("chat_style", "v2")),
        stt_model=raw.get("stt", {}).get("model", "small"),
        stt_language=raw.get("stt", {}).get("language", "ko"),
        stt=raw.get("stt", {}),
        capture=raw.get("capture", {}),
        watch=raw.get("watch", {}),
        wake=raw.get("wake", {}),
        min_age_seconds=org["min_age_seconds"],
        skip_suffixes=tuple(org["skip_suffixes"]),
        lecture_suffixes=tuple(org["lecture_suffixes"]),
        default_subdir=org["default_subdir"],
        subdir_keywords={k: tuple(v) for k, v in org["subdir_keywords"].items()},
        notion=raw.get("notion", {}),
        remind=raw.get("remind", {}),
        claude=raw.get("claude", {}),
        courses=tuple(
            Course(
                name=c["name"],
                folder=c["folder"],
                aliases=tuple(c.get("aliases", [])),
                default_subdir=c.get("default_subdir"),
                short=c.get("short"),
                subdir_rules=tuple((k, tuple(v)) for k, v in (c.get("subdir_rules") or {}).items()),
            )
            for c in raw["courses"]
        ),
    )
