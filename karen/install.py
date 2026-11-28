"""시작 프로그램 등록: Windows에 로그인하면 Karen(트레이 + 캐런 창)이 콘솔 없이 켜짐.

    python -m karen.install           # 등록
    python -m karen.install --remove  # 해제
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from .config import ROOT

STARTUP = Path(os.environ["APPDATA"]) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
LNK = STARTUP / "Karen.lnk"


def install() -> Path:
    import win32com.client

    from .tray import save_ico

    ico = save_ico()
    lnk = win32com.client.Dispatch("WScript.Shell").CreateShortcut(str(LNK))
    pfn = _package_family()
    if pfn:  # MSIX 패키지로 켜야 작업 관리자·알림 영역 설정에 파이썬 대신 'Karen'과 캐런 아이콘이 보임
        lnk.TargetPath = str(Path(os.environ["WINDIR"]) / "explorer.exe")
        lnk.Arguments = f"shell:AppsFolder\\{pfn}!Karen"
    else:
        lnk.TargetPath = str(Path(sys.executable).with_name("pythonw.exe"))  # 콘솔 창 없이 실행
        lnk.Arguments = f'"{ROOT / "Karen.pyw"}"'
    lnk.WorkingDirectory = str(ROOT)
    lnk.IconLocation = str(ico)
    lnk.Description = "Karen 음성 비서"
    lnk.Save()
    return LNK


def _package_family() -> str:
    """packaging/msix/build.ps1 로 깐 KarenAssistant 패키지의 PackageFamilyName (없으면 "")."""
    import subprocess

    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "(Get-AppxPackage KarenAssistant).PackageFamilyName"],
            capture_output=True, text=True, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
        return out.stdout.strip()
    except Exception:
        return ""


def remove() -> bool:
    if LNK.exists():
        LNK.unlink()
        return True
    return False


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    if "--remove" in sys.argv:
        print("시작 프로그램에서 뺐어요." if remove() else "등록돼 있지 않아요.")
    else:
        print(f"시작 프로그램에 등록했어요: {install()}")
