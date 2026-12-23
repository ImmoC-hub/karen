"""코파일럿 키 전역 단축키 + 캐런 창이 떠 있을 때의 Enter/Ctrl/번호키.

이 노트북(갤럭시북)의 코파일럿 키 = Win + 왼쪽Shift + F23 동시 입력.
저수준 키보드 후킹으로 F23을 가로채고(Windows 검색이 안 열리게),
Win 키가 '단독으로 눌렸다 떼어진 것'으로 보이지 않도록 빈 키(0xE8)를 끼워 넣는다 (시작 메뉴 방지).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
import time
from typing import Callable

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
LRESULT = ctypes.c_ssize_t
VK_F23, VK_MASK = 0x86, 0xE8
WM_KEYDOWN, WM_SYSKEYDOWN = 0x100, 0x104
LLKHF_INJECTED = 0x10


class _KBD(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


_PROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, _PROC, wt.HINSTANCE, wt.DWORD]
user32.SetWindowsHookExW.restype = wt.HHOOK
user32.CallNextHookEx.argtypes = [wt.HHOOK, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.CallNextHookEx.restype = LRESULT
kernel32.GetModuleHandleW.restype = wt.HMODULE


class _Hook:
    """저수준 키보드 후킹 공통: 별도 스레드에서 메시지 루프를 돌린다. _key(vk, down, w) 가 True면 키를 삼킴."""

    def __init__(self):
        self._proc = _PROC(self._cb)  # GC 방지용 참조 유지
        self._tid = 0
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _key(self, vk: int, down: bool, w: int) -> bool:
        raise NotImplementedError

    def _cb(self, n, w, l):
        if n == 0:
            k = ctypes.cast(l, ctypes.POINTER(_KBD)).contents
            if not (k.flags & LLKHF_INJECTED):
                try:
                    if self._key(k.vkCode, w in (WM_KEYDOWN, WM_SYSKEYDOWN), w):
                        return 1
                except Exception:  # 후킹 안에서 예외가 나면 키보드 전체가 굳을 수 있음
                    pass
        return user32.CallNextHookEx(None, n, w, l)

    def _loop(self):
        self._tid = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)

    def start(self):
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT


def _spawn(fn: Callable, *a) -> None:
    threading.Thread(target=fn, args=a, daemon=True).start()  # 후킹 콜백은 빨리 돌려줘야 함


class CopilotKey(_Hook):
    """코파일럿 키를 누를 때마다 on_press() 를, 빠르게 두 번 누르면 on_double() 을 (별도 스레드에서) 호출."""

    def __init__(self, on_press: Callable[[], None], vk: int = VK_F23,
                 on_double: Callable[[], None] | None = None, double_sec: float = 0.45):
        super().__init__()
        self.on_press, self.on_double = on_press, on_double
        self.vk, self.double_sec = vk, double_sec
        self._down = False
        self._last = 0.0

    def _key(self, vk: int, down: bool, w: int) -> bool:
        if vk != self.vk:
            return False
        if down:
            if not self._down:  # 키 반복 입력 무시
                self._down = True
                user32.keybd_event(VK_MASK, 0, 0, 0)  # Win 단독 입력으로 안 보이게
                user32.keybd_event(VK_MASK, 0, 2, 0)
                now = time.monotonic()
                if self.on_double and now - self._last < self.double_sec:
                    self._last = 0.0
                    _spawn(self.on_double)
                else:
                    self._last = now
                    _spawn(self.on_press)
        else:
            self._down = False
        return True  # F23 삼킴 → Windows 검색/코파일럿 안 열림


VK_RETURN, VK_ESCAPE = 0x0D, 0x1B
VK_CTRLS = (0x11, 0xA2, 0xA3)


def _digit(vk: int) -> int:
    if 0x31 <= vk <= 0x39:  # 1~9 (윗줄)
        return vk - 0x30
    if 0x61 <= vk <= 0x69:  # 숫자 패드 1~9
        return vk - 0x60
    if vk in (0x30, 0x60):  # 0 = 10번째
        return 10
    return 0


class KeyGate(_Hook):
    """캐런 창이 떠 있을 때만(active) Ctrl+번호 / Esc를, 듣는 중엔 Enter도 가로챈다.

    on_event(kind, value) 를 후킹 스레드에서 부른다 (GUI 큐에 넣기만 할 것).
      enter       : 듣는 중(listening)에만 Enter (Ctrl/Alt 없이) → 입력창
      ctrl_down   : Ctrl 누름 (누른 채로 잠시 있으면 GUI가 빠른 실행 목록을 띄움)
      ctrl_tap    : Ctrl만 눌렀다 뗌 (딸깍) → 듣는 중이면 녹음 끝
      ctrl_up     : Ctrl 뗌 (누른 채로 띄운 목록은 닫힘)
      quick, n    : Ctrl을 누른 채로 번호 (목록이 떠 있을 땐 번호만도 됨)
      menu_close  : 목록이 떠 있을 때 Esc(삼킴) 또는 다른 키(안 삼킴)
      esc         : 목록 없이 창만 떠 있을 때 Esc(삼킴, Ctrl/Alt 없이) → 끄기
      confirm, (확인 창, 키) : 예/아니오를 묻는 중 (active는 꺼져 있음). 키는 yes / no / left / right / enter.
                    Ctrl+1·2는 늘, Esc는 confirm_esc, ← → Enter는 confirm_nav일 때만. 창이 뜨기 전부터 누르고 있던 키는 답이 아님
    """

    def __init__(self, on_event: Callable[[str, object], None]):
        super().__init__()
        self.on_event = on_event
        self.active = False  # GUI가 갱신
        self.menu_open = False  # GUI가 갱신
        self.listening = False  # GUI가 갱신
        self.confirm: object | None = None  # 묻고 있는 확인 창 (GUI가 갱신. 답이 다른 확인 창으로 가지 않게 같이 보냄)
        self.confirm_esc = self.confirm_nav = False  # GUI가 갱신
        self.confirm_from = 0.0  # 이 시각(monotonic)부터 키를 받음
        self._down: set[int] = set()  # 눌려 있는 키 (누르고 있어서 되풀이되는 것 구분)
        self._ctrl = False
        self._other = False  # Ctrl 누른 동안 다른 키도 눌렀나 (Ctrl+C 등은 목록 안 띄움)
        self._eaten: set[int] = set()  # 누름을 삼킨 키는 뗌도 삼킴

    @property
    def ctrl_clean(self) -> bool:
        return self._ctrl and not self._other

    @staticmethod
    def _held(*vks: int) -> bool:
        return any(ctypes.windll.user32.GetAsyncKeyState(v) & 0x8000 for v in vks)

    def _confirm_key(self, vk: int, w: int) -> str | None:
        if self._ctrl:
            return {1: "yes", 2: "no"}.get(_digit(vk))
        if w == WM_SYSKEYDOWN:  # Alt 같이 누름
            return None
        if vk == VK_ESCAPE:
            return "no" if self.confirm_esc else None
        what = {0x25: "left", 0x27: "right", VK_RETURN: "enter"}.get(vk)
        if what is None or not self.confirm_nav or self._held(0x10, 0x5B, 0x5C):  # Shift·Win과 같이 누른 것은 다른 앱의 것
            return None
        return what

    def _key(self, vk: int, down: bool, w: int) -> bool:
        if vk in VK_CTRLS:  # Ctrl 자체는 절대 삼키지 않음 (다른 앱에 Ctrl이 눌린 채로 남지 않게)
            if down and not self._ctrl:
                self._ctrl, self._other = True, False
                if self.active:
                    self.on_event("ctrl_down", None)
            elif not down:
                if self.active:
                    if self.ctrl_clean:
                        self.on_event("ctrl_tap", None)  # 딸깍 (다른 키 없이 눌렀다 뗌)
                    self.on_event("ctrl_up", None)
                self._ctrl = False
            return False
        if not down:
            self._down.discard(vk)
            if vk in self._eaten:
                self._eaten.discard(vk)
                return True
            return False
        fresh = vk not in self._down
        self._down.add(vk)
        if self._ctrl:
            self._other = True
        if not fresh and vk in self._eaten:  # 삼킨 키를 계속 누르고 있음 → 다른 앱으로 새지 않게
            return True
        if self.confirm is not None:
            what = self._confirm_key(vk, w) if fresh and time.monotonic() >= self.confirm_from else None
            if what is None:
                return False
            self.on_event("confirm", (self.confirm, what))
            self._eaten.add(vk)
            return True
        if not self.active:
            return False
        n = _digit(vk)
        if n and (self._ctrl or self.menu_open):
            self.on_event("quick", n)
            self._eaten.add(vk)
            return True
        if vk == VK_RETURN and self.listening and not self._ctrl and w != WM_SYSKEYDOWN:  # SYSKEYDOWN = Alt 같이 누름
            self.on_event("enter", None)
            self._eaten.add(vk)
            return True
        if self.menu_open and vk not in (0x10, 0xA0, 0xA1):  # Shift는 무시
            self.on_event("menu_close", None)
            if vk == VK_ESCAPE:
                self._eaten.add(vk)
                return True
        elif vk == VK_ESCAPE and not self._ctrl and w != WM_SYSKEYDOWN:  # Ctrl+Esc(시작 메뉴)·Alt+Esc는 그대로
            self.on_event("esc", None)
            self._eaten.add(vk)
            return True
        return False
