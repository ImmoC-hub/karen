"""코파일럿 키 런처: 캐런이 꺼져 있을 때 코파일럿 키를 누르면 캐런을 켠다.

캐런과 따로 도는 작은 프로세스 (KarenLauncher.pyw, 시작프로그램에 등록).
캐런이 떠 있으면(캐런의 단일 실행 뮤텍스가 있으면) 키를 그대로 넘겨 캐런이 처리하고,
없으면 키를 삼키고(Windows 검색·시작 메뉴 안 뜨게) Karen.pyw를 띄운다.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import subprocess
import sys
import threading
import time
from pathlib import Path

from .hotkey import VK_F23, VK_MASK, _Hook, kernel32, user32

ROOT = Path(__file__).resolve().parent.parent
KAREN_MUTEX = "Local\\KarenVoiceAssistantGUI"  # main.gui_main 이 만드는 이름
LAUNCHER_MUTEX = "Local\\KarenCopilotLauncher"
SYNCHRONIZE = 0x00100000
RELAUNCH_SEC = 30  # 띄운 뒤 캐런이 뮤텍스를 만들기 전까지 또 누르면 두 번 띄우지 않게
DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP = 0x8, 0x200

kernel32.OpenMutexW.restype = wt.HANDLE
kernel32.OpenMutexW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def karen_running() -> bool:
    h = kernel32.OpenMutexW(SYNCHRONIZE, False, KAREN_MUTEX)
    if h:
        kernel32.CloseHandle(h)
        return True
    return False


def launch_karen() -> None:
    exe = Path(sys.executable).with_name("pythonw.exe")
    subprocess.Popen([str(exe if exe.exists() else sys.executable), str(ROOT / "Karen.pyw")], cwd=ROOT,
                     creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP, close_fds=True)
    import winsound

    winsound.Beep(392, 90)  # 켜는 중이라는 신호 (캐런은 모델을 불러오느라 몇 초 걸림)
    winsound.Beep(523, 140)


class Launcher(_Hook):
    def __init__(self) -> None:
        super().__init__()
        self._eating = False  # 누름을 삼켰으면 뗌도 삼킴
        self._launched = -RELAUNCH_SEC

    def _key(self, vk: int, down: bool, w: int) -> bool:
        if vk != VK_F23:
            return False
        if not down:
            eaten, self._eating = self._eating, False
            return eaten
        if self._eating:  # 키 반복
            return True
        if karen_running():
            return False  # 캐런이 직접 처리
        self._eating = True
        user32.keybd_event(VK_MASK, 0, 0, 0)  # Win 단독 입력으로 안 보이게 (시작 메뉴 방지)
        user32.keybd_event(VK_MASK, 0, 2, 0)
        now = time.monotonic()
        if now - self._launched > RELAUNCH_SEC:
            self._launched = now
            threading.Thread(target=launch_karen, daemon=True).start()  # 후킹 콜백은 빨리 돌려줘야 함
        return True


def main() -> None:
    _mutex = kernel32.CreateMutexW(None, False, LAUNCHER_MUTEX)  # noqa: F841
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS → 이미 하나 돌고 있음
        return
    hook = Launcher().start()
    hook._thread.join()


if __name__ == "__main__":
    main()
