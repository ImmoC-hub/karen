from __future__ import annotations

import argparse
import json
import sys
import threading
import time
import traceback

from . import ask, bridge, claude_ask, convo, daily, errors, guard, history, io, ollama, registry, remind, skills, talklog, tools  # noqa: F401  (tools import = 도구 등록)
from .config import load_config
from .registry import ToolResult
from .router import Call, make_router


def _exec(tool, call, **extra) -> ToolResult:
    """도구 한 번 실행. 예외는 실패 결과(ok=False)로 바꿔서 다음 단계가 계속되게 한다."""
    try:
        return tool.fn(**call.args, **extra)
    except Exception as e:
        traceback.print_exc()
        return ToolResult(f"앗, 하다가 문제가 생겼어. ({type(e).__name__}: {e})", ok=False, exc=e)


def _done(call, res: ToolResult, t0: float) -> None:
    """결과를 작업 이력에 남기고 보여준다. 실패면 붉은 글씨(io.error)."""
    history.record(call.name, call.args, res.ok, res.text, time.time() - t0)
    convo.add("assistant", f"[{call.name} {'되물음' if res.ask else '완료' if res.ok else '실패'}] {res.text.splitlines()[0] if res.text else ''}")
    if isinstance(res.ask, ask.Question):
        if ask.push(res.ask, call):  # 앞에 되물은 게 있으면 그 답을 받은 뒤에 물음
            io.say(res.text)
    elif res.ok:
        io.say(res.text)
    else:
        io.error(res.text, res.exc)


def run_calls(calls) -> None:
    for call in calls:
        if not registry.has(call.name):
            io.error(f"(알 수 없는 도구: {call.name})")
            continue
        if call.name == "run_skill":  # 스킬은 단계들로 펼쳐서 실행
            sk = skills.find(call.args.get("name", ""))
            if sk is None:
                io.error(f"'{call.args.get('name')}' 스킬은 아직 없는데?")
                continue
            io.say(f"'{sk.name}' 시작할게. ⚡ {len(sk.steps)}단계")
            run_calls(sk.steps)  # 단계 안에 run_skill은 저장 단계에서 막혀 있어 무한반복 없음
            continue
        tool = registry.get(call.name)
        io.say(f"→ {call.name}({json.dumps(call.args, ensure_ascii=False)})")
        t0 = time.time()
        if tool.confirm:
            preview = _exec(tool, call, dry_run=True)
            if not preview.ok or not preview.changed:  # 실패했거나 할 일이 없음 → 여기서 끝
                _done(call, preview, t0)
                continue
            io.say(preview.text)
            if not io.confirm("이대로 할까?"):
                history.record(call.name, call.args, True, "취소", time.time() - t0)
                convo.add("assistant", f"[{call.name} 취소됨]")
                io.say("알았어, 그대로 둘게.")
                continue
            t0 = time.time()
        _done(call, _exec(tool, call), t0)


def answer(text: str) -> bool:
    """되물은 게 있고 이 말이 그 답이면 처리하고 True. 답이 아니면 되물은 건 잊고 False (새 명령)."""
    q = ask.current()
    if q is None:
        return False
    got = ask.answer(q, text)
    if got is None:
        ask.clear()
        return False
    if got == "cancel":
        ask.clear()
        convo.add("assistant", f"[{q.call.name} 취소됨]")
        io.say("알았어." if q.call.name == claude_ask.ASK else "알았어, 그대로 둘게.")
    elif got in ("range", "both"):
        head = "한 번에 하나만 골라 줘." if got == "both" else f"{len(q.options)}번까지밖에 없는데?"
        ask.replace(q)  # 기다리는 시간을 다시 셈
        io.say(head + "\n" + "\n".join(q.text.splitlines()[1:]))
    elif isinstance(got, list):
        ask.replace(q.again(got))
        io.say(ask.current().text)
    else:
        nxt = ask.done()
        if q.call.name == claude_ask.ASK:
            ask_claude(**q.call.args)
            return True
        run_calls([type(q.call)(q.call.name, {**q.call.args, **q.options[got]})])
        if nxt:
            io.say(nxt.text)
    return True


def handle(router, text: str) -> None:
    """한 말을 처리하고 대화 기록(talklog)에 한 줄 남긴다."""
    note: dict = {"heard": text}
    t0 = time.time()
    try:
        _handle(router, text, note)
    except Exception as e:
        note["error"] = f"{type(e).__name__}: {e}"[:200]
        raise
    finally:
        talklog.record(**note, secs=round(time.time() - t0, 1))


def _names(calls) -> list[dict]:
    return [{"tool": c.name, "args": c.args} for c in calls]


def _handle(router, text: str, note: dict) -> None:
    context = convo.context_text()  # 이번 말을 넣기 전의 최근 대화 (라우터 참고용)
    fixed = guard.fix_typos(text)
    if fixed != text:
        text = note["text"] = fixed
    if ask.current() is None and claude_ask.is_cancel(text):
        claude_ask.cancel()
        note.update(via="claude", reply="알았어, 그만 물어볼게.")
        io.say(note["reply"])
        return
    convo.add("user", text)
    from . import quick

    fast = quick.match_text(text)  # 0) '컴구 13주차 캡처' 같은 정해진 꼴: LLM 안 거침
    if fast:
        note.update(via="quick", run=_names(fast))
        ask.clear()
        run_calls(fast)
        return
    sk = skills.match_trigger(text)  # 1) 로컬 트리거: LLM 안 거침
    if sk is not None:
        note.update(via="skill", run=_names(sk.steps))
        ask.clear()
        io.say(f"'{sk.name}' 시작할게. ⚡ {len(sk.steps)}단계")
        run_calls(sk.steps)
        return
    cq = claude_ask.question(text)
    if cq is not None:  # '클로드한테 물어봐': 그 질문만 밖으로 보냄
        ask.clear()
        ask_claude(cq, note)
        return
    q = ask.current()
    if answer(text):  # '어느 거?'에 대한 답
        note.update(via="answer", question=q.text[:200] if q else None)
        return
    if claude_ask.is_follow(text):  # 클로드가 답한 지 얼마 안 됨: '더 자세히', '왜?'
        q2, msgs = claude_ask.follow_up(text)
        ask_claude(q2, note, messages=msgs)
        return
    result, calls, asks = guard.decide(router, text, context)  # 2) LLM이 도구 선택 → 지어낸 인자·안 시킨 일 거르기
    note.update(via="router", picked=_names(result.calls), run=_names(calls), asked=[q.text for q, _ in asks])
    if calls or asks:
        run_calls(calls)
        for q, call in asks:
            if ask.push(q, call):
                convo.add("assistant", q.text)
                io.say(q.text)
        return
    if guard.STOP_WATCH.search(text) and tools.lecture_watch.is_watching():
        note["reply"] = "시청은 내가 못 멈춰. 강의 크롬 창을 닫으면 끝나."
        convo.add("assistant", note["reply"])
        io.say(note["reply"])
        return
    # 3) 도구가 필요 없는 말 → 대화
    note["reply"] = chat(router, text, "알았어, 안 할게." if result.calls else result.message)
    more = None if result.calls else claude_ask.offer(text, note["reply"])
    if more:
        note["offered"] = True
        offer_claude(text, more)


def ask_claude(q: str, note: dict | None = None, sure: bool = False, messages: list | None = None) -> None:
    """내 클로드 코드에 뒤에서 물어봄. 답이 오면 두 문장만 읽고 전체는 '자세히 보기'로."""
    note = {} if note is None else note
    note["via"] = "claude"

    def tell(text: str) -> None:
        note["reply"] = text
        convo.add("assistant", text)
        io.say(text)

    if messages is None:
        messages = convo.messages()
        q = q or claude_ask.previous(messages) or ""
    if not q:
        tell("뭘 물어볼까? '클로드한테 TCP가 뭔지 물어봐'처럼 말해 줘.")
        return
    note["claude_q"] = q
    if claude_ask.active():
        tell("지금 하나 물어보는 중이야. 그만두려면 '취소'라고 해.")
        return
    cfg = load_config()
    if not sure and claude_ask.over_limit(cfg):
        offer_claude(q, "오늘은 클로드한테 많이 물었어. 그래도 물어볼까?", sure=True, messages=messages)
        return

    def on_done(reply: str, error: Exception | None) -> None:
        if error is not None:
            talklog.record(via="claude_reply", claude_q=q, error=f"{type(error).__name__}: {error}"[:200])
            convo.add("assistant", "[클로드에게 물어보기 실패]")
            io.error(str(error) if isinstance(error, claude_ask.AskError) else "클로드한테 못 물어봤어.",
                     None if isinstance(error, claude_ask.AskError) else error)
            return
        talklog.record(via="claude_reply", claude_q=q, reply=reply)
        convo.add("assistant", claude_ask.short(reply))
        io.say("클로드: " + claude_ask.short(reply))
        io.emit("doc", claude_ask.doc(q, reply))

    if claude_ask.start(q, cfg, messages, on_done):
        io.say("클로드한테 물어볼게.")


def offer_claude(q: str, text: str, sure: bool = False, messages: list | None = None) -> None:
    call = Call(claude_ask.ASK, {"q": q, "sure": sure, "messages": messages})
    if ask.push(ask.Question(text, [{}], claude_ask.accept), call):
        convo.add("assistant", text)
        io.say(text)


def chat(router, text: str, fallback: str = "") -> str:
    from . import greeting

    try:
        reply = router.chat(text, convo.messages())
    except Exception:
        traceback.print_exc()
        reply = ""
    reply = reply or fallback or "응? 잘 못 알아들었어. 한 번만 다시 말해 줘."
    convo.add("assistant", reply)  # 앞에 붙는 한마디는 대화 기억에 안 넣음
    io.say(greeting.busy_talk(text, reply))
    return reply


def loop(router, hint: str = "") -> None:
    from . import greeting

    print(f"(라우터: {router.label})", flush=True)
    if hint:  # 사용법은 말하지 않고 터미널에만 (첫 인사는 그냥 인사로)
        print(f"({hint})", flush=True)
    io.say(greeting.startup())
    while True:
        try:
            text = io.listen()
        except (EOFError, KeyboardInterrupt):
            break
        if text:
            try:
                with bridge.user_turn():  # 클로드가 시킨 일과 겹치지 않게
                    if isinstance(text, list):  # 빠른 실행: LLM 없이 바로
                        ask.clear()
                        run_calls(text)
                    else:
                        handle(router, text)
            except Exception as e:  # 한 명령이 실패해도 Karen은 계속 듣기
                traceback.print_exc()
                io.error("앗, 처리하다가 문제가 생겼어.", e)


def shutdown() -> None:
    claude_ask.cancel()
    for left in (tools.lms_check.shutdown(), tools.lecture_watch.week_capture.stop(), tools.lecture_watch.shutdown()):
        if left:
            io.say(left)


def gui_main(cfg, args) -> None:
    """화면 오른쪽 아래 캐런 창. Tk는 메인 스레드, Karen(듣기·도구 실행)은 작업 스레드."""
    import queue

    from . import winutil
    from .gui import KarenGUI

    winutil.dpi_aware()
    inbox: queue.Queue = queue.Queue()  # 글자 입력·빠른 실행 → 작업 스레드 (음성 준비 전에 넣은 것도 남아 있음)
    gui = KarenGUI(on_command=inbox.put, on_stop=lambda: ctx["voice"].presses.put(None) if "voice" in ctx else None,
                   is_busy=tools.status.busy, on_mood=lambda m: tray.set_mood(m) if tray else None)
    tray = None
    io.subscribe(gui.post)
    io.confirm = gui.confirm
    ctx: dict = {}  # 작업 스레드가 만든 VoiceInput (트레이 메뉴에서 씀)

    from . import quick, tts

    # 말은 '켜진' 동안만: 부르거나(듣는 중) 일을 하는 중(생각 중)이면 켜지고, 창이 숨으면 GUI가 다시 끔.
    # emit은 부른 스레드에서 바로 실행되므로 say()보다 먼저 확실히 풀림. 시작 인사('준비됨')도 조용히.
    tts.set_muted(True)
    io.subscribe(lambda kind, v: tts.set_muted(False) if kind == "state" and v in ("listening", "thinking") else None)

    def toggle_off() -> bool:  # 코파일럿 키: 켜져(창이 떠) 있으면 끄기 (백그라운드에서 계속 대기, 부르면 다시 켜짐)
        import winsound

        if not gui.visible:
            return False  # 꺼져 있었음 → 부름으로 처리
        print("코파일럿 키 → 끄기", flush=True)
        tts.set_muted(True)
        inbox.put(quick.CANCEL)  # 첫 번째 누름으로 시작된 녹음은 버림
        gui.post("sleep")
        winsound.Beep(523, 90)
        winsound.Beep(392, 140)
        return True

    def talk() -> None:  # 트레이 '말하기' = 코파일럿 키 누름과 같음
        if "voice" in ctx:
            ctx["voice"].presses.put(None)

    def toggle_wake() -> None:
        if "voice" in ctx:
            v = ctx["voice"]
            v.wake = not v.wake
            io.say("이제 '캐런'이라고 부르면 대답할게." if v.wake else "호출어는 껐어. 코파일럿 키로 불러.")

    try:
        from .tray import Tray

        tray = Tray(on_talk=talk, on_show=lambda: gui.post("show"), on_toggle_wake=toggle_wake,
                    wake_on=lambda: bool(ctx.get("voice") and ctx["voice"].wake),
                    on_quit=lambda: gui.post("quit"), on_type=lambda: gui.post("type"),
                    on_quick=lambda: gui.post("menu")).start()
        io.subscribe(tray.on_event)
    except Exception:  # 트레이가 안 돼도 창과 단축키는 동작
        traceback.print_exc()

    from . import greeting

    def situation() -> tuple[str, str]:  # 인사·대화 말투: 오류를 확인 안 했으면 머쓱, 뒤에서 일하는 중이면 바쁜 티
        if gui.errors:
            return "error", ""
        what = tools.status.doing()
        return ("busy", what) if what else ("", "")

    greeting.situation = situation

    def open_detail(text: str) -> bool:  # 오류가 떠 있을 때만 '자세히 보여줘'를 알아들음
        if gui.errors and errors.wants_detail(text):
            gui.post("detail")
            return True
        return False

    notices: dict[str, str] = {}  # 아직 확인 안 한 알림 (마감, 매일 사캠 확인). 같이 떠 있게 합쳐서 보냄

    def notice(text: str, kind: str = "remind") -> None:  # 소리 없이 창에만
        io._log(text)
        notices[kind] = text
        gui.post("notice", "\n".join(notices.values()))

    def notice_seen() -> None:
        notices.clear()
        remind.acknowledge()

    def daily_show(c) -> None:  # 매일 사캠 확인 결과
        if c.failed:
            io.error(c.summary(), doc=c.detail_doc())
        elif c.news:
            notice(c.summary(), "lms")
            io.emit("doc", c.detail_doc())
        else:
            remote_show(c.summary())

    def remote_show(text: str) -> None:  # 클로드가 시킨 일: 말하지 않고 창에 글자로만
        io._log(text)
        io.emit("say", text)

    executor = bridge.Executor(gui.confirm_remote, remote_show,
                               lambda: gui.state == "idle" and not gui.pending and "voice" in ctx)
    gui.on_notice_seen = notice_seen

    def worker() -> None:
        try:
            from .voice import VoiceInput

            io.emit("state", "loading")
            winutil.close_leftover_desktops()  # 지난번에 강제 종료돼 남은 시청·캡처 데스크톱
            voice = ctx["voice"] = VoiceInput(cfg, wake=not args.no_wake, inbox=inbox, on_toggle=toggle_off,
                                                on_text=open_detail)
            io.listen = voice.listen
            try:
                bridge.serve(executor.handle)
            except Exception:  # 통로가 안 열려도 캐런은 그대로 동작
                traceback.print_exc()
            threading.Thread(target=claude_ask.check_login, args=(cfg,), daemon=True).start()
            remind.start(cfg, notice, lambda: gui.state == "idle" and not gui.pending and winutil.idle_seconds() < 60)
            ctx["daily"] = daily.start(cfg, daily_show, lambda: gui.state == "idle" and not gui.pending)
            router = make_router(cfg, args.backend)
            if hasattr(router, "warm"):  # 로컬 모델: Ollama를 켜 두고, 부르면 미리 데움
                threading.Thread(target=ollama.ensure, args=(cfg.local_base_url,), daemon=True).start()
                io.subscribe(lambda kind, v: router.warm() if kind == "state" and v == "listening" else None)
            loop(router)
        except Exception as e:
            traceback.print_exc()
            io.error("시작을 못 했어.", e)

    threading.Thread(target=worker, daemon=True).start()
    try:
        gui.run()
    except KeyboardInterrupt:
        pass
    finally:
        if tray:
            tray.stop()
        if ctx.get("daily"):
            ctx["daily"].set()
        shutdown()
        ollama.stop()


def main() -> None:
    if sys.stdout:  # pythonw(콘솔 없음)면 None
        sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", help="한 번만 실행할 문장 (텍스트 입력)")
    ap.add_argument("--voice", action="store_true", help="마이크 음성 입력 사용 (터미널에서 Enter)")
    ap.add_argument("--hotkey", action="store_true", help="코파일럿 키로 말하기 + 음성 대답 + 확인 창")
    ap.add_argument("--gui", action="store_true", help="캐런 창 + '캐런' 호출 + 코파일럿 키 + 음성 대답")
    ap.add_argument("--no-wake", action="store_true", help="(--gui) '캐런' 호출 끄고 코파일럿 키만 사용")
    ap.add_argument("--no-tts", action="store_true", help="음성 대답 끄기")
    ap.add_argument("--backend", choices=["api", "local", "auto"], help="config의 라우터 백엔드를 이번만 바꿈")
    args = ap.parse_args()

    if args.gui:
        # 한 번에 하나만: 둘이 뜨면 코파일럿 키·마이크를 서로 잡아먹음. 코파일럿 키(Windows 설정)는 캐런이
        # 켜져 있어도 Karen.pyw를 또 띄울 수 있어서, 음성 모델을 불러오기 전에 바로 끝냄
        import ctypes

        global _gui_mutex
        _gui_mutex = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\KarenVoiceAssistantGUI")
        if ctypes.windll.kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            print("Karen이 이미 실행 중이에요.")
            return

    cfg = load_config()
    if (args.voice or args.hotkey or args.gui) and not args.no_tts:
        from . import tts

        tts.start()
    if args.gui:
        gui_main(cfg, args)
        return
    if args.hotkey:
        from . import winutil
        from .stt import make_hotkey_listener

        winutil.dpi_aware()
        io.listen = make_hotkey_listener(cfg)
        io.confirm = io.confirm_popup  # 터미널이 앞에 없어도 보이는 예/아니오 창
    elif args.voice:
        from .stt import make_voice_listener

        io.listen = make_voice_listener(cfg)  # 확인(y/N)은 오인식 방지를 위해 키보드로 유지

    router = make_router(cfg, args.backend)
    if args.once:
        handle(router, args.once)
        return
    hint = "코파일럿 키를 누르고 말한 뒤 다시 누르세요" if args.hotkey else "종료: Ctrl+C"
    try:
        loop(router, hint)
    finally:
        shutdown()


if __name__ == "__main__":
    main()
