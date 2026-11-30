"""시스템 트레이 아이콘: 검은 화면에 녹색 줄 (캐런 얼굴).

왼쪽 클릭 = 말하기 (코파일럿 키와 같음).
오른쪽 클릭 메뉴 = 말하기 / 글자로 입력 / 빠른 실행 / 창 보기 / '캐런' 호출어 켜고 끄기 / 종료.
듣는 중·생각 중에는 아이콘의 줄 모양이, 일하는 중(주황)·오류(빨강)에는 줄 색이 바뀐다.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter

from .config import ROOT

ICO = ROOT / "data" / "karen.ico"
# 상태별 (줄, 번지는 빛, 테두리). 바로가기 .ico는 늘 normal
COLORS = {"normal": ((61, 255, 110, 255), (20, 200, 80, 255), (30, 110, 55, 255)),
          "working": ((255, 159, 28, 255), (210, 110, 10, 255), (122, 74, 16, 255)),
          "error": ((255, 59, 59, 255), (200, 25, 25, 255), (122, 28, 28, 255))}
SHAPES = ("idle", "listening", "thinking")
TITLES = {"loading": "준비 중…", "idle": "대기 중", "listening": "듣는 중…", "thinking": "생각 중…"}


def draw(size: int = 64, shape: str = "idle", mood: str = "normal") -> Image.Image:
    """shape: idle(잔물결) / listening(큰 물결) / thinking(혹 하나)."""
    line, halo, edge = COLORS[mood]
    s = size * 4  # 크게 그려서 줄이면 선이 매끈함
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.2), fill=(0, 0, 0, 255),
                        outline=edge, width=max(2, s // 28))
    cy, pts = s / 2, []
    for i in range(41):
        x = i / 40
        env = math.sin(math.pi * x) ** 1.3
        if shape == "listening":
            y = s * 0.22 * env * math.sin(x * 15)
        elif shape == "thinking":
            y = -s * 0.2 * math.exp(-(((x - 0.62) / 0.12) ** 2))
        else:
            y = s * 0.09 * env * math.sin(x * 2 * math.pi)
        pts.append((s * 0.14 + x * s * 0.72, cy + y))
    glow = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    ImageDraw.Draw(glow).line(pts, fill=halo, width=int(s * 0.13), joint="curve")
    img.alpha_composite(glow.filter(ImageFilter.GaussianBlur(s * 0.04)))
    d.line(pts, fill=line, width=int(s * 0.065), joint="curve")
    return img.resize((size, size), Image.LANCZOS)


def save_ico() -> Path:
    """바로가기용 .ico (여러 크기)."""
    ICO.parent.mkdir(parents=True, exist_ok=True)
    draw(256).save(ICO, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ICO


class Tray:
    def __init__(self, on_talk: Callable[[], None], on_show: Callable[[], None],
                 on_toggle_wake: Callable[[], None], wake_on: Callable[[], bool], on_quit: Callable[[], None],
                 on_type: Callable[[], None] | None = None, on_quick: Callable[[], None] | None = None):
        import pystray
        from pystray import Menu, MenuItem

        self.images = {(k, m): draw(64, k, m) for k in SHAPES for m in COLORS}
        extra = []
        if on_type:
            extra.append(MenuItem("글자로 입력", lambda: on_type()))
        if on_quick:
            extra.append(MenuItem("빠른 실행", lambda: on_quick()))
        menu = Menu(
            MenuItem("말하기", lambda: on_talk(), default=True),  # default = 아이콘 왼쪽 클릭
            *extra,
            MenuItem("창 보기", lambda: on_show()),
            MenuItem("'캐런' 호출어 듣기", lambda: on_toggle_wake(), checked=lambda item: wake_on()),
            Menu.SEPARATOR,
            MenuItem("Karen 종료", lambda: on_quit()),
        )
        self.icon = pystray.Icon("Karen", self.images["idle", "normal"], "Karen — 준비 중…", menu)
        self.state = ""
        self.mood = "normal"

    def start(self) -> "Tray":
        self.icon.run_detached()
        return self

    def stop(self) -> None:
        try:
            self.icon.stop()
        except Exception:
            pass

    def _refresh(self) -> None:
        shape = self.state if self.state in SHAPES else "idle"
        self.icon.icon = self.images[shape, self.mood]

    def set_mood(self, mood: str) -> None:
        """캐런 창의 얼굴 색이 바뀌면 아이콘 색도 같이."""
        self.mood = mood
        self._refresh()

    def on_event(self, kind: str, value) -> None:
        """io.subscribe 로 받는 상태 알림 → 아이콘 모양과 툴팁 갱신."""
        if kind != "state" or value == self.state:
            return
        self.state = value
        self._refresh()
        self.icon.title = f"Karen — {TITLES.get(value, value)}"
