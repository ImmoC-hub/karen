"""Win32 창 조작 (ctypes). 캐런 창은 포커스를 뺏지 않는 도구 창이라 확장 스타일을 직접 만진다."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt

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


def setup_toolwindow(hwnd: int, noactivate: bool = False, bare: bool = False) -> None:
    """작업 표시줄에 안 뜨는 도구 창으로 만들고(선택: 포커스도 안 뺏게), Windows 11 둥근 모서리를 켠다."""
    ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    ex |= WS_EX_TOOLWINDOW | (WS_EX_NOACTIVATE if noactivate else 0)
    user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex & ~WS_EX_APPWINDOW)
    try:
        dwm = ctypes.windll.dwmapi
        pref = ctypes.c_int(1 if bare else 2)  # bare: 창 자체는 안 둥글게 (모양은 직접 그림)
        dwm.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), 4)
        if bare:  # 윈도우가 그리는 테두리 없애기
            none = ctypes.c_uint(0xFFFFFFFE)
            dwm.DwmSetWindowAttribute(hwnd, 34, ctypes.byref(none), 4)
    except Exception:
        pass
