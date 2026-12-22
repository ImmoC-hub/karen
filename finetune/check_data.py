"""학습 데이터 검사: python finetune/check_data.py [--show 60]  (정답 형식, 벤치 겹침, 정답 충돌, 토큰 길이)."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_data as g  # noqa: E402
from karen import guard  # noqa: E402


def problems(rec: dict) -> list[str]:
    text, asst = rec["messages"][1]["content"], rec["messages"][2]
    ctx = rec["messages"][0]["content"].partition("호출하지 마라):\n")[2]
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in rec["tools"]}
    bad = []
    for c in asst.get("tool_calls", []):
        n, a = c["function"]["name"], c["function"]["arguments"]
        if n not in tools:
            bad.append(f"없는 도구 {n}")
            continue
        props = tools[n]["properties"]
        for k, v in a.items():
            if k not in props:
                bad.append(f"{n}: 없는 인자 {k}")
            elif "enum" in props[k] and v not in props[k]["enum"]:
                bad.append(f"{n}.{k}: 고를 수 없는 값 {v}")
            elif k in ("course", "task", "title", "due") and v != "없음" and v not in text and v not in ctx:
                bad.append(f"{n}.{k}: 말에 없는 값 {v}")
        for k in tools[n].get("required", []):
            if k not in a and (n, k) != ("capture_lecture_week", "week"):  # 주차를 안 말하면 캐런이 되물음
                bad.append(f"{n}: 빠진 인자 {k}")
        if "week" in a and a["week"] not in guard.numbers(text) | guard.numbers(ctx):
            bad.append(f"{n}: 말에 없는 주차 {a['week']}")
    return bad


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", type=int, default=0)
    ap.add_argument("--no-tokens", action="store_true")
    a = ap.parse_args()
    bench = g.bench_skeletons()
    answers: dict = {}
    fail = 0
    texts: dict[str, set] = {}
    allrows = []
    for part in ("train", "val"):
        rows = [json.loads(ln) for ln in open(g.OUT / f"{part}.jsonl", encoding="utf-8")]
        allrows += rows
        texts[part] = {(r["messages"][0]["content"], r["messages"][1]["content"]) for r in rows}
        same = {r["messages"][1]["content"] for r in rows if g.canon(r["messages"][1]["content"]) in bench
                and "최근 대화" not in r["messages"][0]["content"]}
        print(f"{part}: {len(rows)}개, 벤치와 뼈대가 같은 문장 {len(same)}개 {sorted(same)[:8]}")
        for r in rows:
            for p in problems(r):
                fail += 1
                print("  ❌", r["messages"][1]["content"], "→", p)
            key = (r["messages"][0]["content"], r["messages"][1]["content"])
            ans = json.dumps(r["messages"][2].get("tool_calls"), ensure_ascii=False, sort_keys=True)
            if answers.setdefault(key, ans) != ans:
                fail += 1
                print("  ❌ 정답이 둘:", key[1], ans, answers[key])
    print(f"학습·검증에 같이 있는 문장: {len(texts['train'] & texts['val'])}개, 문제: {fail}개")
    if not a.no_tokens:
        from train_lora import load_tokenizer, render

        tok = load_tokenizer("Qwen/Qwen3.5-4B")
        n = sorted(sum(len(tok(s, add_special_tokens=False)["input_ids"]) for s in render(tok, r)) for r in allrows)
        print(f"토큰: 중간 {n[len(n) // 2]}, 99% {n[int(len(n) * .99)]}, 최대 {n[-1]}")
    for r in random.Random(1).sample(allrows, a.show):
        ctx = r["messages"][0]["content"].partition("호출하지 마라):\n")[2].replace("\n", " / ")
        tc = r["messages"][2].get("tool_calls") or []
        print(" ", f"[{ctx}] " if ctx else "", r["messages"][1]["content"], "→",
              "; ".join(f"{c['function']['name']}{json.dumps(c['function']['arguments'], ensure_ascii=False)}" for c in tc) or "(없음)")


if __name__ == "__main__":
    main()
