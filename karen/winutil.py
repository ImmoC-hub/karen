"""Windows 창 찾기 유틸 (ctypes, 추가 설치 없음)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
from dataclasses import dataclass

# Windows 가 아니면(CK 서버에서 벤치만 돌릴 때) 불러오기만 되게 None. 실제 창 기능은 Windows 에서만 씀
user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
kernel32 = ctypes.windll.kernel32 if hasattr(ctypes, "windll") else None

BROWSERS = ("chrome.exe", "msedge.exe", "whale.exe", "firefox.exe", "brave.exe", "opera.exe")
LECTURE_HINTS = ("panopto", "파놉토", "사이버캠퍼스", "dcs-learning", "강의", "lecture")


def dpi_aware() -> None:
    """화면 배율(125% 등)에서도 창 좌표와 캡처 픽셀이 일치하도록."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


@dataclass
class Win:
    hwnd: int
    title: str
    exe: str
    rect: tuple[int, int, int, int]  # left, top, width, height

    @property
    def is_browser(self) -> bool:
        return self.exe.lower() in BROWSERS


def _exe(hwnd: int) -> str:
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    h = kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(520)
        n = wt.DWORD(520)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(h)


def _rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wt.RECT()
    # DWMWA_EXTENDED_FRAME_BOUNDS: 그림자 빼고 실제 보이는 창 경계
    if ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(r), ctypes.sizeof(r)) != 0:
        user32.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _info(hwnd: int) -> Win:
    n = user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    user32.GetWindowTextW(hwnd, buf, n + 1)
    return Win(hwnd, buf.value, _exe(hwnd), _rect(hwnd))


def windows() -> list[Win]:
    """보이는 최상위 창들, 앞에 있는 순서(Z-order)대로."""
    out: list[Win] = []
    PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd) and not user32.IsIconic(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            w = _info(hwnd)
            if w.rect[2] > 200 and w.rect[3] > 150:
                out.append(w)
        return True

    user32.EnumWindows(PROC(cb), 0)
    return out


_VK_CONTROL, _VK_LWIN, _VK_D, _VK_LEFT = 0x11, 0x5B, 0x44, 0x25


def _hotkey(*vks: int) -> None:
    """키 조합을 눌렀다 뗀다(SendInput). 예: Ctrl+Win+D."""
    def ev(vk: int, up: bool) -> None:
        flags = 0x0002 if up else 0  # KEYEVENTF_KEYUP
        if vk in (_VK_LEFT,):
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY (화살표)
        user32.keybd_event(vk, 0, flags, 0)

    for vk in vks:
        ev(vk, False)
    for vk in reversed(vks):
        ev(vk, True)


def new_desktop() -> None:
    """새 가상 데스크톱을 만들고 그리로 넘어간다(Ctrl+Win+D). 이 뒤에 켜는 창은 그 데스크톱에 뜬다."""
    import time

    _hotkey(_VK_CONTROL, _VK_LWIN, _VK_D)
    time.sleep(1.2)  # 전환 애니메이션


def previous_desktop() -> None:
    """한 칸 왼쪽 데스크톱(원래 쓰던 곳)으로 돌아온다(Ctrl+Win+←)."""
    import time

    _hotkey(_VK_CONTROL, _VK_LWIN, _VK_LEFT)
    time.sleep(0.8)


def foreground() -> Win | None:
    h = user32.GetForegroundWindow()
    return _info(h) if h else None


def find_lecture_window() -> Win | None:
    """강의 창 고르기: ①제목에 Panopto/강의 등이 있는 브라우저 창 ②앞에 있는 브라우저 창 ③가장 최근 브라우저 창."""
    wins = [w for w in windows() if w.is_browser]
    for w in wins:
        if any(h in w.title.lower() for h in LECTURE_HINTS):
            return w
    fg = foreground()
    if fg and fg.is_browser:
        return fg
    return wins[0] if wins else None
