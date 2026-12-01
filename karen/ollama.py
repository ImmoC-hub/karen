"""Ollama 같이 켜기·미리 데우기.

- ensure(): 꺼져 있으면 `ollama serve`를 창 없이 켠다. 이미 켜져 있으면(트레이 앱 등) 그대로 쓴다.
  캐런이 켠 것만 작업(Job) 객체에 묶어 두어, 캐런이 어떻게 끝나든(강제 종료 포함) 같이 꺼진다.
- Warmer: 불렀을 때 모델과 1단계 프롬프트를 미리 읽혀 둔다. 진짜 요청이 오면 바로 끊고 비켜 준다.
"""
from __future__ import annotations

import http.client
import json
import os
import select
import shutil
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

# 빠지면 내장 GPU를 버리고 CPU로 돌거나 메모리를 더 씀. 사용자 환경변수가 있으면 그 값이 먼저
ENV = {"OLLAMA_IGPU_ENABLE": "1", "OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0",
       "OLLAMA_MAX_LOADED_MODELS": "1"}
_lock = threading.Lock()
_proc: subprocess.Popen | None = None
_job = None


def _addr(url: str) -> tuple[str, int]:
    u = urlparse(url)
    return u.hostname or "localhost", u.port or 11434


def alive(url: str, timeout: float = 1.0) -> bool:
    try:
        c = http.client.HTTPConnection(*_addr(url), timeout=timeout)
        try:
            c.request("GET", "/api/version")
            return c.getresponse().status == 200
        finally:
            c.close()
    except (OSError, http.client.HTTPException):
        return False


def _exe() -> str | None:
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(p) if p.exists() else shutil.which("ollama")


def _user_env() -> dict[str, str]:
    """레지스트리의 사용자 환경변수 중 OLLAMA_* (캐런이 오래된 환경으로 켜졌어도 최신 값)."""
    out: dict[str, str] = {}
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as k:
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, val, _ = winreg.EnumValue(k, i)
                if name.upper().startswith("OLLAMA_"):
                    out[name.upper()] = str(val)
    except OSError:
        pass
    return out


def build_env(url: str) -> dict[str, str]:
    host, port = _addr(url)
    return {**ENV, **os.environ, **_user_env(), "OLLAMA_HOST": f"127.0.0.1:{port}" if host == "localhost" else f"{host}:{port}"}


def _bind_to_me(proc: subprocess.Popen) -> None:
    """캐런이 끝나면 윈도우가 이 프로세스(와 자식 llama-server)도 끝내게 함."""
    global _job
    import win32job

    if _job is None:
        _job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation, info)
    win32job.AssignProcessToJobObject(_job, int(proc._handle))


def _tray_starting() -> bool:
    """Ollama 트레이 앱이 떠 있음 = 곧 서버를 켤 것 (로그인 직후 캐런과 같이 시작되는 경우)."""
    try:
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq ollama app.exe", "/NH"], capture_output=True, timeout=10,
                             creationflags=0x08000000).stdout
        return b"ollama app.exe" in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def ensure(url: str, wait: float = 20.0) -> bool:
    """서버가 켜져 있게 함. 켜졌으면 True. 다른 컴퓨터의 서버는 건드리지 않음."""
    global _proc
    if alive(url):
        return True
    if _addr(url)[0] not in ("localhost", "127.0.0.1"):
        return False
    with _lock:
        if alive(url):
            return True
        if _tray_starting():  # 둘이 동시에 켜지 않게 잠깐 기다림
            end = time.time() + 10
            while time.time() < end:
                if alive(url):
                    return True
                time.sleep(0.5)
        if _proc is None or _proc.poll() is not None:
            exe = _exe()
            if exe is None:
                return False
            try:
                _proc = subprocess.Popen([exe, "serve"], env=build_env(url), stdin=subprocess.DEVNULL,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=0x08000000)
            except OSError:
                return False
            try:
                _bind_to_me(_proc)
            except Exception as e:  # 묶지 못하면 남아서 돌 수 있으니 stop()에서라도 끔
                print(f"(Ollama를 캐런에 묶지 못했어요: {e})", flush=True)
        end = time.time() + wait
        while time.time() < end and _proc.poll() is None:
            if alive(url):
                return True
            time.sleep(0.3)
        return alive(url)


def stop() -> None:
    """캐런이 켠 Ollama만 끔 (자식 llama-server까지)."""
    global _proc, _job
    if _job is not None:
        _job.Close()
        _job = None
    if _proc is not None and _proc.poll() is None:
        subprocess.run(["taskkill", "/PID", str(_proc.pid), "/T", "/F"], capture_output=True, creationflags=0x08000000)
    _proc = None


class Warmer:
    """한 번에 하나만. payload()를 /api/chat 에 보내 두고, cancel()이면 연결을 끊어 Ollama가 멈추게 함."""

    def __init__(self, url: str, payload, fresh: float = 240.0):
        self.url, self.payload, self.fresh = url, payload, fresh
        self.last = 0.0  # 마지막으로 모델을 쓴 때 (최근이면 이미 따뜻함)
        self._lock = threading.Lock()
        self._gen = 0
        self._running = False

    def start(self) -> bool:
        with self._lock:
            if self._running or time.time() - self.last < self.fresh:
                return False
            self._running = True
            self._gen += 1
            gen = self._gen
        threading.Thread(target=self._run, args=(gen,), daemon=True).start()
        return True

    def _run(self, gen: int) -> None:
        conn = None
        try:
            if not ensure(self.url):
                return
            body = json.dumps(self.payload())
            conn = http.client.HTTPConnection(*_addr(self.url), timeout=120)
            conn.connect()
            if gen != self._gen:  # 준비하는 사이 진짜 요청이 옴
                return
            conn.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
            end = time.time() + 120
            while not select.select([conn.sock], [], [], 0.05)[0]:  # 답을 기다리며 끊으라는 말이 있는지 봄
                if gen != self._gen or time.time() > end:
                    return  # finally에서 연결을 닫음 → Ollama가 멈춤
            if conn.getresponse().status == 200:
                self.last = time.time()
        except (OSError, http.client.HTTPException, AttributeError, ValueError):
            pass  # 끊겼거나 못 데움 → 진짜 요청이 알아서 함
        finally:
            if conn is not None:
                conn.close()
            with self._lock:
                self._running = False

    def cancel(self, wait: float = 0.5) -> None:
        """데우는 중이면 끊고, 연결이 닫힐 때까지 잠깐 기다림."""
        with self._lock:
            self._gen += 1
        end = time.time() + wait
        while self._running and time.time() < end:
            time.sleep(0.01)

    def used(self) -> None:
        self.last = time.time()
