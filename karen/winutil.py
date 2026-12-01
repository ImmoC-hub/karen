"""Windows 창 찾기 유틸 (ctypes, 추가 설치 없음)."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import json
import threading
import time
import uuid
from dataclasses import dataclass

from .config import ROOT

# Windows 가 아니면(CK 서버에서 벤치만 돌릴 때) 불러오기만 되게 None. 실제 창 기능은 Windows 에서만 씀
user32 = ctypes.windll.user32 if hasattr(ctypes, "windll") else None
kernel32 = ctypes.windll.kernel32 if hasattr(ctypes, "windll") else None

BROWSERS = ("chrome.exe", "msedge.exe", "whale.exe", "firefox.exe", "brave.exe", "opera.exe")
LECTURE_HINTS = ("panopto", "파놉토", "사이버캠퍼스", "dcs-learning", "강의", "lecture")


def idle_seconds() -> float:
    """키보드·마우스를 마지막으로 쓴 뒤 지난 시간(초)."""
    import ctypes

    class LASTINPUT(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

    info = LASTINPUT(ctypes.sizeof(LASTINPUT), 0)
    if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return 0.0
    return ((ctypes.windll.kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000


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
_VK_RIGHT, _VK_F4 = 0x27, 0x73


def _hotkey(*vks: int) -> None:
    """키 조합을 눌렀다 뗀다(SendInput). 예: Ctrl+Win+D."""
    def ev(vk: int, up: bool) -> None:
        flags = 0x0002 if up else 0  # KEYEVENTF_KEYUP
        if vk in (_VK_LEFT, _VK_RIGHT):
            flags |= 0x0001  # KEYEVENTF_EXTENDEDKEY (화살표)
        user32.keybd_event(vk, 0, flags, 0)

    for vk in vks:
        ev(vk, False)
    for vk in reversed(vks):
        ev(vk, True)


DESKTOPS = ROOT / "data" / "desktops.json"  # 캐런이 만들고 아직 안 닫은 데스크톱 (강제 종료돼도 다음에 켤 때 닫게)
_desk_lock = threading.RLock()  # 시청과 캡처가 동시에 전환하지 않게


def desktops() -> tuple[list[str], str]:
    """(가상 데스크톱 ID들 왼쪽부터, 지금 데스크톱 ID)."""
    import winreg

    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\VirtualDesktops") as k:
        ids = winreg.QueryValueEx(k, "VirtualDesktopIDs")[0]
        cur = winreg.QueryValueEx(k, "CurrentVirtualDesktop")[0]
    return [str(uuid.UUID(bytes_le=ids[i:i + 16])) for i in range(0, len(ids), 16)], str(uuid.UUID(bytes_le=cur))


def _saved() -> list[str]:
    try:
        return list(json.loads(DESKTOPS.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return []


def _save(ids: list[str]) -> None:
    try:
        DESKTOPS.parent.mkdir(parents=True, exist_ok=True)
        DESKTOPS.write_text(json.dumps(ids), encoding="utf-8")
    except OSError:
        pass


def _wait(cond, sec: float) -> bool:
    end = time.time() + sec
    while not cond():
        if time.time() > end:
            return False
        time.sleep(0.05)
    return True


def new_desktop() -> tuple[str | None, str | None]:
    """새 가상 데스크톱을 만들고 그리로 넘어간다(Ctrl+Win+D). 이 뒤에 켜는 창은 그 데스크톱에 뜬다.
    (새 데스크톱 ID, 원래 있던 데스크톱 ID)를 돌려줌."""
    with _desk_lock:
        try:
            before, home = desktops()
        except OSError:
            before, home = None, None
        _hotkey(_VK_CONTROL, _VK_LWIN, _VK_D)
        time.sleep(1.2)  # 전환 애니메이션
        if before is None:
            return None, None
        _wait(lambda: len(desktops()[0]) > len(before), 1.0)
        new = [d for d in desktops()[0] if d not in before]
        if len(new) != 1:
            return None, home
        _save([*_saved(), new[0]])
        return new[0], home


def go_desktop(target: str | None) -> bool:
    """그 데스크톱으로 한 칸씩 이동. ID를 모르면 예전처럼 한 칸 왼쪽."""
    with _desk_lock:
        if target is None:
            _hotkey(_VK_CONTROL, _VK_LWIN, _VK_LEFT)
            time.sleep(0.8)
            return False
        for _ in range(20):
            ids, cur = desktops()
            if cur == target:
                return True
            if target not in ids or cur not in ids:
                return False
            _hotkey(_VK_CONTROL, _VK_LWIN, _VK_RIGHT if ids.index(target) > ids.index(cur) else _VK_LEFT)
            if not _wait(lambda: desktops()[1] != cur, 1.5):
                return False
            time.sleep(0.3)  # 전환 애니메이션
        return False


def windows_on(desktop: str) -> list[str] | None:
    """그 데스크톱에 있는 창 제목들. 알 수 없으면 None."""
    import pythoncom

    class GUID(ctypes.Structure):
        _fields_ = [("b", ctypes.c_ubyte * 16)]

    def guid(s: str) -> GUID:
        return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)

    pythoncom.CoInitialize()
    p = ctypes.c_void_p()
    try:
        if ctypes.windll.ole32.CoCreateInstance(  # IVirtualDesktopManager (공개 API)
                ctypes.byref(guid("aa509086-5ca9-4c25-8f95-589d3c07b48a")), None, 1 | 4,
                ctypes.byref(guid("a5cd92ff-29be-454c-8d04-d82879fb3f1b")), ctypes.byref(p)):
            return None
        vt = ctypes.cast(ctypes.cast(p, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
        desk_id = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, wt.HWND, ctypes.POINTER(GUID))(vt[4])
        out: list[str] = []
        PROC = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)

        def cb(hwnd, _):
            g = GUID()
            if user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0 \
                    and desk_id(p, hwnd, ctypes.byref(g)) == 0 and str(uuid.UUID(bytes_le=bytes(g.b))) == desktop:
                out.append(_info(hwnd).title)
            return True

        user32.EnumWindows(PROC(cb), 0)
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vt[2])(p)  # Release
        return out
    finally:
        pythoncom.CoUninitialize()


def close_desktop(target: str | None, wait: float = 5.0) -> str | None:
    """캐런이 만든 데스크톱을 닫고 사용자가 있던 데스크톱으로 돌아온다(Ctrl+Win+F4). 닫았으면 None, 아니면 이유.
    다른 창이 있으면(사용자가 쓰는 중) 닫지 않고, 정말 그 데스크톱에 와 있을 때만 닫기 키를 보낸다."""
    if target is None or target not in _saved():  # 캐런이 만든 것만
        return None
    with _desk_lock:
        try:
            ids, home = desktops()
            if target not in ids:  # 사용자가 이미 닫음
                _save([d for d in _saved() if d != target])
                return None
            if len(ids) < 2:
                return "데스크톱이 하나뿐이야"
            left: list[str] | None = None

            def empty() -> bool:  # 크롬이 닫히는 데 시간이 걸림
                nonlocal left
                left = windows_on(target)
                return left == []

            if not _wait(empty, wait):
                return "다른 창이 있어서 남겨 뒀어" if left else "창이 있는지 확인할 수 없어"
            if not go_desktop(target) or desktops()[1] != target:
                return "그 데스크톱으로 못 갔어"
            _hotkey(_VK_CONTROL, _VK_LWIN, _VK_F4)
            if not _wait(lambda: target not in desktops()[0], 2.5):
                go_desktop(home)
                return "닫기가 안 먹혔어"
            _save([d for d in _saved() if d != target])
            time.sleep(0.3)
            if home != target:
                go_desktop(home)
            return None
        except OSError as e:
            return f"{type(e).__name__}: {e}"


def close_leftover_desktops() -> None:
    """지난번에 강제 종료돼 남은 캐런 데스크톱 정리 (켤 때 한 번)."""
    try:
        ids, _ = desktops()
    except OSError:
        return
    _save([d for d in _saved() if d in ids])  # 이미 없는 것은 잊음
    for d in _saved():
        close_desktop(d, wait=0.5)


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
