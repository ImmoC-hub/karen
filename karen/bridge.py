"""클로드(MCP 서버)가 켜져 있는 캐런에게 일을 시키는 통로.

Windows 이름 있는 파이프. 이 컴퓨터의 내 Windows 계정만 열 수 있고 네트워크로는 못 들어온다.
요청 {"op": "ping" | "run", "tool": ..., "args": {...}} 한 덩이 → 답 {"ok": bool, "text": ...} 한 덩이.
- 내 말이 먼저: 듣거나 처리하는 중이면 최대 QUEUE_WAIT초 기다리고, 확인 창을 띄운 동안 내가 말하면 그 확인은 '아니오'로 닫힌다.
- 큰일(CONFIRM)은 캐런 창에서 확인. CONFIRM_WAIT초 동안 답이 없으면 안 한다. 말하지 않고 글자로만 보인다.
"""
from __future__ import annotations

import json
import threading
import time
import traceback
from typing import Any, Callable

from . import history, registry
from .registry import ToolResult
from .router import Call

QUEUE_WAIT = 120
CONFIRM_WAIT = 60
REPLY_WAIT = 200  # 이만큼(초) 지나도 안 끝나면 '하는 중'이라고 먼저 답함 (일은 계속)
MAX_MSG = 64 * 1024

DIRECT = {"lms_check", "add_todo", "add_event", "complete_todo", "undo_organize"}  # 바로 함
CONFIRM = {"update_todo", "delete_todo", "organize_files", "lms_download", "start_watch_lecture", "capture_lecture_week",
           "run_skill"}  # 캐런 창에서 확인
LABEL = {"update_todo": "할 일·일정 고치기", "delete_todo": "할 일·일정 지우기", "organize_files": "다운로드 정리", "lms_download": "사캠 자료 받기",
         "start_watch_lecture": "강의 시청", "capture_lecture_week": "강의 캡처", "run_skill": "스킬 실행", "lms_check": "사캠 확인",
         "add_todo": "할 일 추가", "add_event": "일정 추가", "complete_todo": "할 일 완료", "undo_organize": "정리 되돌리기"}

lock = threading.RLock()  # 내 명령과 클로드의 명령이 겹치지 않게
_yield = threading.Event()  # 내가 말했음 → 떠 있는 클로드 확인 창은 닫음
_users = 0  # 처리 중이거나 차례를 기다리는 내 명령 수
_users_lock = threading.Lock()


class user_turn:
    """내 명령을 처리하는 동안 (with user_turn(): ...)."""

    def __enter__(self):
        global _users
        with _users_lock:
            _users += 1
            _yield.set()
        lock.acquire()

    def __exit__(self, *a):
        global _users
        lock.release()
        with _users_lock:
            _users -= 1
            if not _users:
                _yield.clear()


def validate(name: str, args: Any) -> str | None:
    """시킬 수 있는 일인지. 문제가 있으면 이유."""
    if name not in DIRECT | CONFIRM or not registry.has(name):
        return f"시킬 수 없는 일: {name}"
    if not isinstance(args, dict):
        return "args는 객체여야 함"
    t = registry.get(name)
    bad = set(args) - set(t.parameters)
    if bad:
        return f"없는 인자: {', '.join(sorted(bad))}"
    missing = [k for k in t.required if args.get(k) in (None, "")]
    if missing:
        return f"빠진 인자: {', '.join(missing)}"
    types = {"string": str, "integer": int, "boolean": bool}
    for k, v in args.items():
        spec = t.parameters[k]
        want = types.get(spec.get("type"))
        if want and (not isinstance(v, want) or (want is int and isinstance(v, bool))):
            return f"{k}는 {spec['type']}여야 함"
        if spec.get("enum") and v not in spec["enum"]:
            return f"{k}는 {', '.join(spec['enum'])} 중 하나"
        if isinstance(v, str) and len(v) > 1000:
            return f"{k}가 너무 김"
    return None


def _show_args(args: dict) -> str:
    return ", ".join(f"{k}: {v}" for k, v in args.items() if v not in (None, "", False))


class Executor:
    """클로드가 시킨 일을 한다. confirm(질문, 제한 시간, 취소 신호) → True / False / None(답 없음), show(글): 창에 글자로만."""

    def __init__(self, confirm: Callable, show: Callable[[str], None], idle: Callable[[], bool]):
        self.confirm, self.show, self.idle = confirm, show, idle

    def _turn(self) -> bool:
        """내 말이 없을 때까지 기다렸다가 lock을 잡음."""
        end = time.time() + QUEUE_WAIT
        while time.time() < end:
            if self.idle() and not _users and lock.acquire(timeout=0.2):
                if not _users:
                    return True
                lock.release()
            time.sleep(0.1)
        return False

    def _ask(self, question: str) -> str | None:
        """허락받았으면 None, 아니면 클로드에게 할 말."""
        got = self.confirm(question, CONFIRM_WAIT, _yield)
        if got:
            return None
        if got is None:
            why = "사용자가 다른 말을 해서 안 했음. 다시 시키려면 사용자에게 먼저 물어볼 것" if _yield.is_set() else \
                f"{CONFIRM_WAIT}초 동안 확인 답이 없어서 안 했음"
            return why
        return "사용자가 거절해서 안 했음. 다시 시도하지 말 것"

    @staticmethod
    def _call(tool, args: dict, **extra) -> ToolResult:
        try:
            return tool.fn(**args, **extra)
        except Exception as e:
            traceback.print_exc()
            return ToolResult(f"하다가 문제가 생겼어. ({type(e).__name__}: {e})", ok=False, exc=e)

    def _do(self, name: str, args: dict, ask: bool) -> tuple[bool, str]:
        t0 = time.time()
        tool = registry.get(name)
        if ask:
            text = f"{LABEL.get(name, name)}" + (f" ({_show_args(args)})" if _show_args(args) else "")
            if tool.confirm:
                pre = self._call(tool, args, dry_run=True)
                if not pre.ok or not pre.changed or pre.ask:  # 할 게 없거나 '어느 거?'
                    return pre.ok and not pre.ask, pre.text
                text += "\n" + pre.text
            no = self._ask(f"클로드가 시킨 일이야: {text}\n이대로 할까?")
            if no:
                history.record(name, args, True, f"안 함: {no}", time.time() - t0, by="claude")
                return False, no
        res = self._call(tool, args)
        text = res.text if isinstance(res.text, str) else str(res.text)
        history.record(name, args, res.ok, text, time.time() - t0, by="claude")
        self.show(f"클로드가 시킨 일 · {LABEL.get(name, name)}: {text}")
        return res.ok and not res.ask, text

    def _skill(self, name: str) -> tuple[bool, str]:
        from . import skills

        sk = skills.find(name)
        if sk is None:
            return False, f"'{name}' 스킬은 없음"
        if errs := skills.validate_steps(sk.steps):
            return False, "스킬이 깨져 있음: " + " ".join(errs)
        steps = "\n".join(f"{i}. {LABEL.get(s.name, s.name)} {_show_args(s.args)}" for i, s in enumerate(sk.steps, 1))
        no = self._ask(f"클로드가 시킨 일이야: '{sk.name}' 스킬\n{steps}\n이대로 할까?")
        if no:
            history.record("run_skill", {"name": name}, True, f"안 함: {no}", 0, by="claude")
            return False, no
        ok, out = True, []
        for s in sk.steps:  # 파일을 옮기거나 지우는 단계는 미리보기로 한 번 더 (자료 받기는 위에서 확인함)
            good, text = self._do(s.name, dict(s.args), registry.get(s.name).confirm and s.name != "lms_download")
            ok &= good
            out.append(f"{LABEL.get(s.name, s.name)}: {text}")
        return ok, "\n".join(out)

    def run(self, name: str, args: dict) -> dict:
        bad = validate(name, args)
        if bad:
            return {"ok": False, "text": bad}
        if not self._turn():
            return {"ok": False, "text": "캐런이 다른 일을 하는 중이라 못 했음. 잠시 뒤 다시 시킬 것"}
        try:
            ok, text = self._skill(args["name"]) if name == "run_skill" else self._do(name, args, name in CONFIRM)
            return {"ok": ok, "text": text}
        finally:
            lock.release()

    def handle(self, msg: Any) -> dict:
        if not isinstance(msg, dict):
            return {"ok": False, "text": "잘못된 요청"}
        if msg.get("op") == "ping":
            from .tools import status

            return {"ok": True, "text": "\n".join(status.lines())}
        if msg.get("op") != "run":
            return {"ok": False, "text": "잘못된 요청"}
        box: dict = {}

        def work() -> None:
            try:
                box["r"] = self.run(str(msg.get("tool")), msg.get("args") or {})
            except Exception as e:
                traceback.print_exc()
                box["r"] = {"ok": False, "text": f"{type(e).__name__}: {e}"}

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(REPLY_WAIT)
        return box.get("r") or {"ok": True, "text": "아직 하는 중 (오래 걸림). get_status와 get_history로 확인할 것"}


# ---- 파이프 ----
def _sid() -> str:
    import win32api
    import win32con
    import win32security

    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    return win32security.ConvertSidToStringSid(win32security.GetTokenInformation(tok, win32security.TokenUser)[0])


def pipe_name() -> str:
    return rf"\\.\pipe\karen-{_sid()}"


def _security():
    import win32security

    sa = win32security.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        f"D:P(A;;GA;;;{_sid()})", win32security.SDDL_REVISION_1)  # 내 계정만
    return sa


def _read(h) -> bytes:
    import win32file

    out = b""
    while True:
        hr, data = win32file.ReadFile(h, 8192)
        out += data
        if len(out) > MAX_MSG:
            raise ValueError("요청이 너무 큼")
        if hr == 0:  # 0이 아니면 ERROR_MORE_DATA
            return out


def serve(handle: Callable[[Any], dict], name: str | None = None) -> threading.Thread:
    import pywintypes
    import win32file
    import win32pipe

    name = name or pipe_name()
    REJECT_REMOTE, FIRST = 0x8, 0x80000

    def create(first: bool):
        return win32pipe.CreateNamedPipe(
            name, win32pipe.PIPE_ACCESS_DUPLEX | (FIRST if first else 0),
            win32pipe.PIPE_TYPE_MESSAGE | win32pipe.PIPE_READMODE_MESSAGE | win32pipe.PIPE_WAIT | REJECT_REMOTE,
            8, MAX_MSG, MAX_MSG, 0, _security())

    def client(h) -> None:
        try:
            try:
                res = handle(json.loads(_read(h).decode("utf-8")))
            except ValueError as e:
                res = {"ok": False, "text": f"잘못된 요청: {e}"}
            win32file.WriteFile(h, json.dumps(res, ensure_ascii=False).encode("utf-8"))
            win32file.FlushFileBuffers(h)
        except pywintypes.error:
            pass  # 저쪽이 먼저 끊음
        finally:
            try:
                win32pipe.DisconnectNamedPipe(h)
            except pywintypes.error:
                pass
            win32file.CloseHandle(h)

    first = create(True)  # 같은 이름을 다른 프로그램이 먼저 만들어 뒀으면 여기서 실패

    def accept() -> None:
        h = first
        while True:
            try:
                win32pipe.ConnectNamedPipe(h, None)
            except pywintypes.error as e:
                if e.winerror != 535:  # ERROR_PIPE_CONNECTED는 정상
                    win32file.CloseHandle(h)
                    h = None
            got = h
            while True:  # 다음 통로를 먼저 만들어 둠 (통로가 하나도 없는 순간이 생기면 '꺼짐'으로 보임)
                try:
                    h = create(False)
                    break
                except pywintypes.error:
                    if got is not None:  # 동시에 8개까지 → 이번 것부터 처리
                        threading.Thread(target=client, args=(got,), daemon=True).start()
                        got = None
                    time.sleep(0.1)
            if got is not None:
                threading.Thread(target=client, args=(got,), daemon=True).start()

    t = threading.Thread(target=accept, daemon=True)
    t.start()
    return t


def send(msg: dict, name: str | None = None) -> dict | None:
    """캐런에게 보내고 답을 받음. 캐런이 꺼져 있으면 None."""
    import pywintypes
    import win32file
    import win32pipe

    name = name or pipe_name()
    missing = 0
    for _ in range(50):
        try:
            h = win32file.CreateFile(name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None, win32file.OPEN_EXISTING, 0, None)
            break
        except pywintypes.error as e:
            if e.winerror == 231:  # 바쁨
                time.sleep(0.2)
                continue
            missing += 1
            if e.winerror != 2 or missing >= 4:
                return None
            time.sleep(0.1)
    else:
        return {"ok": False, "text": "캐런이 바쁨"}
    try:
        win32pipe.SetNamedPipeHandleState(h, win32pipe.PIPE_READMODE_MESSAGE, None, None)
        win32file.WriteFile(h, json.dumps(msg, ensure_ascii=False).encode("utf-8"))
        return json.loads(_read(h).decode("utf-8"))
    except (pywintypes.error, ValueError) as e:
        return {"ok": False, "text": f"캐런과 연결이 끊겼음 ({type(e).__name__}). 했는지 get_history로 확인할 것"}
    finally:
        win32file.CloseHandle(h)


def launch(wait: float = 90) -> bool:
    """캐런을 평소처럼 켜고 통로가 열릴 때까지 기다림. 환경변수는 내 계정의 것을 새로 읽음 (클로드가 준 것을 물려주지 않음)."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    import win32api
    import win32con
    import win32profile
    import win32security

    from .config import ROOT

    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY | win32con.TOKEN_DUPLICATE)
    env = {str(k): str(v) for k, v in win32profile.CreateEnvironmentBlock(tok, False).items() if k and not str(k).startswith("=")}
    exe = Path(sys.executable).with_name("pythonw.exe")
    kw: dict = dict(cwd=str(ROOT), env=env or dict(os.environ), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, close_fds=True)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:  # 클로드가 꺼져도 캐런은 남게
        subprocess.Popen([str(exe), str(ROOT / "Karen.pyw")], creationflags=flags | 0x01000000, **kw)
    except OSError:
        subprocess.Popen([str(exe), str(ROOT / "Karen.pyw")], creationflags=flags, **kw)
    end = time.time() + wait
    while time.time() < end:
        if send({"op": "ping"}) is not None:
            return True
        time.sleep(0.5)
    return False


__all__ = ["Call", "Executor", "launch", "send", "serve", "user_turn"]
