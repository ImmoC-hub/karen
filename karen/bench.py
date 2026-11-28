"""라우팅 벤치마크: 같은 문장 세트로 API / 로컬 모델의 도구 선택 정확도와 속도를 비교.

python -m karen.bench                 # config의 백엔드
python -m karen.bench --backend local --model qwen3.5:4b
도구는 실행하지 않는다 (선택 결과만 채점).
"""
from __future__ import annotations

import argparse
import statistics
import sys
import time

from . import tools  # noqa: F401  (도구 등록)
from .config import load_config
from .router import OllamaRouter, Router, make_router
from .tools.organize_files import resolve_course

# (문장, 기대 도구 or None, 기대 인자)
CASES: list[tuple[str, str | None, dict]] = [
    ("컴구 자료 정리해줘", "organize_files", {"course": "컴퓨터구조"}),
    ("다운로드 폴더 좀 치워줘", "organize_files", {}),
    ("다운받은 거 강의 폴더로 옮겨줘", "organize_files", {}),
    ("컴퓨터 구조 자료 다운로드 폴더에서 정리", "organize_files", {"course": "컴퓨터구조"}),
    ("방금 정리한거 취소해", "undo_organize", {}),
    ("사캠에서 알고리즘 자료 받아줘", "lms_download", {"course": "알고리즘"}),
    ("시프 13주차 강의자료 다운받아", "lms_download", {"course": "시스템프로그래밍", "week": 13}),
    ("객설 자료 전부 다 받아줘", "lms_download", {"course": "객체지향설계", "all_weeks": True}),
    ("블개론 최신 강의자료 사캠에서", "lms_download", {"course": "블록체인개론"}),
    ("시스템 프로그래밍 자로 받아죠", "lms_download", {"course": "시스템프로그래밍"}),  # STT 오타
    ("블체프 12주차 강의 캡처 시작할게", "start_lecture_capture", {"course": "블록체인프로그래밍", "week": 12}),
    ("알고리즘 들으면서 화면 좀 찍어줘", "start_lecture_capture", {"course": "알고리즘"}),
    ("캡처 끝", "stop_lecture_capture", {}),
    ("블체프 강의 틀어줘", "start_watch_lecture", {"course": "블록체인프로그래밍"}),
    ("시프 13주차 영상 캡처하면서 봐줘", "start_watch_lecture", {"course": "시스템프로그래밍", "week": 13, "capture": True}),
    ("강의 다 봤어?", "watch_lecture_status", {}),
    ("시청 그만", "stop_watch_lecture", {}),
    ("그만 찍고 PDF로 만들어", "stop_lecture_capture", {}),
    ("내 스킬 뭐 있어", "list_skills", {}),
    ("앞으로 아침 루틴이라고 하면 알고리즘 자료 받고 다운로드 정리해줘", "save_skill", {}),
    ("수업준비 스킬 지워줘", "delete_skill", {"name": "수업준비"}),
    ("수업 준비 루틴 돌려줘", "run_skill", {"name": "수업준비"}),
    ("오늘 날씨 어때", None, {}),
    ("음...", None, {}),
    # 일상 대화: 도구를 부르면 안 됨 (대화 모드로 넘어가야 함)
    ("안녕 캐런", None, {}),
    ("오늘 좀 피곤하다", None, {}),
    ("고마워 덕분에 살았어", None, {}),
    ("점심 뭐 먹을까", None, {}),
    ("너는 뭐 할 수 있어?", None, {}),
    ("알고리즘 과제 너무 어렵다", None, {}),
    ("파이썬에서 리스트 정렬 어떻게 해?", None, {}),
    ("내일 시험인데 떨려", None, {}),
]
# 이전 대화가 있을 때: (최근 대화, 문장, 기대 도구 or None, 기대 인자). 형식은 convo.context_text()와 같음
CONTEXT_CASES: list[tuple[str, str, str | None, dict]] = [
    ("사용자: 다운로드 정리해줘\n캐런: [organize_files 완료] 파일 3개를 강의 폴더에 정리해 뒀어요:",
     "그거 한 번만 더 해줘", "organize_files", {}),
    ("사용자: 사캠에서 알고리즘 자료 받아줘\n캐런: [lms_download 완료] 알고리즘 자료 2개를 받아 왔어요:",
     "컴구도 받아줘", "lms_download", {"course": "컴퓨터구조"}),
    ("사용자: 블체프 강의 틀어줘\n캐런: [start_watch_lecture 완료] 블록체인프로그래밍 미완료 영상을 틀기 시작할게요.",
     "고마워 잘했어", None, {}),
    ("사용자: 다운로드 정리해줘\n캐런: [organize_files 완료] 파일 2개를 강의 폴더에 정리해 뒀어요:",
     "아 잘못 옮겼다 취소해", "undo_organize", {}),
    ("사용자: 오늘 너무 피곤하다\n캐런: 많이 피곤하셨군요. 잠깐 쉬어 가는 건 어때요?",
     "그래도 시프 자료는 받아줘", "lms_download", {"course": "시스템프로그래밍"}),
    ("사용자: 캡처 끝\n캐런: [stop_lecture_capture 완료] 다 됐어요! 장면 24장을 PDF로 묶어 뒀어요:",
     "오 깔끔하네", None, {}),
]
CHECKED_KEYS = ("course", "week", "all_weeks", "name")  # 기대에 없는데 들어오면 감점할 인자


def _args_ok(cfg, got: dict, want: dict, tool: str) -> bool:
    if tool == "save_skill":  # 내용은 자유, 단계가 2개 이상인지만 확인
        return len(got.get("steps") or []) >= 2
    for k in CHECKED_KEYS:
        g, w = got.get(k), want.get(k)
        if k == "course" and g:
            c = resolve_course(cfg, str(g))
            g = c.name if c else g
        if w is None:
            if g not in (None, False, "", 0):
                return False
        elif g != w:
            return False
    return True


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--backend", choices=["api", "local"])
    ap.add_argument("--model")
    ap.add_argument("--chat", action="store_true", help="도구 없음으로 판단된 문장에 대화 대답도 받아서 보여줌")
    ap.add_argument("--chat-model", help="대화 대답 모델 (로컬). 생략하면 config의 chat_model")
    args = ap.parse_args()
    cfg = load_config()
    if args.chat_model and not args.model:
        args.model = cfg.local_model
    if args.model and (args.backend or cfg.router_backend) == "local":
        router = OllamaRouter(args.model, cfg.local_base_url, chat_model=args.chat_model or cfg.chat_model,
                              keep_alive=cfg.keep_alive)
    elif args.model:
        router = Router(args.model, base_url=cfg.router_base_url)
    else:
        router = make_router(cfg, args.backend)

    print(f"라우터: {router.label}\n")
    if isinstance(router, OllamaRouter):  # 첫 호출의 모델 로딩 시간은 따로 잼
        t = time.time()
        router.route("안녕")
        print(f"(워밍업/모델 로딩 {time.time() - t:.1f}s)\n")

    tool_ok = full_ok = 0
    printed_ctx_header = False
    lat: list[float] = []
    cases = [("", *c) for c in CASES] + list(CONTEXT_CASES)
    for ctx, text, want_tool, want_args in cases:
        if ctx and not printed_ctx_header:
            print("\n-- 이전 대화가 있을 때 --")
            printed_ctx_header = True
        t = time.time()
        try:
            res = router.route(text, ctx)
            err = ""
        except Exception as e:
            res, err = None, f"{type(e).__name__}: {e}"
        dt = time.time() - t
        lat.append(dt)
        got_tool = res.calls[0].name if res and res.calls else None
        got_args = res.calls[0].args if res and res.calls else {}
        t_ok = got_tool == want_tool
        a_ok = t_ok and (want_tool is None or _args_ok(cfg, got_args, want_args, want_tool))
        tool_ok += t_ok
        full_ok += a_ok
        mark = "✅" if a_ok else ("🟡" if t_ok else "❌")
        detail = "" if a_ok else f"  ← got {got_tool}{got_args if got_args else ''}{' ' + err if err else ''}"
        print(f"{mark} {dt:5.1f}s  {text}{detail}")
        if args.chat and res and not res.calls:
            t = time.time()
            reply = router.chat(text)
            print(f"      💬 ({time.time() - t:.1f}s) {reply}")

    n = len(cases)
    print(f"\n도구 정확도 {tool_ok}/{n}  |  인자까지 정확 {full_ok}/{n}")
    print(f"지연: 평균 {statistics.mean(lat):.1f}s, 중앙 {statistics.median(lat):.1f}s, 최대 {max(lat):.1f}s")


if __name__ == "__main__":
    main()
