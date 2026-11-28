"""캐런 창: 부르면 화면 오른쪽 아래에 뜨는 작은 창.

검은 화면에 녹색 줄 = 캐런 얼굴 (스폰지밥의 플랑크톤 컴퓨터 아내).
- 대기: 줄이 거의 평평하게 숨 쉼        - 듣는 중: 마이크 크기만큼 출렁임
- 생각 중: 혹 하나가 좌우로 훑음         - 말하는 중: 크게 진동
들은 말과 캐런의 대답이 글자로 보이고, 확인이 필요하면 [예]/[아니오] 버튼이 뜬다.
도구가 실패하면 그 이유가 붉은 글씨로 뜬다.
한동안 조용하면 저절로 숨는다. 오른쪽 클릭 → 숨기기/종료.

창이 떠 있는 동안(그때만) 키보드:
- Enter            → 캐런 창 바로 위에 입력창 (글자로 말하기). Enter 보내기 / Esc 닫기
- Ctrl 딸깍 (듣는 중) → 녹음 끝
- Ctrl 누른 채로 번호 → 빠른 실행 (Ctrl을 잠시 누르고 있으면 캐런 창 바로 위에 목록이 보임)
- Esc               → 끄기: 하던 말 끊고 창 숨김 (목록이 떠 있으면 목록만 닫음)

Tk는 메인 스레드에서만 만질 수 있어서, 다른 스레드는 post()로 큐에 넣기만 한다.
창은 포커스를 뺏지 않는다(WS_EX_NOACTIVATE) — 타이핑하던 창이 그대로 유지됨.
입력창만 포커스를 가져오고, 닫으면 원래 창으로 돌려준다.
"""
from __future__ import annotations

import math
import queue
import threading
import time
import tkinter as tk

from .. import quick, tts
from ..hotkey import KeyGate
from .face import FaceMixin
from .panel import PanelMixin
from .theme import (BG, BTN, BTN_HOT, BORDER, DIM_ON_DESKTOP, ERR, KEY, FONT, GREEN, SCAN, SCREEN, STATUS, TEXT,
                    UBORDER, UTEXT)
from .winapi import HWND_TOPMOST, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, _work_area, setup_toolwindow, user32


class KarenGUI(PanelMixin, FaceMixin):
    def __init__(self, hide_after: float = 8.0, on_command=None, on_stop=None):
        """on_command(item): 입력창 글(str) / 빠른 실행((이름, [Call])) / quick.CANCEL 을 작업 스레드로 넘김."""
        self.hide_after = hide_after
        self.on_command = on_command or (lambda item: None)
        self.on_stop = on_stop or (lambda: None)  # 듣는 중 Ctrl 딸깍 → 녹음 끝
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
        self.link = ""  # 말풍선을 누르면 열 파일 (사캠 확인 보고서, 캡처 PDF)
        self.t0 = time.time()
        self._fade_id = 0

        root = self.root = tk.Tk()
        root.title("Karen")
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        root.attributes("-alpha", 0.0)
        root.configure(bg=KEY)  # 말풍선·이름이 올라갈 위쪽과 화면 바깥 모서리는 투명
        root.attributes("-transparentcolor", KEY)
        self.s = root.winfo_fpixels("1i") / 96.0  # 화면 배율
        S = self.px
        self.cw, self.ch = S(300), S(140)  # 평소(작은 창) 화면 크기
        self.fw, self.fh = self.cw, self.ch
        self.W = self.fw
        self.TOP_MAX = S(900)
        self.full = False  # 음성으로 부르면 True: 작업표시줄까지 포함해 데스크톱 전체를 채움
        self._mode_built = None

        # 위: 이름·단축키·말풍선 (투명 배경, 내용만큼만 높이가 늘어남)
        self.top = tk.Canvas(root, width=self.W, height=S(30), bg=KEY, highlightthickness=0)
        self.top.pack()
        self.top.tag_bind("btn_x", "<Button-1>", lambda e: self.hide())

        # 아래: 검은 화면 하나 (작은 창은 모서리 둥글게). 화면 전체가 캐런의 얼굴(녹색 줄)
        self.face = tk.Canvas(root, width=self.fw, height=self.fh, bg=KEY, highlightthickness=0)
        self.face.pack()
        self.face.tag_bind("btn_x", "<Button-1>", lambda e: self.hide())
        for cv in (self.top, self.face):  # 결과 보고서·PDF가 있으면 캐런 말풍선을 눌러 열기
            cv.tag_bind("btn_link", "<Button-1>", lambda e: self._open_link())
            cv.tag_bind("btn_link", "<Enter>", lambda e, c=cv: c.configure(cursor="hand2"))
            cv.tag_bind("btn_link", "<Leave>", lambda e, c=cv: c.configure(cursor=""))
        for tag, fn in (("btn_yes", lambda e: self._answer(True)), ("btn_no", lambda e: self._answer(False))):
            self.face.tag_bind(tag, "<Button-1>", fn)
        self._apply_mode()

        self.menu = tk.Menu(root, tearoff=0, bg=BG, fg=TEXT, activebackground=BTN_HOT, activeforeground=GREEN)
        self.menu.add_command(label="숨기기", command=self.hide)
        self.menu.add_command(label="Karen 종료", command=self.quit)
        root.bind_all("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

        root.update()  # 한 번 그려야 실제 창 핸들이 생김
        self.hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        setup_toolwindow(self.hwnd, noactivate=True, bare=True)
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self._build_panel()
        self.gate = KeyGate(lambda k, v: self.post("key", (k, v))).start()
        self._relayout()

    def px(self, v: float) -> int:
        return int(round(v * self.s))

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
        elif kind == "quit":  # 트레이 '종료'
            self.quit()
            return
        elif kind == "sleep":  # 켜진 상태에서 코파일럿 키 = 끄기: 말 끊고, 확인·입력창 닫고, 바로 숨김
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
                self.heard_text, self.lines, self.error_text, self.link = "", [], "", ""
            if v in ("loading", "listening", "thinking"):
                self.show()
            if v == "idle":
                self.hide_at = max(self.hide_at, now + self.hide_after)
        elif kind == "voice":  # 목소리로 부름(True) → 화면 전체를 캐런이 채움 / 키로 부름(False) → 작은 창
            self.full = bool(v)
        elif kind == "progress":  # 오래 걸리는 도구의 진행 상황 ('알고리즘 확인 중 (2/7)')
            self.progress = str(v or "")
        elif kind == "level":
            self.target_level = float(v or 0.0)
        elif kind == "heard":
            self.heard_text = f"“{v}”" if v else "(아무 말도 못 들었어요)"
            self.lines, self.error_text, self.link = [], "", ""  # 새 명령 (글자 입력은 'listening'을 안 거침)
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
        elif kind == "link":  # 끝난 작업의 보고서/PDF 경로 → 말풍선을 누르면 열림
            self.link = str(v or "")
            self.show()
            self.hide_at = max(self.hide_at, now + 20)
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

    @staticmethod
    def _round_pts(x0, y0, x1, y1, r) -> list:
        return [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]

    def _apply_mode(self) -> None:
        """작은 창 ↔ 전체화면 모양 바꾸기 (화면 그림·크기를 새로 만듦)."""
        if self._mode_built == self.full:
            return
        self._mode_built = self.full
        S, c = self.px, self.face
        c.delete("all")
        if self.full:
            self.fw, self.fh = user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)  # 주 모니터 전체(작업표시줄 포함)
            self.top.pack_forget()
            c.configure(width=self.fw, height=self.fh, bg=SCREEN)
            c.create_rectangle(0, 0, self.fw, self.fh, fill=SCREEN, outline="")
            r = 0
        else:
            self.fw, self.fh = self.cw, self.ch
            c.configure(width=self.fw, height=self.fh, bg=KEY)
            self.top.pack(before=c)
            r = S(14)
            c.create_polygon(*self._round_pts(1, 1, self.fw - 1, self.fh - 1, r), smooth=True, fill=SCREEN,
                             outline=BORDER, width=2)
        self.W = self.fw
        self.top.configure(width=self.W)
        for y in range(S(3), self.fh - S(2), max(3, S(3))):  # 옛날 모니터 주사선 (둥근 모서리 안쪽에만)
            d = min(y, self.fh - y)
            inset = 0 if self.full else (3 if d >= r else r - math.sqrt(max(r * r - (r - d) ** 2, 0)) + 3)
            c.create_line(inset, y, self.fw - inset, y, fill=SCAN)

    def _measure(self, c, text: str, font, wrap: int) -> tuple[int, int]:
        i = c.create_text(0, 0, text=text, font=font, width=wrap, anchor="nw")
        x0, y0, x1, y1 = c.bbox(i)
        c.delete(i)
        return x1 - x0, y1 - y0

    def _open_link(self) -> None:
        import os

        if self.link:
            try:
                os.startfile(self.link)
            except OSError:
                pass

    def _bubble(self, c, items: list[tuple[str, str]], border: str, side: str, y: int, tag: str = "") -> int:
        """말풍선 하나. items=[(글, 글자색)]. side 'l'(캐런)/'r'(나). y=풍선 위쪽 끝.
        꼬리는 아래(캐런 쪽)를 가리킴. 꼬리 끝의 y를 돌려줌."""
        S, full = self.px, self.full
        font, pad, gap, tail = (FONT, 14 if full else 10), S(9), S(4), S(10)
        margin = int(self.W * 0.2) if full else S(12)
        wrap = (int(self.W * 0.36) if full else self.W - S(28)) - 2 * pad
        budget = (int(self.fh * 0.3) if full else S(170)) - 2 * pad
        texts, h, w = [], 0, 0
        for text, col in items:
            while True:
                tw, th = self._measure(c, text, font, wrap)
                if h + th <= budget or len(text) < 12:
                    break
                text = text[: int(len(text) * 0.8)].rstrip() + "…"
            h += th + (gap if texts else 0)
            texts.append((text, col, th))
            w = max(w, tw)
        bw, bh = w + 2 * pad, h + 2 * pad
        x0 = margin if side == "l" else self.W - margin - bw
        x1 = x0 + bw
        y0, y1 = y, y + bh
        pts = self._round_pts(x0, y0, x1, y1, S(10))
        tags = ("ui", tag) if tag else "ui"
        c.create_polygon(*pts, smooth=True, fill=SCREEN, outline=border, width=2, tags=tags)
        tx = (x0 + S(24)) if side == "l" else (x1 - S(24))
        d = S(5) if side == "l" else -S(5)
        c.create_polygon(tx - S(7), y1 - 1, tx + S(7), y1 - 1, tx + d, y1 + tail, fill=SCREEN, outline="", tags="ui")
        c.create_line(tx - S(7), y1, tx + d, y1 + tail, tx + S(7), y1, fill=border, width=2, tags="ui")
        cy = y0 + pad
        for text, col, th in texts:
            c.create_text(x0 + pad, cy, text=text, font=font, fill=col, width=wrap, anchor="nw", tags=tags)
            cy += th + gap
        return y1 + tail

    def _relayout(self) -> None:
        self._apply_mode()
        f, S, full = self.face, self.px, self.full
        t = f if full else self.top  # 전체화면이면 말풍선·글씨도 검은 화면 위에, 아니면 본체 위 투명 영역에
        self.top.delete("ui")
        f.delete("ui")
        status = "확인해 주세요" if self.pending else STATUS.get(self.state, "")
        if self.progress and not self.pending:
            status = self.progress
        if tts.busy() and self.state in ("idle", "thinking") and not self.pending:
            status = "말하는 중…"
        # 이름·단축키 (투명 배경 위에 글씨만). 전체화면에서는 검은 바탕에 초록줄(과 말풍선)만
        if full:
            y = int(self.fh * 0.08)
        else:
            t.configure(height=self.TOP_MAX)
            ox, oy = S(12), S(4)
            t.create_text(ox, oy, text="KAREN", fill=GREEN, font=("Consolas", 11, "bold"), anchor="nw", tags="ui")
            st = t.create_text(ox, oy + S(22), text=status, fill=DIM_ON_DESKTOP, font=(FONT, 9), anchor="nw",
                               width=self.W - 2 * ox, tags="ui")  # 단축키 안내 (길면 줄바꿈)
            t.create_text(self.W - ox, oy, text="✕", fill=DIM_ON_DESKTOP, font=("Segoe UI", 10), anchor="ne",
                          tags=("ui", "btn_x"))
            y = t.bbox(st)[3] + S(6)
        if self.heard_text and full:  # 내 말풍선 (오른쪽, 파형 아래)
            self._bubble(t, [(self.heard_text, UTEXT)], UBORDER, "r", int(self.fh * 0.7))
        elif self.heard_text:
            y = self._bubble(t, [(self.heard_text, UTEXT)], UBORDER, "r", y) + S(2)
        items = [("\n".join(self.lines), GREEN)] if self.lines else []
        if self.error_text:
            items.append((self.error_text, ERR))
        if items and self.link:
            items.append(("▶ 눌러서 " + ("PDF 열기" if self.link.lower().endswith(".pdf") else "자세한 보고서 열기"), UTEXT))
        if items:  # 캐런 말풍선 (왼쪽 → 꼬리가 캐런을 가리킴)
            y = self._bubble(t, items, ERR if self.error_text and not self.lines else GREEN, "l",
                             int(self.fh * 0.12) if full else y, tag="btn_link" if self.link else "")
        if not full:
            t.configure(height=y)
        if self.pending:  # [예]/[아니오] (화면 아래쪽)
            W, H = self.fw, self.fh
            bh, gap, bw = S(26), S(8), S(110)
            by = H - (S(60) if full else S(10))
            for i, (label, tag) in enumerate((("예", "btn_yes"), ("아니오", "btn_no"))):
                x0 = W // 2 - bw - gap // 2 + i * (bw + gap)
                f.create_rectangle(x0, by - bh, x0 + bw, by, fill=BTN, outline=GREEN, width=2, tags=("ui", tag))
                f.create_text(x0 + bw // 2, by - bh // 2, text=label, fill=GREEN, font=(FONT, 10, "bold"),
                              tags=("ui", tag))
        self._place()
        self._sync_gate()

    def _place(self) -> None:
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        if self.full:  # 작업표시줄 포함 화면 전체
            self.root.geometry(f"{self.fw}x{self.fh}+0+0")
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        else:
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
                    and (self.full or not self._hovered()) and time.time() > self.hide_at):
                self.hide()
        self.root.after(33 if self.visible else 100, self._tick)
