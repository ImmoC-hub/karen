"""캐런 창: 부르면 화면 오른쪽 아래에 뜨는 작은 창.

검은 화면에 녹색 줄 = 캐런 얼굴 (스폰지밥의 플랑크톤 컴퓨터 아내).
- 대기: 줄이 거의 평평하게 숨 쉼        - 듣는 중: 마이크 크기만큼 출렁임
- 생각 중: 혹 하나가 좌우로 훑음         - 말하는 중: 크게 진동
들은 말과 캐런의 대답이 글자로 보이고, 확인이 필요하면 [예]/[아니오] 버튼이 뜬다.
한동안 조용하면 저절로 숨는다. 오른쪽 클릭 → 숨기기/종료.

창이 떠 있는 동안(그때만) 키보드:
- Enter            → 캐런 창 바로 위에 입력창 (글자로 말하기). Enter 보내기 / Esc 닫기
- Ctrl (탭 또는 꾹) → 캐런 창 바로 위에 빠른 실행 목록 → 번호. Ctrl+번호로 바로 실행도 됨

Tk는 메인 스레드에서만 만질 수 있어서, 다른 스레드는 post()로 큐에 넣기만 한다.
창은 포커스를 뺏지 않는다(WS_EX_NOACTIVATE) — 타이핑하던 창이 그대로 유지됨.
입력창만 포커스를 가져오고, 닫으면 원래 창으로 돌려준다.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import math
import queue
import threading
import time
import tkinter as tk

from . import quick, tts
from .hotkey import KeyGate

BG = "#060a07"
SCREEN = "#000000"
BORDER = "#1b5e2e"
GREEN = "#3dff6e"
GLOW1 = "#06240f"
GLOW2 = "#0f5a26"
SCAN = "#030803"
TEXT = "#c9f7d4"
USER = "#7fd8ff"
DIM = "#4f8a5e"
BTN = "#0f2a17"
BTN_HOT = "#1d4d2a"
FONT = "Malgun Gothic"

STATUS = {"loading": "준비 중…", "idle": "대기 중 · Enter 입력 · Ctrl 빠른 실행", "listening": "듣는 중…",
          "thinking": "생각 중…"}

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
SW_HIDE, SW_SHOWNOACTIVATE, SW_SHOW = 0, 4, 5
HWND_TOPMOST = wt.HWND(-1)
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE = 0x1, 0x2, 0x10
GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW, WS_EX_APPWINDOW, WS_EX_NOACTIVATE = 0x80, 0x40000, 0x08000000


def _work_area() -> tuple[int, int, int, int]:
    """작업 표시줄을 뺀 주 모니터 영역 (left, top, right, bottom)."""
    r = wt.RECT()
    user32.SystemParametersInfoW(48, 0, ctypes.byref(r), 0)  # SPI_GETWORKAREA
    return r.left, r.top, r.right, r.bottom


def _force_foreground(hwnd: int) -> None:
    """다른 앱이 앞에 있어도 이 창으로 포커스 가져오기 (그냥 SetForegroundWindow는 Windows가 막음)."""
    fg = user32.GetForegroundWindow()
    t_fg = user32.GetWindowThreadProcessId(fg, None) if fg else 0
    t_me = kernel32.GetCurrentThreadId()
    attached = bool(t_fg and t_fg != t_me and user32.AttachThreadInput(t_fg, t_me, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached:
            user32.AttachThreadInput(t_fg, t_me, False)


class KarenGUI:
    def __init__(self, hide_after: float = 8.0, on_command=None):
        """on_command(item): 입력창 글(str) / 빠른 실행((이름, [Call])) / quick.CANCEL 을 작업 스레드로 넘김."""
        self.hide_after = hide_after
        self.on_command = on_command or (lambda item: None)
        self.mode: str | None = None  # 위 패널: None / "input" / "menu"
        self.menu_items: list[quick.Quick] = []
        self.menu_close_at = 0.0
        self._menu_by_hold = False
        self.prev_fg = 0
        self.q: queue.Queue = queue.Queue()
        self.state = "loading"
        self.progress = ""  # 도구가 알려주는 진행 상황(있으면 상태 줄에 대신 표시)
        self.level = 0.0
        self.target_level = 0.0
        self.visible = False
        self.hide_at = 0.0
        self.pending: tuple[threading.Event, dict] | None = None
        self.heard_text = ""
        self.lines: list[str] = []
        self.t0 = time.time()
        self._fade_id = 0

        root = self.root = tk.Tk()
        root.title("Karen")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.0)
        root.configure(bg=BORDER)
        self.s = root.winfo_fpixels("1i") / 96.0  # 화면 배율
        S = self.px
        self.W = S(340)
        self.fw, self.fh = self.W - S(22), S(92)

        body = tk.Frame(root, bg=BG)
        body.pack(fill="both", expand=True, padx=1, pady=1)

        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", padx=S(10), pady=(S(7), 0))
        tk.Label(head, text="KAREN", fg=GREEN, bg=BG, font=("Consolas", 9, "bold")).pack(side="left")
        self.status = tk.Label(head, text=STATUS["loading"], fg=DIM, bg=BG, font=(FONT, 8))
        self.status.pack(side="left", padx=(S(8), 0))
        close = tk.Label(head, text="✕", fg=DIM, bg=BG, font=("Segoe UI", 9), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.hide())

        self.face = tk.Canvas(body, width=self.fw, height=self.fh, bg=SCREEN, highlightthickness=1,
                              highlightbackground=GLOW2)
        self.face.pack(padx=S(10), pady=(S(6), S(8)))
        for y in range(0, self.fh, max(3, S(3))):  # 옛날 모니터 주사선 느낌
            self.face.create_line(0, y, self.fw, y, fill=SCAN)

        wrap = self.fw
        self.heard = tk.Label(body, fg=USER, bg=BG, font=(FONT, 9), wraplength=wrap, justify="left", anchor="w")
        self.reply = tk.Label(body, fg=TEXT, bg=BG, font=(FONT, 10), wraplength=wrap, justify="left", anchor="w")
        self.btns = tk.Frame(body, bg=BG)
        self._button("예", True).pack(side="left", expand=True, fill="x", padx=(0, S(4)))
        self._button("아니오", False).pack(side="left", expand=True, fill="x", padx=(S(4), 0))
        self.bottom = tk.Frame(body, bg=BG, height=S(4))
        self.bottom.pack(fill="x")

        self.menu = tk.Menu(root, tearoff=0, bg=BG, fg=TEXT, activebackground=BTN_HOT, activeforeground=GREEN)
        self.menu.add_command(label="숨기기", command=self.hide)
        self.menu.add_command(label="Karen 종료", command=self.quit)
        root.bind_all("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

        root.update()  # 한 번 그려야 실제 창 핸들이 생김
        self.hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        ex = user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.hwnd, GWL_EXSTYLE, (ex | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        try:  # Windows 11 둥근 모서리
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(self.hwnd, 33, ctypes.byref(pref), 4)
        except Exception:
            pass
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self._build_panel()
        self.gate = KeyGate(lambda k, v: self.post("key", (k, v))).start()
        self._relayout()

    def _build_panel(self) -> None:
        """캐런 창 바로 위: 입력창 또는 빠른 실행 목록."""
        S = self.px
        p = self.panel = tk.Toplevel(self.root)
        p.overrideredirect(True)
        p.attributes("-topmost", True)
        p.configure(bg=BORDER)
        self.PW = self.W  # 캐런 창과 같은 너비
        body = tk.Frame(p, bg=BG)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        head = tk.Frame(body, bg=BG)
        head.pack(fill="x", padx=S(10), pady=(S(7), S(5)))
        tk.Label(head, text="KAREN", fg=GREEN, bg=BG, font=("Consolas", 9, "bold")).pack(side="left")
        self.ptitle = tk.Label(head, fg=DIM, bg=BG, font=(FONT, 8))
        self.ptitle.pack(side="left", padx=(S(8), 0))
        close = tk.Label(head, text="✕", fg=DIM, bg=BG, font=("Segoe UI", 9), cursor="hand2")
        close.pack(side="right")
        close.bind("<Button-1>", lambda e: self.close_panel())
        self.pcontent = tk.Frame(body, bg=BG)
        self.pcontent.pack(fill="x")
        self.entry = tk.Entry(self.pcontent, bg=SCREEN, fg=TEXT, insertbackground=GREEN, relief="flat",
                              font=(FONT, 11), highlightthickness=1, highlightbackground=GLOW2,
                              highlightcolor=GREEN)
        for key in ("<Return>", "<KP_Enter>"):
            self.entry.bind(key, lambda e: self._submit())
        self.entry.bind("<Escape>", lambda e: self.close_panel())
        self.entry.bind("<FocusOut>", lambda e: self.root.after(200, self._focus_check))
        self.rows = tk.Frame(self.pcontent, bg=BG)
        self.phint = tk.Label(body, fg=DIM, bg=BG, font=(FONT, 8), anchor="w")
        self.phint.pack(fill="x", padx=S(11), pady=(S(5), S(7)))
        p.update()
        self.phwnd = user32.GetAncestor(p.winfo_id(), 2)
        ex = user32.GetWindowLongW(self.phwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(self.phwnd, GWL_EXSTYLE, (ex | WS_EX_TOOLWINDOW) & ~WS_EX_APPWINDOW)
        try:
            pref = ctypes.c_int(2)
            ctypes.windll.dwmapi.DwmSetWindowAttribute(self.phwnd, 33, ctypes.byref(pref), 4)
        except Exception:
            pass
        user32.ShowWindow(self.phwnd, SW_HIDE)

    def px(self, v: float) -> int:
        return int(round(v * self.s))

    def _button(self, text: str, value: bool) -> tk.Label:
        b = tk.Label(self.btns, text=text, fg=GREEN, bg=BTN, font=(FONT, 10, "bold"),
                     pady=self.px(5), cursor="hand2")
        b.bind("<Button-1>", lambda e: self._answer(value))
        b.bind("<Enter>", lambda e: b.configure(bg=BTN_HOT))
        b.bind("<Leave>", lambda e: b.configure(bg=BTN))
        return b

    # --- 다른 스레드에서 부르는 것 ---
    def post(self, kind: str, value=None) -> None:
        self.q.put((kind, value))

    def confirm(self, question: str) -> bool:
        """io.confirm 자리에 끼울 함수. 버튼을 누를 때까지 (부른 스레드를) 기다리게 함."""
        ev, box = threading.Event(), {}
        tts.speak(question)
        self.post("confirm", (question, ev, box))
        ev.wait()
        return box.get("ok", False)

    def run(self) -> None:
        self.root.after(30, self._tick)
        self.root.mainloop()

    def quit(self) -> None:
        self._answer(False)
        self.gate.stop()
        self.root.quit()

    # --- 위 패널 (메인 스레드) ---
    def _sync_gate(self) -> None:
        """후킹이 Enter/Ctrl을 가로챌지: 캐런 창이 떠 있고, 확인 대기 중이 아니고, 입력창에 치는 중이 아닐 때만."""
        self.gate.active = self.visible and self.pending is None and self.mode != "input"
        self.gate.menu_open = self.mode == "menu"

    def _place_panel(self) -> None:
        """캐런 창 바로 위에 같은 너비로 붙임 (캐런 창 높이가 바뀌면 _place가 다시 부름)."""
        self.panel.update_idletasks()
        self.root.update_idletasks()
        h = self.panel.winfo_reqheight()
        _, _, right, bottom = _work_area()
        m = self.px(14)
        x = right - self.W - m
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
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.icursor(len(text) if cursor is None else cursor)
        self.ptitle.configure(text="글자로 말하기")
        self.phint.configure(text="Enter 보내기 · Esc 닫기")
        self._place_panel()
        user32.ShowWindow(self.phwnd, SW_SHOW)
        user32.SetWindowPos(self.phwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE)
        _force_foreground(self.phwnd)
        self.entry.focus_force()
        self.show()
        self._sync_gate()

    def open_menu(self) -> None:
        if self.pending:
            return
        S = self.px
        if self.mode == "input":
            self.close_panel()
        self.menu_items = quick.items()
        self.mode = "menu"
        self._menu_by_hold = False
        self.entry.pack_forget()
        for w in self.rows.winfo_children():
            w.destroy()
        for i, q in enumerate(self.menu_items, 1):
            row = tk.Frame(self.rows, bg=BG, cursor="hand2")
            row.pack(fill="x", pady=(0, S(2)))
            key = tk.Label(row, text=str(i % 10), fg=GREEN, bg=BTN, font=("Consolas", 10, "bold"), width=2)
            key.pack(side="left", padx=(0, S(8)))
            name = tk.Label(row, text=q.label, fg=TEXT, bg=BG, font=(FONT, 10), anchor="w")
            name.pack(side="left", fill="x", expand=True)
            for w in (row, key, name):
                w.bind("<Button-1>", lambda e, n=i: self._run_quick(n))
                w.bind("<Enter>", lambda e, r=row, nm=name: (r.configure(bg=BTN_HOT), nm.configure(bg=BTN_HOT)))
                w.bind("<Leave>", lambda e, r=row, nm=name: (r.configure(bg=BG), nm.configure(bg=BG)))
        self.rows.pack(fill="x", padx=S(10))
        self.ptitle.configure(text="빠른 실행")
        self.phint.configure(text="번호 누르기 (Ctrl+번호도 됨) · Esc 닫기")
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
        self.hide_at = max(self.hide_at, time.time() + self.hide_after)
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
        text = self.entry.get().strip()
        self.close_panel()
        if text:
            self.heard_text, self.lines = f"“{text}”", []
            self.on_command(text)
            self._relayout()

    def _run_quick(self, n: int) -> None:
        items = self.menu_items if self.mode == "menu" else quick.items()
        if self.mode == "menu":
            self.close_panel()
        if not 1 <= n <= len(items):
            return
        q = items[n - 1]
        if q.template is not None:  # 과목명 같은 빈칸이 있음 → 입력창을 채워서 열기
            pos = q.template.find("{}")
            self.open_input(q.template.replace("{}", ""), max(pos, 0))
        else:
            self.on_command((q.label, q.calls))

    def _on_key(self, kind: str, v) -> None:
        if kind == "enter":
            self.open_input()
        elif kind == "ctrl_down":
            self.root.after(350, self._ctrl_hold)
        elif kind == "ctrl_tap":
            if self.mode != "menu":
                self.open_menu()
            elif self._menu_by_hold:  # 꾹 눌러서 연 목록은 손을 떼도 남겨 둠
                self._menu_by_hold = False
            else:  # 목록이 떠 있을 때 Ctrl을 한 번 더 = 닫기
                self.close_panel()
        elif kind == "quick":
            self._run_quick(int(v))
        elif kind == "menu_close" and self.mode == "menu":
            self.close_panel()

    def _ctrl_hold(self) -> None:
        if self.gate.ctrl_clean and self.gate.active and self.mode is None:
            self.open_menu()
            self._menu_by_hold = True

    # --- 메인 스레드 ---
    def _on(self, kind: str, v) -> None:
        now = time.time()
        if kind == "show":  # 트레이 '창 보기'
            self.show()
            self.hide_at = now + self.hide_after
        elif kind == "quit":  # 트레이 '종료' / 코파일럿 키 두 번
            self.quit()
            return
        elif kind == "sleep":  # 코파일럿 키 두 번 = 끄기: 말 끊고, 확인·입력창 닫고, 바로 숨김
            self._answer(False)
            self.close_panel(restore=False)
            self.state, self.target_level = "idle", 0.0
            self.hide()
            return
        elif kind == "key":  # 후킹에서 온 Enter / Ctrl / 번호
            self._on_key(*v)
        elif kind == "type":  # 트레이 '글자로 입력'
            self.open_input()
        elif kind == "menu":  # 트레이 '빠른 실행'
            self.open_menu()
        elif kind == "state":
            self.state = v
            self.progress = ""
            if v == "listening":
                self.heard_text, self.lines = "", []
            if v in ("loading", "listening", "thinking"):
                self.show()
            if v == "idle":
                self.hide_at = max(self.hide_at, now + self.hide_after)
        elif kind == "progress":  # 오래 걸리는 도구의 진행 상황 ('알고리즘 확인 중 (2/7)')
            self.progress = str(v or "")
        elif kind == "level":
            self.target_level = float(v or 0.0)
        elif kind == "heard":
            self.heard_text = f"“{v}”" if v else "(아무 말도 못 들었어요)"
            self.lines = []  # 새 명령 (글자 입력은 'listening'을 안 거침)
            self.show()
        elif kind == "say":
            shown = [ln for ln in str(v).splitlines() if ln.strip() and not ln.lstrip().startswith("→")]
            if shown:
                self.lines = (self.lines + ["\n".join(shown)[:400]])[-3:]
                self.show()
                self.hide_at = max(self.hide_at, now + max(self.hide_after, len(shown[0]) * 0.15 + 4))
        elif kind == "confirm":
            question, ev, box = v
            if self.mode == "menu":
                self.close_panel()
            self.pending = (ev, box)
            self.lines = (self.lines + [question])[-3:]
            self.show()
        self._relayout()

    def _answer(self, ok: bool) -> None:
        if self.pending is None:
            return
        ev, box = self.pending
        self.pending = None
        box["ok"] = ok
        ev.set()
        self.hide_at = time.time() + self.hide_after
        self._relayout()

    def _relayout(self) -> None:
        S = self.px
        for w in (self.heard, self.reply, self.btns):
            w.pack_forget()
        if self.heard_text:
            self.heard.configure(text=self.heard_text)
            self.heard.pack(fill="x", padx=S(11), pady=(0, S(4)), before=self.bottom)
        if self.lines:
            self.reply.configure(text="\n".join(self.lines))
            self.reply.pack(fill="x", padx=S(11), pady=(0, S(6)), before=self.bottom)
        if self.pending:
            self.btns.pack(fill="x", padx=S(10), pady=(S(2), S(6)), before=self.bottom)
        status = "확인해 주세요" if self.pending else STATUS.get(self.state, "")
        if self.progress and not self.pending:
            status = self.progress
        if tts.busy() and self.state in ("idle", "thinking") and not self.pending:
            status = "말하는 중…"
        self.status.configure(text=status)
        self._place()
        self._sync_gate()

    def _place(self) -> None:
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        _, _, right, bottom = _work_area()
        m = self.px(14)
        self.root.geometry(f"{self.W}x{h}+{right - self.W - m}+{bottom - h - m}")
        if self.mode is not None:  # 대답이 늘어 캐런 창이 커지면 위 패널도 따라 올라감
            self._place_panel()

    def show(self) -> None:
        self.hide_at = max(self.hide_at, time.time() + self.hide_after)
        if self.visible:
            return
        self.visible = True
        self._place()
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        self._fade(1.0)
        self._sync_gate()

    def hide(self) -> None:
        if not self.visible or self.pending or self.mode == "input":
            return
        self.close_panel()
        self.visible = False
        tts.set_muted(True)  # 창이 숨으면 = 꺼진 상태 → 하던 말도 끊고, 다시 부를 때까지 조용히
        self._sync_gate()
        self._fade(0.0, then_hide=True)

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

        step()

    def _hovered(self) -> bool:
        x, y = self.root.winfo_pointerxy()
        rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
        return rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height()

    def _tick(self) -> None:
        try:
            while True:
                self._on(*self.q.get_nowait())
        except queue.Empty:
            pass
        if self.visible:
            self._draw()
            speaking = tts.busy()
            if speaking != getattr(self, "_was_speaking", False):
                self._was_speaking = speaking
                self._relayout()
            if self.mode == "menu" and time.time() > self.menu_close_at:
                self.close_panel()
            if (self.state == "idle" and not self.pending and self.mode is None and not speaking
                    and not self._hovered() and time.time() > self.hide_at):
                self.hide()
        self.root.after(33 if self.visible else 100, self._tick)

    def _draw(self) -> None:
        c, w, h = self.face, self.fw, self.fh
        cy, t, S = h / 2, time.time() - self.t0, self.px
        self.level += (self.target_level - self.level) * 0.35
        st, speaking = self.state, tts.busy()
        n, pad = 80, S(10)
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
        for width, col in ((S(10), GLOW1), (S(5), GLOW2), (max(2, S(2.4)), GREEN)):
            c.create_line(*pts, fill=col, width=width, smooth=True, capstyle="round", joinstyle="round",
                          tags="wave")
