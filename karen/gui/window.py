"""캐런 창: 부르면 화면 오른쪽 아래에 뜨는 작은 창.

검은 화면에 녹색 줄 = 캐런 얼굴 (스폰지밥의 플랑크톤 컴퓨터 아내).
- 대기: 줄이 거의 평평하게 숨 쉼        - 듣는 중: 마이크 크기만큼 출렁임
- 생각 중: 혹 하나가 좌우로 훑음         - 말하는 중: 크게 진동
들은 말과 캐런의 대답이 글자로 보이고, 확인이 필요하면 [예]/[아니오] 버튼이 뜬다.
도구가 실패하면 그 이유가 붉은 글씨로 뜬다.
한동안 조용하면 저절로 숨는다. 오른쪽 클릭 → 숨기기/종료.

창이 떠 있는 동안(그때만) 키보드:
- Enter            → 캐런 창 바로 위에 입력창 (글자로 말하기). Enter 보내기 / Esc 닫기
- Ctrl (탭 또는 꾹) → 캐런 창 바로 위에 빠른 실행 목록 → 번호. Ctrl+번호로 바로 실행도 됨
- Esc               → 끄기: 하던 말 끊고 창 숨김 (목록이 떠 있으면 목록만 닫음)

Tk는 메인 스레드에서만 만질 수 있어서, 다른 스레드는 post()로 큐에 넣기만 한다.
창은 포커스를 뺏지 않는다(WS_EX_NOACTIVATE) — 타이핑하던 창이 그대로 유지됨.
입력창만 포커스를 가져오고, 닫으면 원래 창으로 돌려준다.
"""
from __future__ import annotations

import queue
import threading
import time
import tkinter as tk

from .. import quick, tts
from ..hotkey import KeyGate
from .face import FaceMixin
from .panel import PanelMixin
from .theme import BG, BORDER, BTN, BTN_HOT, DIM, ERR, FONT, GLOW2, GREEN, SCAN, SCREEN, STATUS, TEXT, USER
from .winapi import HWND_TOPMOST, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, _work_area, setup_toolwindow, user32


class KarenGUI(PanelMixin, FaceMixin):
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
        self.error_text = ""  # 가장 최근 실패 메시지 (붉은 글씨). 새 명령을 시작하면 지움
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
        self.errlbl = tk.Label(body, fg=ERR, bg=BG, font=(FONT, 10), wraplength=wrap, justify="left", anchor="w")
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
        setup_toolwindow(self.hwnd, noactivate=True)
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self._build_panel()
        self.gate = KeyGate(lambda k, v: self.post("key", (k, v))).start()
        self._relayout()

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
                self.heard_text, self.lines, self.error_text = "", [], ""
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
            self.lines, self.error_text = [], ""  # 새 명령 (글자 입력은 'listening'을 안 거침)
            self.show()
        elif kind == "error":  # 도구 실패: 붉은 글씨로, 일반 대답보다 조금 더 오래 보임
            shown = [ln for ln in str(v).splitlines() if ln.strip() and not ln.lstrip().startswith("→")]
            if shown:
                self.error_text = "\n".join(shown)[:400]
                self.show()
                self.hide_at = max(self.hide_at, now + max(self.hide_after, len(shown[0]) * 0.15 + 8))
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
        for w in (self.heard, self.reply, self.errlbl, self.btns):
            w.pack_forget()
        if self.heard_text:
            self.heard.configure(text=self.heard_text)
            self.heard.pack(fill="x", padx=S(11), pady=(0, S(4)), before=self.bottom)
        if self.lines:
            self.reply.configure(text="\n".join(self.lines))
            self.reply.pack(fill="x", padx=S(11), pady=(0, S(6)), before=self.bottom)
        if self.error_text:
            self.errlbl.configure(text=self.error_text)
            self.errlbl.pack(fill="x", padx=S(11), pady=(0, S(6)), before=self.bottom)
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
