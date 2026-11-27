from __future__ import annotations

import argparse
import json
import sys

from . import io, registry, skills, tools  # noqa: F401  (tools import = 도구 등록)
from .config import load_config
from .router import make_router


def run_calls(calls) -> None:
    for call in calls:
        if not registry.has(call.name):
            io.say(f"(알 수 없는 도구: {call.name})")
            continue
        if call.name == "run_skill":  # 스킬은 단계들로 펼쳐서 실행
            sk = skills.find(call.args.get("name", ""))
            if sk is None:
                io.say(f"'{call.args.get('name')}' 스킬이 없어요.")
                continue
            io.say(f"⚡ 스킬 '{sk.name}' 실행 ({len(sk.steps)}단계)")
            run_calls(sk.steps)  # 단계 안에 run_skill은 저장 단계에서 막혀 있어 무한반복 없음
            continue
        tool = registry.get(call.name)
        io.say(f"→ {call.name}({json.dumps(call.args, ensure_ascii=False)})")
        if tool.confirm:
            preview = tool.fn(**call.args, dry_run=True)
            io.say(preview.text)
            if not preview.changed:
                continue
            if not io.confirm("실행할까요?"):
                io.say("취소했어요.")
                continue
        io.say(tool.fn(**call.args).text)


def handle(router, text: str) -> None:
    sk = skills.match_trigger(text)  # 1) 로컬 트리거: LLM 안 거침
    if sk is not None:
        io.say(f"⚡ 스킬 '{sk.name}' (트리거 일치, {len(sk.steps)}단계)")
        run_calls(sk.steps)
        return
    result = router.route(text)  # 2) 그 외에는 LLM이 도구 선택
    if result.calls:
        run_calls(result.calls)
    else:
        io.say(result.message or "무슨 말씀인지 모르겠어요.")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", help="한 번만 실행할 문장 (텍스트 입력)")
    ap.add_argument("--voice", action="store_true", help="마이크 음성 입력 사용 (터미널에서 Enter)")
    ap.add_argument("--hotkey", action="store_true", help="코파일럿 키로 말하기 + 음성 대답 + 확인 창")
    ap.add_argument("--no-tts", action="store_true", help="음성 대답 끄기")
    ap.add_argument("--backend", choices=["api", "local", "auto"], help="config의 라우터 백엔드를 이번만 바꿈")
    args = ap.parse_args()

    cfg = load_config()
    if (args.voice or args.hotkey) and not args.no_tts:
        from . import tts

        tts.start()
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
    io.say(f"Karen 준비됨 (라우터: {router.label}). {hint}")
    try:
        while True:
            try:
                text = io.listen()
            except (EOFError, KeyboardInterrupt):
                break
            if text:
                handle(router, text)
    finally:
        for left in (tools.lecture_watch.shutdown(), tools.lecture_capture.shutdown()):  # 시청 먼저 멈추고, 캡처 PDF는 남김
            if left:
                io.say(left)


if __name__ == "__main__":
    main()
