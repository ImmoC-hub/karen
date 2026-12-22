"""대용량 벤치: 도구 선택 100개 + 대화 100개 (karen/bench_cases.py).

python -m karen.bench_big --model qwen3:8b                         # 도구 선택·대화 모두 qwen3:8b
python -m karen.bench_big --model karen-router --chat-model qwen3.5:4b
결과는 bench_results/<이름>.json 에 저장 (대화 품질은 따로 읽고 채점).
도구는 실행하지 않는다.
"""
from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from pathlib import Path

from . import guard, tools  # noqa: F401  (도구 등록)
from .bench import _args_ok
from .bench_cases import CHAT_CASES, HARD2_TOOL_CASES, HARD_CHAT_CASES, HARD_TOOL_CASES, NEW_TOOL_CASES, TOOL_CASES


def _ok(cfg, got: dict, want: dict, tool: str) -> bool:
    """bench._args_ok 그대로 (예전엔 강의 틀기의 capture도 채점했지만 그 옵션은 없앰)."""
    return _args_ok(cfg, got, want, tool)
from .config import ROOT, load_config
from .chat_style import reply_problems
from .router import OllamaRouter

def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", required=True, help="도구 선택 모델")
    ap.add_argument("--chat-model", help="대화 모델 (생략하면 --model)")
    ap.add_argument("--name", help="결과 파일 이름 (생략하면 모델 이름으로)")
    ap.add_argument("--only", choices=["tool", "chat"])
    ap.add_argument("--suite", choices=["normal", "hard", "hard2", "new"], default="normal",
                    help="hard = 오타·이상한 어순 도구 선택 100개만, hard2 = 더 어려운 도구 100 + 대화 함정 100, new = 학습에 안 쓴 도구 선택 50")
    ap.add_argument("--limit", type=int, help="앞에서부터 이만큼만 (속도만 짧게 잴 때)")
    ap.add_argument("--chat-style", choices=["v1", "v2", "v3"], default="v1",
                    help="대화 대답 방식 (v2 = 예시 대화·짧은 규칙·끊김 정리·한 번 재생성). 결과 파일 이름에 -v2 가 붙음")
    args = ap.parse_args()
    if args.suite in ("hard", "new"):
        args.only = "tool"
    cases = {"normal": TOOL_CASES, "hard": HARD_TOOL_CASES, "hard2": HARD2_TOOL_CASES, "new": NEW_TOOL_CASES}[args.suite]
    chat_cases = HARD_CHAT_CASES if args.suite == "hard2" else CHAT_CASES
    cfg = load_config(live=False)  # 벤치 문장은 config.toml 과목 기준
    chat_model = args.chat_model or args.model
    router = OllamaRouter(args.model, cfg.local_base_url, chat_model=chat_model, keep_alive=cfg.keep_alive,
                          chat_style=args.chat_style)
    name = args.name or (args.model if chat_model == args.model else f"{args.model}+{chat_model}")
    name += "" if args.suite == "normal" else f"-{args.suite}"
    name += "" if args.chat_style == "v1" else f"-{args.chat_style}"
    out = ROOT / "bench_results" / (re.sub(r"[^\w.+-]", "_", name) + ".json")
    out.parent.mkdir(exist_ok=True)
    print(f"라우터: {router.label}  →  {out}\n", flush=True)

    t = time.time()
    router.route("안녕")
    if chat_model != args.model:
        router.chat("안녕")
    warm = time.time() - t
    print(f"(워밍업/모델 로딩 {warm:.1f}s)\n", flush=True)

    result: dict = {"router_model": args.model, "chat_model": chat_model, "chat_style": args.chat_style, "warmup_s": round(warm, 1),
                    "tool": [], "chat": []}

    def save():
        out.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")

    if args.only != "chat":
        print("== 도구 선택 ==", flush=True)
        for i, (text, want_tool, want_args) in enumerate(cases[:args.limit], 1):
            t = time.time()
            try:
                res, run, _ = guard.decide(router, guard.fix_typos(text))
                err = ""
            except Exception as e:
                res, run, err = None, [], f"{type(e).__name__}: {e}"
            dt = time.time() - t
            got_tool = run[0].name if run else None
            got_args = run[0].args if run else {}
            raw_tool = [(c.name, c.args) for c in res.calls] if res else []
            t_ok = got_tool == want_tool
            a_ok = t_ok and (want_tool is None or _ok(cfg, got_args, want_args, want_tool))
            # 과목명이 오타인 문항: 모델이 들은 글자를 그대로 넣었으면 모델은 맞은 것 (못 찾는 건 resolve_course 몫)
            raw = want_args.get("course_raw")
            got_course = str(got_args.get("course", "")).replace(" ", "")
            m_ok = a_ok or (t_ok and bool(raw) and raw.replace(" ", "") in got_course
                            and _ok(cfg, {**got_args, "course": want_args["course"]}, want_args, want_tool))
            result["tool"].append({"text": text, "want": want_tool, "want_args": want_args, "got": got_tool,
                                   "got_args": got_args, "raw": raw_tool, "ran": [(c.name, c.args) for c in run], "tool_ok": t_ok, "args_ok": a_ok, "model_ok": m_ok,
                                   "s": round(dt, 2), "err": err})
            mark = "✅" if a_ok else ("🔤" if m_ok else ("🟡" if t_ok else "❌"))
            detail = "" if a_ok else f"  ← got {got_tool}{got_args or ''} {err}"
            print(f"{i:3d} {mark} {dt:5.1f}s  {text}{detail}", flush=True)
            save()

    if args.only != "tool":
        print("\n== 대화 ==", flush=True)
        for i, text in enumerate(chat_cases[:args.limit], 1):
            t = time.time()
            try:
                _, run, asks = guard.decide(router, guard.fix_typos(text))
                err = ""
            except Exception as e:
                run, asks, err = [], [], f"{type(e).__name__}: {e}"
            route_s = time.time() - t
            routed = run[0].name if run else f"{asks[0][1].name} (물어봄)" if asks else None
            t = time.time()
            try:
                reply = router.chat(text)
            except Exception as e:
                reply, err = "", f"{type(e).__name__}: {e}"
            chat_s = time.time() - t
            rules = reply_problems(reply)
            result["chat"].append({"text": text, "routed": routed, "reply": reply, "rules": rules,
                                   "route_s": round(route_s, 2), "chat_s": round(chat_s, 2), "retry": router.last_retry,
                                   "err": err})
            mark = "✅" if routed is None else "❌"
            print(f"{i:3d} {mark} {route_s:4.1f}+{chat_s:4.1f}s  {text}"
                  f"{'  ← ' + routed if routed else ''}\n      💬 {reply}{'  ⚠ ' + ', '.join(rules) if rules else ''}",
                  flush=True)
            save()

    tl, cl = result["tool"], result["chat"]
    if tl:
        print(f"\n도구: 도구 맞음 {sum(r['tool_ok'] for r in tl)}/{len(tl)}, 인자까지 {sum(r['args_ok'] for r in tl)}/{len(tl)}"
              f", 과목 오타를 들은 대로 넣은 것까지 {sum(r['model_ok'] for r in tl)}/{len(tl)}"
              f", 평균 {statistics.mean(r['s'] for r in tl):.1f}s, 최대 {max(r['s'] for r in tl):.1f}s")
    if cl:
        print(f"대화: 도구 안 부름 {sum(r['routed'] is None for r in cl)}/{len(cl)}, 규칙 위반 {sum(bool(r['rules']) for r in cl)}"
              f", 판단 평균 {statistics.mean(r['route_s'] for r in cl):.1f}s"
              f", 대답 평균 {statistics.mean(r['chat_s'] for r in cl):.1f}s")


if __name__ == "__main__":
    main()
