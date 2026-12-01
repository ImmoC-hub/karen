"""과목 폴더에 이미 있는 파일과 사캠 파일을 비교한다 (이름 + 크기).

- 같은 이름이 없으면 'new'
- 같은 이름에 같은 크기가 하나라도 있으면 'same' (사캠이 크기를 안 알려 줘도 'same')
- 같은 이름이 한 곳에만 있고 크기가 다르면 'changed' → 그 자리에 덮어씀
- 같은 이름이 여러 곳에 있고 모두 크기가 다르거나, 사캠에 같은 이름이 여러 크기로 있는데 어느 것과도 안 맞으면
  'ambiguous' → 어느 걸 바꿀지 몰라 건드리지 않고 알리기만 함
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Callable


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


def write_over(dest: Path, write: Callable[[Path], object]) -> None:
    """dest에 새 파일을 쓴다(있으면 덮어씀). 옆의 임시 파일에 다 받은 뒤 바꿔치기하므로, 중간에 실패해도 기존 파일은 그대로다."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.name + ".part")
    try:
        write(tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)
