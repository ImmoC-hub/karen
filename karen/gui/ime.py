"""tk.Entry에서 한글 조합 중인 글자를 입력창 안에 바로 보여 주기.

Tk 8.6은 조합 중인 글자를 Windows 기본 조합 창(흰 작은 네모)에 따로 그리고, 입력창에는
확정된 글자만 넣는다. 그래서 흰 네모가 뜨고 글자가 한 칸씩 늦게 보인다.

- 창 프로시저를 가로채 기본 조합 창만 끈다. 이 콜백 안에서는 Tk를 절대 부르지 않는다
  (Tcl 이벤트 처리 중에 tkinter를 다시 부르면 tkinter 내부 상태가 깨져 프로세스가 죽음).
- 조합이 바뀌면 창 프로시저가 자기 창에 안 쓰는 키의 '뗌' 메시지를 부친다. Tk가 그걸 KeyRelease로 바꿔
  주면 그때 IME에서 조합 중인 글자를 읽어 커서 자리에 임시로 넣는다. 타이머는 놓쳤을 때 대비용.
- 확정 글자는 Tk가 평소처럼 키 이벤트로 넣고, 그 직전에 임시 글자를 뺀다.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import tkinter as tk

user32 = ctypes.windll.user32
imm32 = ctypes.windll.imm32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
user32.SetWindowLongPtrW.restype = ctypes.c_void_p
user32.SetWindowLongPtrW.argtypes = [wt.HWND, ctypes.c_int, ctypes.c_void_p]
user32.CallWindowProcW.restype = LRESULT
user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
imm32.ImmGetContext.restype = wt.HANDLE
imm32.ImmGetContext.argtypes = [wt.HWND]
imm32.ImmReleaseContext.argtypes = [wt.HWND, wt.HANDLE]
imm32.ImmGetCompositionStringW.restype = wt.LONG
imm32.ImmGetCompositionStringW.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.DWORD]
imm32.ImmNotifyIME.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD, wt.DWORD]

GWLP_WNDPROC = -4
WM_KEYUP, WM_IME_STARTCOMPOSITION, WM_IME_COMPOSITION, WM_IME_SETCONTEXT = 0x101, 0x10D, 0x10F, 0x281
VK_NUDGE = 0xE8  # 어느 키에도 안 쓰이는 번호 (이 창에만 부치므로 다른 앱·후킹에는 안 보임)
GCS_COMPSTR = 0x8
ISC_SHOWUICOMPOSITIONWINDOW = 0x80000000
NI_COMPOSITIONSTR, CPS_COMPLETE, CPS_CANCEL = 0x15, 0x1, 0x4
POLL_MS = 100
FINISH_MS = 40  # 확정 글자가 키 이벤트로 들어올 때까지 기다리는 시간


class InlineIME:
    """entry가 든 Toplevel 창은 입력창 하나만 받는다고 보고, 그 창의 조합 창을 끈다."""

    def __init__(self, entry: tk.Entry) -> None:
        self.entry = entry
        self.pre = ""      # 지금 입력창에 임시로 들어가 있는 조합 중 글자
        self.start = 0     # 그 글자가 시작하는 위치
        self._job = None
        # Win32 키보드 포커스는 위젯이 아니라 Toplevel 창에 있음 → 그 창을 가로챔
        self.hwnd = entry.winfo_toplevel().winfo_id()
        self._proc = WNDPROC(self._wndproc)  # 참조를 들고 있어야 콜백이 안 사라짐
        self._orig = user32.SetWindowLongPtrW(self.hwnd, GWLP_WNDPROC, ctypes.cast(self._proc, ctypes.c_void_p))
        entry.bind("<KeyPress>", self._on_key, add="+")
        entry.bind("<KeyRelease>", lambda e: self._sync(), add="+")
        entry.bind("<FocusIn>", lambda e: self._start(), add="+")
        entry.bind("<FocusOut>", lambda e: self._stop(), add="+")

    # Windows 메시지 (Tk 호출 금지)
    def _wndproc(self, hwnd, msg, wp, lp):
        if msg == WM_IME_SETCONTEXT:
            lp &= ~ISC_SHOWUICOMPOSITIONWINDOW  # 흰 네모(기본 조합 창)는 안 그리게
        elif msg == WM_IME_STARTCOMPOSITION:
            return 0  # 조합 창 위치 잡기도 건너뜀
        elif msg == WM_IME_COMPOSITION:
            res = user32.CallWindowProcW(self._orig, hwnd, msg, wp, lp)
            user32.PostMessageW(hwnd, WM_KEYUP, VK_NUDGE, 0xC0000001)  # Tk에게 '조합이 바뀌었다'고 알림
            return res
        return user32.CallWindowProcW(self._orig, hwnd, msg, wp, lp)

    # Tk 쪽
    def _comp(self) -> str:
        himc = imm32.ImmGetContext(self.hwnd)
        if not himc:
            return ""
        try:
            n = imm32.ImmGetCompositionStringW(himc, GCS_COMPSTR, None, 0)
            if n <= 0:
                return ""
            buf = ctypes.create_unicode_buffer(n // 2 + 1)
            imm32.ImmGetCompositionStringW(himc, GCS_COMPSTR, buf, n)
            return buf.value[: n // 2]
        finally:
            imm32.ImmReleaseContext(self.hwnd, himc)

    def _start(self) -> None:
        if self._job is None:
            self._poll()

    def _stop(self) -> None:
        if self._job is not None:
            self.entry.after_cancel(self._job)
            self._job = None
        self._set_pre("")

    def _sync(self) -> None:
        comp = self._comp()
        if comp != self.pre:
            self._set_pre(comp)

    def _poll(self) -> None:
        self._sync()
        self._job = self.entry.after(POLL_MS, self._poll)

    def _on_key(self, e) -> None:
        """확정 글자가 들어오기 직전 (위젯 바인딩이 기본 입력보다 먼저 돎): 임시 글자를 뺌."""
        if e.char and self.pre:
            self._set_pre("")

    def _set_pre(self, text: str) -> None:
        e = self.entry
        if not text and not self.pre:
            return
        if self.pre:
            e.delete(self.start, self.start + len(self.pre))
        else:
            if e.selection_present():  # 블록을 잡고 치면 그 부분을 바꿈
                e.icursor(e.index("sel.first"))
                e.delete("sel.first", "sel.last")
            self.start = e.index("insert")
        if text:
            e.insert(self.start, text)
        e.icursor(self.start + len(text))
        e.tk.call("tk::EntrySeeInsert", e._w)  # 커서가 안 보이면 따라 스크롤
        self.pre = text

    def _notify(self, how: int) -> None:
        himc = imm32.ImmGetContext(self.hwnd)
        if himc:
            imm32.ImmNotifyIME(himc, NI_COMPOSITIONSTR, how, 0)
            imm32.ImmReleaseContext(self.hwnd, himc)

    def reset(self) -> None:
        """입력창을 새로 열 때: 남은 조합은 취소하고 잊음."""
        self.pre = ""
        self._notify(CPS_CANCEL)

    def finish(self, done) -> None:
        """조합 중인 끝 글자까지 확정한 뒤 done(글). Enter가 글자 확정보다 먼저 와도 끝이 안 잘리게."""
        self._sync()  # 아직 표시 못 한 글자
        shown = self.entry.get()
        if self.pre:
            self._notify(CPS_COMPLETE)

        def read() -> None:
            text = self.entry.get()
            done(shown if len(text) < len(shown) else text)  # 확정 글자가 안 들어왔으면 보이던 글 그대로

        self.entry.after(FINISH_MS, read)
