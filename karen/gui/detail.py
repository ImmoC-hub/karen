"""자세히 보기: 캐런 왼쪽에 '지이잉' 하고 펼쳐지는 창 (KarenGUI에 섞여 들어가는 믹스인).

가로줄이 번쩍하며 늘어나고 → 위아래로 펼쳐지고 → 깜빡. 닫을 때는 반대로.
저절로는 포커스를 뺏지 않고, 창을 클릭했을 때만 받는다 (드래그해서 Ctrl+C, 또는 [복사] 버튼으로 전체 복사).
"""
from __future__ import annotations

import io
import threading
import time
import tkinter as tk
import wave

from .theme import BG, FONT, MOODS, SCREEN, UTEXT
from .winapi import (HWND_TOPMOST, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
                     _force_foreground, _work_area, setup_toolwindow, user32)

OPEN_SEC, CLOSE_SEC = 0.45, 0.22
LINE_PART, GROW_PART = 0.27, 0.75  # 이 비율까지 가로줄 → 이 비율까지 펼침 → 나머지는 깜빡임


def _zing(up: bool) -> bytes:
    """짧은 '지이잉' 소리 (WAV). TTS와 겹쳐도 되게 sounddevice 대신 winsound로 낸다."""
    import numpy as np

    sr, sec = 22050, 0.42 if up else 0.24
    t = np.arange(int(sr * sec)) / sr
    f0, f1 = (90, 620) if up else (520, 70)
    phase = 2 * np.pi * (f0 * t + (f1 - f0) * t * t / (2 * sec))
    x = np.sign(np.sin(phase)) * 0.35 + np.sin(phase * 2.01) * 0.4  # 톱니 같은 전기음
    x *= 0.65 + 0.35 * np.sin(2 * np.pi * 47 * t)  # 떨림
    x *= np.minimum(1, t / 0.02) * np.minimum(1, (sec - t) / 0.12) * 0.16
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return buf.getvalue()


class DetailMixin:
    def _build_detail(self) -> None:
        S = self.px
        d = self.dwin = tk.Toplevel(self.root)
        d.overrideredirect(True)
        d.attributes("-topmost", True)
        d.attributes("-alpha", 0.0)
        self.dbody = tk.Frame(d, bg=BG)
        self.dbody.pack(fill="both", expand=True, padx=2, pady=2)
        head = tk.Frame(self.dbody, bg=BG)
        head.pack(fill="x", padx=S(12), pady=(S(8), S(4)))
        self.dtitle = tk.Label(head, bg=BG, font=(FONT, 10, "bold"), anchor="w")
        self.dtitle.pack(side="left")
        self.dclose = tk.Label(head, text="✕", bg=BG, font=("Segoe UI", 10), cursor="hand2")
        self.dclose.pack(side="right")
        self.dclose.bind("<Button-1>", lambda e: self.close_detail())
        self.dcopy = tk.Label(head, text="복사", font=(FONT, 9), padx=S(8), cursor="hand2")
        self.dcopy.pack(side="right", padx=(0, S(10)))
        self.dcopy.bind("<Button-1>", lambda e: self._copy_detail())
        mid = tk.Frame(self.dbody, bg=BG)
        mid.pack(fill="both", expand=True, padx=(S(12), S(4)), pady=(0, S(10)))
        self.dscroll = tk.Canvas(mid, width=S(6), bg=BG, highlightthickness=0)
        self.dscroll.pack(side="right", fill="y")
        self.dtext = tk.Text(mid, width=1, height=1, bg=SCREEN, relief="flat", font=(FONT, 10), wrap="word",
                             padx=S(10), pady=S(8), highlightthickness=0, cursor="xterm", insertwidth=0,
                             yscrollcommand=self._scroll_mark, exportselection=False)
        self.dtext.pack(side="left", fill="both", expand=True)
        self.dscroll.bind("<Button-1>", self._scroll_to)
        self.dscroll.bind("<B1-Motion>", self._scroll_to)
        self.dtext.bind("<Key>", self._detail_key)
        self.dtext.bind("<<Paste>>", lambda e: "break")
        self.dtext.bind("<<Cut>>", lambda e: "break")
        for w in (d, self.dtext):
            w.bind("<Button-1>", self._detail_click, add="+")
        d.bind("<FocusOut>", lambda e: self.root.after(150, self._detail_focus_check))
        d.bind("<MouseWheel>", lambda e: self.dtext.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        self.dfx = tk.Canvas(d, bg=SCREEN, highlightthickness=0)  # 펼쳐지는 동안만 위를 덮는 빛줄기·주사선
        self.doc_open: dict | None = None
        self.dfocus = False
        self._dprev_fg = 0
        self._danim = 0
        self._dserial = 0  # 열었을 때의 오류 번호 (그 뒤에 난 오류는 닫아도 확인한 걸로 안 침)
        d.update()
        self.dhwnd = user32.GetAncestor(d.winfo_id(), 2)
        setup_toolwindow(self.dhwnd, noactivate=True)
        user32.ShowWindow(self.dhwnd, SW_HIDE)
        self._detail_theme()
        # 소리는 미리 만들어 둠 (열 때 화면이 안 끊기게)
        self._zings: dict[bool, bytes] = {}
        threading.Thread(target=lambda: self._zings.update({u: _zing(u) for u in (True, False)}), daemon=True).start()

    # --- 모양 ---
    def _detail_theme(self) -> None:
        m = MOODS[self.mood]
        self.dwin.configure(bg=m.line)
        self.dtitle.configure(fg=m.line)
        self.dclose.configure(fg=m.dim)
        self.dcopy.configure(fg=m.line, bg=m.btn)
        t = self.dtext
        t.configure(fg=m.text, selectbackground=m.border, selectforeground="#ffffff")
        t.tag_configure("h", foreground=m.line, font=(FONT, 11, "bold"), spacing1=self.px(10), spacing3=self.px(3))
        t.tag_configure("p", spacing1=self.px(3))
        t.tag_configure("err", foreground="#ff8a8a", spacing1=self.px(3))
        t.tag_configure("dim", foreground=m.dim, font=(FONT, 9), spacing1=self.px(2))
        t.tag_raise("sel")
        self._scroll_mark(*t.yview())

    def _scroll_mark(self, lo, hi) -> None:
        c, lo, hi = self.dscroll, float(lo), float(hi)
        c.delete("all")
        if hi - lo < 0.999:
            h = c.winfo_height()
            c.create_rectangle(0, lo * h, c.winfo_width(), max(hi * h, lo * h + 12), fill=MOODS[self.mood].border, outline="")

    def _scroll_to(self, e) -> None:
        lo, hi = self.dtext.yview()
        self.dtext.yview_moveto(e.y / max(1, self.dscroll.winfo_height()) - (hi - lo) / 2)

    def _fill_detail(self, doc: dict) -> None:
        t = self.dtext
        t.delete("1.0", "end")
        for name in t.tag_names():
            if name.startswith("url"):
                t.tag_delete(name)
        for i, (style, text, url) in enumerate(doc["rows"]):
            tags = (style,)
            if url:
                tag = f"url{i}"
                tags = (style, tag)
                t.tag_configure(tag, foreground=UTEXT, underline=True)
                t.tag_bind(tag, "<ButtonRelease-1>", lambda e, u=url: self._open_url(u))
                t.tag_bind(tag, "<Enter>", lambda e: t.configure(cursor="hand2"))
                t.tag_bind(tag, "<Leave>", lambda e: t.configure(cursor="xterm"))
            t.insert("end", text + "\n", tags)
        t.delete("end-2c", "end-1c")  # 마지막 빈 줄
        t.yview_moveto(0)
        self.dtitle.configure(text=doc["title"])

    def _open_url(self, url: str) -> None:
        import os

        if self.dtext.tag_ranges("sel"):  # 드래그로 고르는 중이면 링크를 열지 않음
            return
        if url.startswith(("http://", "https://")) or os.path.exists(url):
            try:
                os.startfile(url)
            except OSError:
                pass

    def _detail_box(self) -> tuple[int, int, int, int]:
        """(x, y, 너비, 높이): 캐런 왼쪽, 아래를 맞춤. 전체화면이면 화면 왼쪽 위."""
        S = self.px
        left, top, right, bottom = _work_area()
        if self.full:
            x, w, max_h = left + S(40), min(S(480), right - left - S(80)), int((bottom - top) * 0.6)
        else:
            rx = right - self.W - S(14)  # 캐런 창의 왼쪽 끝
            room = rx - left - 2 * S(14)
            w = min(S(440), max(room, S(240)))
            x = max(left, rx - S(14) - w)
            max_h = min(S(640), bottom - top - 2 * S(14))
        self.dwin.geometry(f"{w}x{max_h}+{x}+{top}")
        self.dwin.update_idletasks()
        self.dtext.update_idletasks()
        n = self.dtext.count("1.0", "end", "update", "ypixels")
        n = n[-1] if isinstance(n, tuple) else (n or 0)
        h = max(S(130), min(max_h, n + S(80)))
        return x, (top + S(40)) if self.full else bottom - S(14) - h, w, h

    # --- 열고 닫기 ---
    def _play(self, up: bool) -> None:
        data = self._zings.get(up)
        if data:
            import winsound

            threading.Thread(target=lambda: winsound.PlaySound(data, winsound.SND_MEMORY), daemon=True).start()

    def open_detail(self) -> None:
        doc = self.current_doc()
        if not doc:
            return
        if self.pending is None:
            self.close_panel()
        self.doc_open, self._dserial = doc, self.err_serial
        self._fill_detail(doc)
        self._detail_theme()
        self.dwin.attributes("-alpha", 0.0)
        user32.ShowWindow(self.dhwnd, SW_SHOWNOACTIVATE)
        self._dbox = self._detail_box()
        self._play(True)
        self._animate(True)
        self.show()

    def close_detail(self, restore: bool = True) -> None:
        if self.doc_open is None:
            return
        if restore and self.dfocus and self._dprev_fg:
            user32.SetForegroundWindow(self._dprev_fg)  # 원래 쓰던 창으로 돌려줌
        self.doc_open, self.dfocus, self._dprev_fg = None, False, 0
        if self.err_serial == self._dserial:  # 열어 본 오류는 확인한 것
            self.ack_errors()
        self._play(False)
        self._animate(False)
        self.touch()
        self._relayout()

    def _animate(self, opening: bool) -> None:
        self._danim += 1
        token, t0 = self._danim, time.time()
        self.dfx.place(x=0, y=0, relwidth=1, relheight=1)
        tk.Misc.tkraise(self.dfx)

        def step():
            if token != self._danim:
                return
            p = (time.time() - t0) / (OPEN_SEC if opening else CLOSE_SEC)
            if p >= 1:
                if opening:
                    self._frame(1.0)
                    self.dfx.place_forget()
                    self.dwin.attributes("-alpha", 0.97)
                    self.dwin.update_idletasks()
                    self._scroll_mark(*self.dtext.yview())
                else:
                    self.dwin.attributes("-alpha", 0.0)
                    user32.ShowWindow(self.dhwnd, SW_HIDE)
                return
            self._frame(p if opening else GROW_PART * (1 - p))
            self.root.after(15, step)

        step()

    def _frame(self, p: float) -> None:
        """펼쳐지는 정도 p(0~1)에 맞춰 창 크기와 빛을 그림."""
        x, y, w, h = self._dbox
        m, line = MOODS[self.mood], max(4, self.px(4))
        ease = lambda v: 1 - (1 - min(max(v, 0), 1)) ** 3  # noqa: E731
        ww = int(w * (0.06 + 0.94 * ease(p / LINE_PART)))
        grow = ease((p - LINE_PART) / (GROW_PART - LINE_PART)) if p > LINE_PART else 0.0
        hh = max(line, int(h * grow))
        xx = x + w - ww if not self.full else x  # 캐런 쪽(오른쪽)에서 뻗어 나옴
        yy = y + (h - hh) // 2
        user32.SetWindowPos(self.dhwnd, HWND_TOPMOST, xx, yy, ww, hh, SWP_NOACTIVATE)
        self.dwin.geometry(f"{ww}x{hh}+{xx}+{yy}")
        c = self.dfx
        c.delete("all")
        if p > GROW_PART:  # 다 펼쳐짐: 내용이 깜빡이며 나타남
            on = int((p - GROW_PART) / (1 - GROW_PART) * 5) % 2 == 1 or p >= 1
            if on:
                c.place_forget()
            else:
                c.place(x=0, y=0, relwidth=1, relheight=1)
                tk.Misc.tkraise(c)
            self.dwin.attributes("-alpha", 0.97 if on else 0.7)
        else:
            self.dwin.attributes("-alpha", 0.97)
        if grow <= 0:
            c.configure(bg="#ffffff" if p < LINE_PART * 0.6 else m.line)
        else:
            c.configure(bg=SCREEN)
            for k in range(0, hh, max(4, self.px(4))):  # 주사선
                c.create_line(0, k, ww, k, fill=m.outer, width=2)
            for t, col in ((self.px(26), m.outer), (self.px(12), m.inner), (max(2, self.px(3)), m.line)):
                for cy in {int(hh * 0.5 * (1 - grow)), hh - int(hh * 0.5 * (1 - grow))}:  # 가운데서 위아래로 갈라지는 빛
                    c.create_line(0, cy, ww, cy, fill=col, width=t)
            c.create_rectangle(1, 1, ww - 2, hh - 2, outline=m.line, width=2)
        self.dwin.update_idletasks()

    # --- 복사·포커스 ---
    def _copy(self, text: str) -> None:
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _copy_detail(self) -> None:
        self._copy(self.dtext.get("1.0", "end-1c"))
        self.dcopy.configure(text="복사됨 ✓")
        self.root.after(1500, lambda: self.dcopy.configure(text="복사"))

    def _detail_click(self, e) -> None:
        if self.dfocus or self.doc_open is None:
            return
        self._dprev_fg = user32.GetForegroundWindow()
        self.dfocus = True
        _force_foreground(self.dhwnd)
        self.dtext.focus_force()
        self._sync_gate()

    def _detail_focus_check(self) -> None:
        if self.dfocus and user32.GetForegroundWindow() != self.dhwnd:
            self.dfocus, self._dprev_fg = False, 0
            self.touch()
            self._sync_gate()

    def _detail_key(self, e) -> str | None:
        """읽기 전용: Esc 닫기, Ctrl+C/A (한글 상태에서도 되게 키 번호로), 이동 키만."""
        if e.keysym == "Escape":
            self.close_detail()
        elif e.state & 0x4 and e.keycode == 67:
            if self.dtext.tag_ranges("sel"):
                self._copy(self.dtext.get("sel.first", "sel.last"))
        elif e.state & 0x4 and e.keycode == 65:
            self.dtext.tag_add("sel", "1.0", "end-1c")
        elif e.keysym in ("Up", "Down", "Left", "Right", "Prior", "Next", "Home", "End"):
            return None
        return "break"

    def _raise_detail(self) -> None:
        if self.doc_open is not None:
            user32.SetWindowPos(self.dhwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
