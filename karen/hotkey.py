"""코파일럿 키 전역 단축키.

이 노트북(갤럭시북)의 코파일럿 키 = Win + 왼쪽Shift + F23 동시 입력.
저수준 키보드 후킹으로 F23을 가로채고(Windows 검색이 안 열리게),
Win 키가 '단독으로 눌렸다 떼어진 것'으로 보이지 않도록 빈 키(0xE8)를 끼워 넣는다 (시작 메뉴 방지).
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import threading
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


class CopilotKey:
    """코파일럿 키를 누를 때마다 on_press() 를 (별도 스레드에서) 호출."""

    def __init__(self, on_press: Callable[[], None], vk: int = VK_F23):
        self.on_press = on_press
        self.vk = vk
        self._down = False
        self._proc = _PROC(self._cb)  # GC 방지용 참조 유지
        self._tid = 0
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _cb(self, n, w, l):
        if n == 0:
            k = ctypes.cast(l, ctypes.POINTER(_KBD)).contents
            if k.vkCode == self.vk and not (k.flags & LLKHF_INJECTED):
                if w in (WM_KEYDOWN, WM_SYSKEYDOWN):
                    if not self._down:  # 키 반복 입력 무시
                        self._down = True
                        user32.keybd_event(VK_MASK, 0, 0, 0)  # Win 단독 입력으로 안 보이게
                        user32.keybd_event(VK_MASK, 0, 2, 0)
                        threading.Thread(target=self.on_press, daemon=True).start()
                else:
                    self._down = False
                return 1  # F23 삼킴 → Windows 검색/코파일럿 안 열림
        return user32.CallNextHookEx(None, n, w, l)

    def _loop(self):
        self._tid = kernel32.GetCurrentThreadId()
        hook = user32.SetWindowsHookExW(13, self._proc, kernel32.GetModuleHandleW(None), 0)
        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        user32.UnhookWindowsHookEx(hook)

    def start(self) -> "CopilotKey":
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._tid:
            user32.PostThreadMessageW(self._tid, 0x0012, 0, 0)  # WM_QUIT
