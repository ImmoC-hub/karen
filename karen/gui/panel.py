"""캐런 창 바로 위에 붙는 패널: 글자 입력창 / 빠른 실행 목록 (KarenGUI에 섞여 들어가는 믹스인)."""
from __future__ import annotations

import time
import tkinter as tk

from .. import quick
from ..errors import wants_detail
from .ime import InlineIME
from .theme import BG, DIM, FONT, MOODS, SCREEN, UBORDER, UTEXT
from .winapi import (HWND_TOPMOST, SW_HIDE, SW_SHOW, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
                     _force_foreground, _work_area, setup_toolwindow, user32)


class PanelMixin:
    def _build_panel(self) -> None:
        """캐런 창 바로 위: 입력창 또는 빠른 실행 목록."""
        S = self.px
        p = self.panel = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg=UBORDER)
        self.PW = self.px(340)
        body = tk.Frame(p, bg=BG)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", padx=S(10), pady=(S(7), S(5)))
        self.ptitle = tk.Label(head, fg=UBORDER, bg=BG, font=(FONT, 9, "bold"))
        self.ptitle.pack(side="left")
        close = self.pclose = tk.Label(head, text="✕", fg=DIM, bg=BG, font=("Segoe UI", 9), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.close_panel())
        self.pcontent = tk.Frame(body, bg=BG)
        self.pcontent.pack(fill="x")
        self.entry = tk.Entry(self.pcontent, bg=SCREEN, fg=UTEXT, insertbackground=UTEXT, relief="flat",
                              font=(FONT, 11), highlightthickness=1, highlightbackground=UBORDER,
                              highlightcolor=UTEXT)
        for key in ("<Return>", "<KP_Enter>"):
            self.entry.bind(key, lambda e: self._submit())
        self.entry.bind("<Escape>", lambda e: self.close_panel())
        self.entry.bind("<FocusOut>", lambda e: self.root.after(200, self._focus_check))
        self.rows = tk.Frame(self.pcontent, bg=BG)
        self.phint = tk.Label(body, fg=DIM, bg=BG, font=(FONT, 8), anchor="w")
        self.phint.pack(fill="x", padx=S(11), pady=(S(5), S(7)))
        p.update()
        self._sending = False
        self.ime = InlineIME(self.entry)  # 한글 조합 중 글자를 입력창 안에 바로 보여 줌
        self.phwnd = user32.GetAncestor(p.winfo_id(), 2)
        setup_toolwindow(self.phwnd)
        user32.ShowWindow(self.phwnd, SW_HIDE)

    # --- 위 패널 (메인 스레드) ---
    def _panel_theme(self) -> None:
        """빠른 실행 목록은 상태 색을 따름. 입력창은 '나'라서 늘 파란색."""
        m = MOODS[self.mood]
        menu = self.mode == "menu"
        edge = m.line if menu else UBORDER
        self.panel.configure(bg=edge)
        self.ptitle.configure(fg=edge)
        for w in (self.pclose, self.phint):
            w.configure(fg=m.dim if menu else DIM)
        for row in self.rows.winfo_children():
            key, name = row.winfo_children()
            key.configure(fg=m.line, bg=m.btn)
            name.configure(fg=m.text)
        self.menu.configure(fg=m.text, activebackground=m.border, activeforeground=m.line)  # 오른쪽 클릭 메뉴

    def _sync_gate(self) -> None:
        """후킹이 Enter/Ctrl을 가로챌지: 캐런 창이 떠 있고, 확인 대기 중이 아니고, 입력창에 치는 중이 아닐 때만."""
        # 오류·자세히 보기를 띄워 둔 채 오래 있을 때(resting)는 다른 앱의 Enter/Esc를 뺏지 않는다
        self.gate.active = (self.visible and self.pending is None and self.mode != "input"
                            and not self.dfocus and not self.resting)
        typing = self.mode == "input" or self.dfocus
        self.gate.confirm_esc = not typing
        # ← → Enter는 내가 시킨 일일 때만 (클로드가 시킨 확인은 다른 앱에 글을 쓰던 중에 뜰 수 있음)
        self.gate.confirm_nav = self.pending is not None and not typing and not self.pending[1].get("remote")
        self.gate.confirm = self.pending[0] if self.pending else None
        self.gate.menu_open = self.mode == "menu"
        self.gate.listening = self.state == "listening"  # Enter는 듣는 중에만 (다른 앱의 Enter를 뺏지 않게)

    def _place_panel(self) -> None:
        """캐런 창 바로 위에 같은 너비로 붙임 (캐런 창 높이가 바뀌면 _place가 다시 부름)."""
        self.panel.update_idletasks()
        self.root.update_idletasks()
        h = self.panel.winfo_reqheight()
        _, _, right, bottom = _work_area()
        m = self.px(14)
        if self.full:  # 전체화면이면 화면 아래 가운데
            x = (self.fw - self.PW) // 2
            y = self.fh - h - self.px(40)
        else:
            x = right - self.PW - m
            y = bottom - self.root.winfo_reqheight() - m - self.px(8) - h
        self.panel.geometry(f"{self.PW}x{h}+{x}+{y}")
        # 처음 한 번은 Tk가 위치를 무시하고 (0,0)에 둬서 직접도 옮김
        user32.SetWindowPos(self.phwnd, HWND_TOPMOST, x, y, self.PW, h, SWP_NOACTIVATE)

    def open_input(self, text: str = "", cursor: int | None = None) -> None:
        if self.pending:
            return
        if self.state == "listening":  # 말하다가 글자로 바꿈 → 녹음은 버림
            self.on_command(quick.CANCEL)
        S = self.px
        if self.mode != "input":
            self.prev_fg = user32.GetForegroundWindow()
        self.mode = "input"
        self.rows.pack_forget()
        self.entry.pack(fill="x", padx=S(10), ipady=S(5))
        self.ime.reset()
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.icursor(len(text) if cursor is None else cursor)
        self.ptitle.configure(text="나 · 글자로 말하기")
        self._panel_theme()
        self.phint.configure(text="Enter 보내기 · Esc 닫기")
        self._place_panel()
        user32.ShowWindow(self.phwnd, SW_SHOW)
        user32.SetWindowPos(self.phwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)
        _force_foreground(self.phwnd)
        self.entry.focus_force()
        self.show()
        self._sync_gate()

    def open_menu(self, items: list | None = None, title: str = "빠른 실행") -> None:
        """빠른 실행 목록. items를 주면 그 세부 목록 (예: '할 일' → 보기·추가·완료…)."""
        if self.pending:
            return
        S = self.px
        if self.mode == "input":
            self.close_panel()
        self.menu_items = list(items) if items is not None else quick.items()
        self.mode = "menu"
        self._menu_by_hold = False
        self.entry.pack_forget()
        for w in self.rows.winfo_children():
            w.destroy()
        for i, q in enumerate(self.menu_items, 1):
            row = tk.Frame(self.rows, bg=BG, cursor="hand2")
            row.pack(fill="x", pady=(0, S(2)))
            key = tk.Label(row, text=str(i % 10), font=("Consolas", 10, "bold"), width=2)  # 색은 _panel_theme
            key.pack(side="left", padx=(0, S(8)))
            name = tk.Label(row, text=q.label + ("  ▸" if q.children else ""), bg=BG, font=(FONT, 10), anchor="w")
            name.pack(side="left", fill="x", expand=True)
            for w in (row, key, name):
                w.bind("<Button-1>", lambda e, n=i: self._run_quick(n))
                w.bind("<Enter>", lambda e, r=row, nm=name: [x.configure(bg=MOODS[self.mood].border) for x in (r, nm)])
                w.bind("<Leave>", lambda e, r=row, nm=name: (r.configure(bg=BG), nm.configure(bg=BG)))
        self.rows.pack(fill="x", padx=S(10))
        self.ptitle.configure(text=title)
        self._panel_theme()
        self.phint.configure(text="Ctrl 누른 채로 번호 · Esc 닫기" if items is None else "번호 누르기 · Esc 닫기")
        self._place_panel()
        user32.ShowWindow(self.phwnd, SW_SHOWNOACTIVATE)  # 목록은 포커스를 안 뺏음 (번호는 후킹으로 받음)
        user32.SetWindowPos(self.phwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        self.menu_close_at = time.time() + 10
        self.show()
        self._sync_gate()

    def close_panel(self, restore: bool = True) -> None:
        if self.mode is None:
            return
        was_input = self.mode == "input"
        self.mode = None
        user32.ShowWindow(self.phwnd, SW_HIDE)
        if was_input and restore and self.prev_fg:
            user32.SetForegroundWindow(self.prev_fg)  # 원래 쓰던 창으로 돌려줌
        self.prev_fg = 0
        self.touch()
        self._sync_gate()

    def _focus_check(self) -> None:
        """입력창 밖을 클릭하면 닫기."""
        if self.mode != "input":
            return
        try:
            focused = self.panel.focus_get()
        except (KeyError, tk.TclError):
            focused = None
        if focused is None:
            self.close_panel(restore=False)

    def _submit(self) -> None:
        if self.mode == "input" and not self._sending:
            self._sending = True  # 끝 글자를 기다리는 사이 Enter를 또 눌러도 한 번만
            self.ime.finish(self._send)

    def _send(self, text: str) -> None:
        self._sending = False
        if self.mode != "input":  # 그 사이 Esc 등으로 닫힘
            return
        text = text.strip()
        self.close_panel()
        if text:
            if not (self.errors and wants_detail(text)):
                self._new_command()
                self.heard_text = f"“{text}”"
            self.on_command(text)
            self._relayout()

    def _run_quick(self, n: int) -> None:
        items = self.menu_items if self.mode == "menu" else quick.items()
        if self.mode == "menu":
            self.close_panel()
        if not 1 <= n <= len(items):
            return
        q = items[n - 1]
        if q.children:  # 세부 목록 열기 (Ctrl을 떼도 닫히지 않음 → 번호만 눌러 고름)
            self.open_menu(q.children, f"빠른 실행 › {q.label}")
        elif q.template is not None:  # 과목명 같은 빈칸이 있음 → 입력창을 채워서 열기
            pos = q.template.find("{}")
            self.open_input(q.template.replace("{}", ""), max(pos, 0))
        else:
            self._new_command()
            self.on_command((q.label, q.calls))
            self._relayout()

    def _on_key(self, kind: str, v) -> None:
        if kind == "enter":
            if self.state == "listening":  # 큐에서 기다리는 사이 녹음이 끝났으면 무시
                self.open_input()
        elif kind == "confirm":
            asked, what = v
            if self.pending is None or self.pending[0] is not asked:
                return  # 그사이 닫힌 확인 창
            if what in ("left", "right"):
                self.choice = what == "left"
                self._relayout()
            else:
                self._answer(self.choice if what == "enter" else what == "yes")
        elif kind == "ctrl_down":
            self.root.after(350, self._ctrl_hold)
        elif kind == "ctrl_tap":  # 듣는 중에 Ctrl 딸깍 = 말 끝 (바로 받아쓰기 시작)
            if self.state == "listening" and self.mode is None:
                self.on_stop()
        elif kind == "ctrl_up":  # Ctrl을 누른 채로 띄운 목록은 손을 떼면 닫힘
            if self.mode == "menu" and self._menu_by_hold:
                self.close_panel()
        elif kind == "quick":
            self._run_quick(int(v))
        elif kind == "menu_close" and self.mode == "menu":
            self.close_panel()
        elif kind == "esc":  # 창만 떠 있을 때 Esc = 끄기 (켜진 상태에서 코파일럿 키 누르기와 같음)
            if self.doc_open is not None:  # 자세히 보기가 떠 있으면 그것만 닫음
                self.close_detail()
                return
            self.on_command(quick.CANCEL)  # 하던 녹음은 버림
            self._on("sleep", None)

    def _ctrl_hold(self) -> None:
        if self.gate.ctrl_clean and self.gate.active and self.mode is None:
            self.open_menu()
            self._menu_by_hold = True
