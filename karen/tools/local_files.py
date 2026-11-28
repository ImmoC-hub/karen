"""과목 폴더에 이미 있는 파일과 사캠 파일을 비교한다 (이름 + 크기).

- 같은 이름이 없으면 'new'
- 같은 이름에 같은 크기가 하나라도 있으면 'same' (사캠이 크기를 안 알려 줘도 'same')
- 같은 이름이 한 곳에만 있고 크기가 다르면 'changed' → 그 자리에서 갱신 (이전 파일은 백업)
- 같은 이름이 여러 곳에 있고 모두 크기가 다르거나, 사캠에 같은 이름이 여러 크기로 있는데 어느 것과도 안 맞으면
  'ambiguous' → 어느 걸 바꿀지 몰라 건드리지 않고 알리기만 함
"""
from __future__ import annotations

from datetime import date
from pathlib import Path


class LocalFiles:
    def __init__(self, folder: Path):
        self.by_name: dict[str, list[Path]] = {}
        if folder.exists():
            for p in folder.rglob("*"):
                if p.is_file():
                    self.by_name.setdefault(p.name, []).append(p)

    def __contains__(self, name: str) -> bool:
        return name in self.by_name

    def check(self, name: str, size: int | None | set[int]) -> tuple[str, Path | None]:
        """size: 사캠 크기. 사캠에 같은 이름 첨부가 여러 개(과제마다 같은 양식 등)면 그 크기들의 집합을 준다.
        그중 하나라도 로컬과 같으면 'same', 사캠 크기가 여러 개인데 다 다르면 어느 게 최신인지 몰라 'ambiguous'."""
        paths = self.by_name.get(name)
        if not paths:
            return "new", None
        remote = ({size} if isinstance(size, int) else set(size or ())) - {None}
        if not remote:
            return "same", None
        sizes = set()
        for p in paths:
            try:
                sizes.add(p.stat().st_size)
            except OSError:
                pass
        if remote & sizes:
            return "same", None
        if len(paths) == 1 and len(remote) == 1:
            return "changed", paths[0]
        return "ambiguous", None

    def add(self, path: Path) -> None:
        lst = self.by_name.setdefault(path.name, [])
        if path not in lst:
            lst.append(path)


def backup(path: Path) -> Path:
    """갱신 전에 이전 파일을 '이름 (이전 YYYY-MM-DD).확장자'로 옆에 남긴다."""
    tag = date.today().isoformat()
    dst = path.with_name(f"{path.stem} (이전 {tag}){path.suffix}")
    i = 2
    while dst.exists():
        dst = path.with_name(f"{path.stem} (이전 {tag} {i}){path.suffix}")
        i += 1
    path.rename(dst)
    return dst
