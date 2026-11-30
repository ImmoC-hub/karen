"""캐런 얼굴(줄: 평소 녹색 / 일하는 중 주황 / 오류 빨강) 그리기와 창 페이드 (KarenGUI에 섞여 들어가는 믹스인)."""
from __future__ import annotations

import math
import time

from .. import tts
from .theme import MOODS
from .winapi import SW_HIDE, user32


class FaceMixin:
    def _fade(self, target: float, then_hide: bool = False) -> None:
        self._fade_id += 1
        token = self._fade_id

        def step():
            if token != self._fade_id:  # 더 새로운 페이드가 시작됨
                return
            a = float(self.root.attributes("-alpha"))
            a = min(target, a + 0.12) if target > a else max(target, a - 0.08)
            self.root.attributes("-alpha", a)
            if abs(a - target) > 1e-3:
                self.root.after(16, step)
            elif then_hide:
                user32.ShowWindow(self.hwnd, SW_HIDE)
                if self.full:  # 다음엔 다시 작은 창부터
                    self.full = False
                    self._relayout()

        step()

    def _mood_now(self) -> str:
        """오류(확인 전까지) > 일하는 중(명령 처리·뒤에서 도는 작업, 듣는 중이어도) > 평소. 듣는 중인지는 줄 모양으로 보임."""
        if self.error_text:
            return "error"
        return "working" if self.state == "thinking" or self.is_busy() else "normal"

    def _update_mood(self) -> None:
        mood = self._mood_now()
        if mood == self.mood:
            return
        self.mood = mood
        self.face.itemconfigure("frame", outline=MOODS[mood].border)
        self._relayout()  # 글씨·말풍선·버튼 색
        self._detail_theme()
        self._panel_theme()
        self.on_mood(mood)

    def _draw(self) -> None:
        c, w, h = self.face, self.fw, self.fh
        cy, t, S = h / 2, time.time() - self.t0, self.px
        h = int(self.fh * 0.4) if self.full else S(100)  # 파형 진폭 기준
        self.level += (self.target_level - self.level) * 0.35
        st, speaking = self.state, tts.busy()
        n, pad = (160, S(30)) if self.full else (80, S(10))
        pts: list[float] = []
        for i in range(n):
            x = i / (n - 1)
            env = math.sin(math.pi * x) ** 1.5  # 양 끝은 고정, 가운데만 움직임
            if st == "listening":
                a = (0.05 + 0.95 * self.level) * h * 0.42
                y = a * env * (0.65 * math.sin(x * 22 - t * 13) + 0.35 * math.sin(x * 51 + t * 8))
            elif speaking:
                a = h * 0.3 * (0.3 + 0.7 * abs(math.sin(t * 6.3) * math.sin(t * 2.3 + 1)))
                y = a * env * math.sin(x * 14 - t * 10)
            elif st in ("thinking", "loading"):
                p = 0.5 + 0.42 * math.sin(t * 3.0)
                y = -h * 0.2 * math.exp(-(((x - p) / 0.06) ** 2)) + S(1) * math.sin(x * 40 + t * 6)
            else:
                y = h * 0.025 * env * math.sin(x * 9 + t * 1.6)
            pts += [pad + x * (w - 2 * pad), cy + y]
        c.delete("wave")
        k = 2.5 if self.full else 1
        line, inner, outer = MOODS[self.mood][:3]
        for width, col in ((S(10 * k), outer), (S(5 * k), inner), (max(2, S(2.4 * k)), line)):
            c.create_line(*pts, fill=col, width=width, smooth=True, capstyle="round", joinstyle="round",
                          tags="wave")
        if c.find_withtag("ui"):
            c.tag_lower("wave", "ui")  # 말풍선·글자가 파형 위에
