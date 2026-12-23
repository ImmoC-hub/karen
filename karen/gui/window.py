"""캐런 창: 부르면 화면 오른쪽 아래에 뜨는 작은 창.

검은 화면에 녹색 줄 = 캐런 얼굴 (스폰지밥의 플랑크톤 컴퓨터 아내).
- 대기: 줄이 거의 평평하게 숨 쉼        - 듣는 중: 마이크 크기만큼 출렁임
- 생각 중: 혹 하나가 좌우로 훑음         - 말하는 중: 크게 진동
들은 말과 캐런의 대답이 글자로 보이고, 확인이 필요하면 [예]/[아니오] 버튼이 뜬다.
색: 평소 녹색 / 일하는 중(뒤에서 도는 작업 포함) 주황 / 오류 빨강. 말풍선·글씨·버튼·트레이 아이콘도 같은 색.
도구가 실패하면 요약이 붉은 글씨로 뜨고, 확인할 때까지(새 명령 / 자세히 보기를 닫음 / 직접 닫음) 창이 안 숨는다.
'자세히 보기'를 누르면 캐런 왼쪽에 내용이 펼쳐진다 (detail.py).
한동안 조용하면 저절로 숨는다. 오른쪽 클릭 → 숨기기/종료.

창이 떠 있는 동안(그때만) 키보드:
- Enter (듣는 중)   → 캐런 창 바로 위에 입력창 (글자로 말하기). Enter 보내기 / Esc 닫기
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

from .. import ask, quick, tts
from ..hotkey import KeyGate
from .detail import DetailMixin
from .face import FaceMixin
from .panel import PanelMixin
from .theme import (BG, BTN_HOT, ERR, KEY, FONT, GREEN, MOODS, SCAN, SCREEN, STATUS, TEXT,
                    UBORDER, UTEXT)
from .winapi import HWND_TOPMOST, SW_HIDE, SW_SHOWNOACTIVATE, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE, _work_area, setup_toolwindow, user32


CONFIRM_GRACE = 0.5  # 확인 창이 뜨고 이만큼(초)은 키를 안 받음 (치고 있던 키가 답이 되지 않게)
SHOWN = 400  # 말풍선에 넣는 대답 한 번의 글자 수 (전체는 자세히 보기로)


class KarenGUI(PanelMixin, FaceMixin, DetailMixin):
    def __init__(self, hide_after: float = 15.0, on_command=None, on_stop=None, is_busy=None,
                 on_mood=None):
        """on_command(item): 입력창 글(str) / 빠른 실행((이름, [Call])) / quick.CANCEL 을 작업 스레드로 넘김."""
        self.hide_after = hide_after
        self.on_command = on_command or (lambda item: None)
        self.on_stop = on_stop or (lambda: None)  # 듣는 중 Ctrl 딸깍 → 녹음 끝
        self.is_busy = is_busy or (lambda: False)  # 뒤에서 도는 작업이 있는지
        self.on_mood = on_mood or (lambda mood: None)  # 얼굴 색이 바뀔 때 (트레이 아이콘도 같이)
        self.mood = "normal"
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
        self.choice = False  # 확인 창에서 ← →로 고른 것 (처음은 아니오)
        self.heard_text = ""
        self.errors: list[tuple[str, dict]] = []  # 아직 확인 안 한 실패 (요약, 자세히 보기 문서)
        self.err_serial = 0  # 실패가 생길 때마다 +1
        self.doc: dict | None = None  # 끝난 작업의 자세히 보기 (사캠 확인 결과)
        self.resting = False  # 확인할 것이 남아 떠 있기만 한 상태 (키를 가로채지 않음)
        self.lines: list[str] = []  # 캐런이 한 말 (전체. 말풍선에는 SHOWN자까지만)
        self.notice: list[str] = []  # 아직 확인 안 한 마감 알림 (확인할 때까지 떠 있음)
        self.on_notice_seen = lambda: None
        self.link = ""  # 말풍선을 누르면 열 파일 (캡처 PDF)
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
        self.top.tag_bind("btn_x", "<Button-1>", lambda e: self.dismiss())

        # 아래: 검은 화면 하나 (작은 창은 모서리 둥글게). 화면 전체가 캐런의 얼굴(녹색 줄)
        self.face = tk.Canvas(root, width=self.fw, height=self.fh, bg=KEY, highlightthickness=0)
        self.face.pack()
        self.face.tag_bind("btn_x", "<Button-1>", lambda e: self.dismiss())
        for cv in (self.top, self.face):  # 결과 보고서·PDF가 있으면 캐런 말풍선을 눌러 열기
            for tag, fn in (("btn_link", self._open_link), ("btn_detail", self.open_detail)):
                cv.tag_bind(tag, "<Button-1>", lambda e, f=fn: f())
                cv.tag_bind(tag, "<Enter>", lambda e, c=cv: c.configure(cursor="hand2"))
                cv.tag_bind(tag, "<Leave>", lambda e, c=cv: c.configure(cursor=""))
        for tag, fn in (("btn_yes", lambda e: self._answer(True)), ("btn_no", lambda e: self._answer(False))):
            self.face.tag_bind(tag, "<Button-1>", fn)
        self._apply_mode()

        self.menu = tk.Menu(root, tearoff=0, bg=BG, fg=TEXT, activebackground=BTN_HOT, activeforeground=GREEN)
        self.menu.add_command(label="숨기기", command=self.dismiss)
        self.menu.add_command(label="Karen 종료", command=self.quit)
        root.bind_all("<Button-3>", lambda e: self.menu.tk_popup(e.x_root, e.y_root))

        root.update()  # 한 번 그려야 실제 창 핸들이 생김
        self.hwnd = user32.GetAncestor(root.winfo_id(), 2)  # GA_ROOT
        setup_toolwindow(self.hwnd, noactivate=True, bare=True)
        user32.ShowWindow(self.hwnd, SW_HIDE)
        self._build_panel()
        self._build_detail()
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

    def confirm_remote(self, question: str, timeout: float, cancel: threading.Event) -> bool | None:
        """클로드가 시킨 일의 확인. 말하지 않고, timeout초가 지나거나 cancel이 켜지면(내가 말함) None."""
        ev, box = threading.Event(), {"remote": True}
        self.post("confirm", (question, ev, box))
        end = time.time() + timeout
        while time.time() < end and not cancel.is_set():
            if ev.wait(0.1):
                return box.get("ok", False)
        if ev.is_set():
            return box.get("ok", False)
        box["closed"] = True  # 닫는 사이에 '예'를 눌러도 하지 않음
        self.post("confirm_end", ev)
        return None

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
            self.dismiss()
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
                self.heard_text, self.lines, self.link = "", [], ""  # 오류는 실제로 말이 들어올 때 지움 (부르기만 하면 남음)
                self.doc = None
                q = ask.current()
                if q is not None:  # 되묻는 중: '1번'이라고 답할 수 있게 목록을 남겨 둠
                    self.lines = [q.text]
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
            if v:
                self._new_command()  # 글자 입력은 'listening'을 안 거침
            self.heard_text = f"“{v}”" if v else "(아무 말도 못 들었어)"
            self.show()
        elif kind == "error":  # 도구 실패: 붉은 글씨로, 일반 대답보다 조금 더 오래 보임
            summary, doc = v
            self.errors.append((summary[:400], doc))
            self.err_serial += 1
            self.show()
        elif kind == "doc":  # 끝난 작업의 자세히 보기 (사캠 확인 결과)
            self.doc = v
            self.show()
            self.hide_at = max(self.hide_at, now + 20)
        elif kind == "detail":  # "자세히 보여줘"
            self.open_detail()
        elif kind == "say":
            shown = [ln for ln in str(v).splitlines() if ln.strip() and not ln.lstrip().startswith("→")]
            if shown:
                self._add_line("\n".join(shown))
                self.show()
                self.hide_at = max(self.hide_at, now + max(self.hide_after, len(shown[0]) * 0.15 + 4))
        elif kind == "notice":  # 마감 알림: 소리 없이 글자로만, 키도 가로채지 않음
            fresh = not self.visible
            if fresh:  # 지난 대화는 치우고 작은 창으로
                self.full = False
                self.heard_text, self.lines, self.link, self.doc = "", [], "", None
            self.notice = [str(v)]
            self.show()
            self.resting = fresh or self.resting
        elif kind == "link":  # 끝난 작업의 PDF 경로 → 말풍선을 누르면 열림
            self.link = str(v or "")
            self.show()
            self.hide_at = max(self.hide_at, now + 20)
        elif kind == "confirm_end":  # 시간이 지난 확인 창 닫기
            if self.pending and self.pending[0] is v:
                self._answer(False)
        elif kind == "confirm":
            question, ev, box = v
            if box.get("closed"):
                return
            if self.mode == "menu":
                self.close_panel()
            self.pending, self.choice = (ev, box), False
            self.gate.confirm_from = time.monotonic() + CONFIRM_GRACE
            self._add_line(question)
            self.show()
        self._relayout()

    def _add_line(self, text: str) -> None:
        """캐런이 한 말을 말풍선에. 명령을 처리하는 중(thinking)이면 그 대답끼리 이어 붙이고,
        뒤에서 따로 온 말(시청 끝, 확인 질문 등)이면 지난 대화는 지우고 새 말만 보인다."""
        if self.state == "thinking":
            self.lines = (self.lines + [text])[-3:]
        else:
            self.heard_text, self.lines = "", [text]

    @property
    def error_text(self) -> str:
        return "\n".join(s for s, _ in self.errors[-3:])

    def current_doc(self) -> dict | None:
        """자세히 보기에 넣을 문서: 확인 안 한 오류(최근 것부터), 없으면 끝난 작업의 결과."""
        if not self.errors:
            return self.doc or (self._reply_doc() if self._reply_cut() else None)
        docs = [d for _, d in reversed(self.errors)]
        if self._reply_cut():  # 오류와 함께 뜬 긴 대답도 볼 수 있게
            docs.append(self._reply_doc())
        if len(docs) == 1:
            return docs[0]
        rows: list = []
        for d in docs:
            rows += [("h", d["title"], None), *d["rows"]]
        return {"title": f"오류 {len(self.errors)}개 자세히 보기", "rows": rows}

    def _reply_shown(self) -> str:
        return "\n".join(ln if len(ln) <= SHOWN else ln[:SHOWN].rstrip() + "…" for ln in self.notice + self.lines)

    def _bubble_size(self) -> tuple[tuple, int, int]:
        """말풍선의 (글꼴, 글 너비, 글 높이 한도)."""
        S, full = self.px, self.full
        pad = S(9)
        wrap = (int(self.W * 0.36) if full else self.W - S(28)) - 2 * pad
        return (FONT, 14 if full else 10), wrap, (int(self.fh * 0.3) if full else S(170)) - 2 * pad

    def _reply_cut(self) -> bool:
        """대답이 길어 말풍선에서 잘리는지 (잘리면 '자세히 보기'를 붙임)."""
        if not self.notice and not self.lines:
            return False
        if any(len(ln) > SHOWN for ln in self.notice + self.lines):
            return True
        font, wrap, budget = self._bubble_size()
        c, gap = self.face if self.full else self.top, self.px(4)
        used = self._measure(c, self._reply_shown(), font, wrap)[1]
        extra = [self.error_text] if self.error_text else []
        # 다른 이유로 붙는 줄(오류·사캠 결과·PDF)이 차지하는 자리도 뺌
        if self.errors or self.doc:
            extra.append("▶ 자세히 보기")
        if self.link:
            extra.append("▶ 눌러서 PDF 열기")
        return used + sum(self._measure(c, x, font, wrap)[1] + gap for x in extra) > budget

    def _reply_doc(self) -> dict:
        """캐런이 한 말 전체를 담은 자세히 보기 문서."""
        rows = [("p", ln.rstrip(), None) for text in self.notice + self.lines for ln in text.splitlines() if ln.strip()]
        return {"title": "대답 자세히 보기", "rows": rows}

    def ack_errors(self) -> None:
        """오류를 확인함 → 빨강 끔."""
        self.errors = []

    def ack_notice(self) -> None:
        """마감 알림을 확인함 → 다시 안 알림."""
        if self.notice:
            self.notice = []
            self.on_notice_seen()

    def _new_command(self) -> None:
        self.ack_errors()
        self.ack_notice()
        self.lines, self.link, self.doc = [], "", None

    def touch(self) -> None:
        """방금 뭔가 했음 → 숨기는 시각을 뒤로."""
        self.hide_at = max(self.hide_at, time.time() + self.hide_after)
        self.resting = False

    def dismiss(self) -> None:
        """사용자가 직접 닫음 (✕·Esc·코파일럿 키·숨기기): 떠 있던 오류는 확인한 것."""
        self.close_detail()
        if self.visible and not self.pending and self.mode != "input":
            self.ack_errors()
            self.ack_notice()
        self.hide()
        self._update_mood()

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
                             outline=MOODS[self.mood].border, width=2, tags="frame")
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

    def _bubble(self, c, items: list[tuple], border: str, side: str, y: int, tag: str = "") -> int:
        """말풍선 하나. items=[(글, 글자색[, 누르면 쓸 태그])]. side 'l'(캐런)/'r'(나). y=풍선 위쪽 끝.
        꼬리는 아래(캐런 쪽)를 가리킴. 꼬리 끝의 y를 돌려줌."""
        S, full = self.px, self.full
        font, wrap, budget = self._bubble_size()
        pad, gap, tail = S(9), S(4), S(10)
        margin = int(self.W * 0.2) if full else S(12)
        texts, h, w = [], 0, 0
        links = [it for it in items if len(it) > 2]
        for it in items:
            text, col, own = it[0], it[1], (it[2] if len(it) > 2 else "")
            # 긴 글이 있어도 아래쪽 '자세히 보기' 줄은 잘리지 않게 그 자리를 남겨 둔다
            keep = 0 if own else sum(self._measure(c, x[0], font, wrap)[1] + gap for x in links)
            while True:
                tw, th = self._measure(c, text, font, wrap)
                if h + th + keep <= budget or own or len(text) < 12:
                    break
                text = text[: int(len(text) * 0.8)].rstrip() + "…"
            h += th + (gap if texts else 0)
            texts.append((text, col, th, own))
            w = max(w, tw)
        bw, bh = w + 2 * pad, h + 2 * pad
        x0 = margin if side == "l" else self.W - margin - bw
        x1 = x0 + bw
        y0, y1 = y, y + bh
        pts = self._round_pts(x0, y0, x1, y1, S(10))
        tags = ("ui", tag) if tag else "ui"
        c.create_polygon(*pts, smooth=True, fill=SCREEN, outline=border, width=2, tags=tags)
        if side == "l":  # 꼬리는 캐런 풍선에만 (내 풍선은 꼬리 없음)
            tx, d = x0 + S(24), S(5)
            c.create_polygon(tx - S(7), y1 - 1, tx + S(7), y1 - 1, tx + d, y1 + tail, fill=SCREEN, outline="", tags="ui")
            c.create_line(tx - S(7), y1, tx + d, y1 + tail, tx + S(7), y1, fill=border, width=2, tags="ui")
        cy = y0 + pad
        for text, col, th, own in texts:
            c.create_text(x0 + pad, cy, text=text, font=font, fill=col, width=wrap, anchor="nw",
                          tags=("ui", own) if own else tags)
            cy += th + gap
        return y1 + tail

    def _relayout(self) -> None:
        self._apply_mode()
        m = MOODS[self.mood]
        f, S, full = self.face, self.px, self.full
        t = f if full else self.top  # 전체화면이면 말풍선·글씨도 검은 화면 위에, 아니면 본체 위 투명 영역에
        self.top.delete("ui")
        f.delete("ui")
        status = "확인해 줘" if self.pending else STATUS.get(self.state, "")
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
            t.create_text(ox, oy, text="KAREN", fill=m.line, font=("Consolas", 11, "bold"), anchor="nw", tags="ui")
            st = t.create_text(ox, oy + S(22), text=status, fill=m.dim, font=(FONT, 9), anchor="nw",
                               width=self.W - 2 * ox, tags="ui")  # 단축키 안내 (길면 줄바꿈)
            t.create_text(self.W - ox, oy, text="✕", fill=m.dim, font=("Segoe UI", 10), anchor="ne",
                          tags=("ui", "btn_x"))
            y = t.bbox(st)[3] + S(6)
        if self.heard_text and full:  # 내 말풍선 (오른쪽, 파형 아래)
            self._bubble(t, [(self.heard_text, UTEXT)], UBORDER, "r", int(self.fh * 0.7))
        elif self.heard_text:
            y = self._bubble(t, [(self.heard_text, UTEXT)], UBORDER, "r", y) + S(2)
        items: list[tuple] = [(self._reply_shown(), m.line)] if self.notice or self.lines else []
        if self.error_text:
            items.append((self.error_text, ERR))
        acts = []
        if items and self.current_doc():
            acts.append(("▶ 자세히 보기", UTEXT, "btn_detail"))
        if items and self.link:
            acts.append(("▶ 눌러서 PDF 열기", UTEXT, "btn_link"))
        items += acts
        if items:  # 캐런 말풍선 (왼쪽 → 꼬리가 캐런을 가리킴)
            y = self._bubble(t, items, m.line, "l",
                             int(self.fh * 0.12) if full else y, tag=acts[0][2] if len(acts) == 1 else "")
        if not full:
            t.configure(height=y)
        if self.pending:  # [예]/[아니오] (화면 아래쪽)
            W, H = self.fw, self.fh
            bh, gap, bw = S(26), S(8), S(124)
            nav = not self.pending[1].get("remote")  # ← →로 고를 수 있으면 고른 쪽을 밝게
            by = H - (S(60) if full else S(10))
            for i, (label, tag) in enumerate((("예  ^1", "btn_yes"), ("아니오  ^2 · Esc", "btn_no"))):
                on = nav and self.choice == (i == 0)
                x0 = W // 2 - bw - gap // 2 + i * (bw + gap)
                f.create_rectangle(x0, by - bh, x0 + bw, by, fill=m.line if on else m.btn, outline=m.line, width=2, tags=("ui", tag))
                f.create_text(x0 + bw // 2, by - bh // 2, text=label, fill=m.btn if on else m.line, font=(FONT, 10, "bold"),
                              tags=("ui", tag))
        self._place()
        self._sync_gate()

    def _place(self) -> None:
        self.root.update_idletasks()
        h = self.root.winfo_reqheight()
        if self.full:  # 작업표시줄 포함 화면 전체
            self.root.geometry(f"{self.fw}x{self.fh}+0+0")
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
            self._raise_detail()
        else:
            _, _, right, bottom = _work_area()
            m = self.px(14)
            self.root.geometry(f"{self.W}x{h}+{right - self.W - m}+{bottom - h - m}")
        if self.mode is not None:  # 대답이 늘어 캐런 창이 커지면 위 패널도 따라 올라감
            self._place_panel()

    def show(self) -> None:
        self.touch()
        if self.visible:
            return
        self.visible = True
        self._update_mood()  # 보이기 전에 색부터 (지난 색이 잠깐 비치지 않게)
        self._place()
        self._draw()
        self.root.update_idletasks()
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
        self._fade(1.0)
        self._sync_gate()

    def hide(self) -> None:
        if not self.visible or self.pending or self.mode == "input":
            return
        self.close_panel()
        self.close_detail()
        self.visible = False
        self.resting = False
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
        self._update_mood()  # 창이 숨어 있어도 (트레이 아이콘 색)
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
                if not self.errors and not self.notice and self.doc_open is None:
                    self.hide()
                elif not self.resting:  # 확인할 게 남음: 숨기지 않고 작은 창으로 얌전히 떠 있음
                    self.resting = True
                    if self.full and self.doc_open is None:
                        self.full = False
                        self._relayout()
                    self._sync_gate()
        self.root.after(33 if self.visible else 100, self._tick)
