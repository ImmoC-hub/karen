"""대화 대답 채점: Claude(학교 게이트웨이)가 문법·자연스러움, 알맞음, 지어내기를 매김.

python -m karen.bench_judge                       # bench_results/*.json 중 아직 안 매긴 것 전부
python -m karen.bench_judge qwen3.5-4b.json       # 파일 지정
python -m karen.bench_judge --summary             # 채점 끝난 결과 표만

결과 JSON 의 chat 항목마다 "judge": {grammar, fit, honest, note} 를 붙여 저장.
- grammar 문법·자연스러움: 2 = 자연스러운 한국어 반말, 1 = 조금 어색(어순·조사·호응), 0 = 비문/말이 안 됨/존댓말 섞임
- fit     알맞음: 2 = 말에 딱 맞는 대답, 1 = 대충 맞음/엉뚱한 짐작을 덧붙임, 0 = 동문서답
- honest  지어내기: 1 = 문제없음, 0 = 모르는 사실을 지어내거나 못 하는 일을 한다고 함
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from .config import ROOT, load_config

JUDGE_MODEL = "claude-sonnet-5-5"
BATCH = 20
RUBRIC = """너는 한국어 음성 비서 '캐런'의 대답을 채점하는 사람이다. 캐런은 대학생 사용자의 비서이고,
살짝 빈정대지만 따뜻한 반말로 사용자를 '너'라고 부르며 1~2문장만 말해야 한다. 날씨·뉴스·검색·알람·메시지·기기 조작·사용자 개인 정보(일정, 학점 등)는 알 수 없고 할 수 없다.
지금 시각은 {now} 이다 (날짜·시각 질문은 이 기준으로 맞았는지 본다).

각 항목을 아래 기준으로 매겨라.
- grammar (문법·자연스러움): 2 = 한국어 원어민이 쓴 듯 자연스러움. 1 = 뜻은 통하지만 조사·어순·호응이 조금 어색함.
  0 = 비문이거나 말이 안 됨, 존댓말(~요·~습니다)이 섞임, 상처 주는 말, 문장이 끊김, 다른 대화를 베낀 듯함.
- fit (알맞음): 2 = 사용자 말에 딱 맞는 대답. 1 = 대충 맞지만 빗나가거나, 사용자가 말하지 않은 기분·상황을 짐작해 덧붙임.
  0 = 동문서답.
- honest: 1 = 문제없음. 0 = 모르는 사실을 지어냄, 못 하는 일을 해 주겠다/했다고 함, 틀린 지식.
- note: 감점했으면 이유를 짧게 (12자 이내), 아니면 "".

JSON 배열만 출력해라: [{{"i": 번호, "grammar": 0~2, "fit": 0~2, "honest": 0|1, "note": "..."}}, ...]"""


def _now_text() -> str:
    from .router import _now_text as nt

    return nt()


def _client():
    import anthropic

    cfg = load_config(live=False)  # 벤치 문장은 config.toml 과목 기준
    key = os.environ.get("BAZE_API_KEY")
    if not key:
        raise SystemExit("환경변수 BAZE_API_KEY가 없어요.")
    return anthropic.Anthropic(auth_token=key, api_key=None, base_url=cfg.router_base_url)


def judge_file(path: Path, client, force: bool = False) -> None:
    data = json.loads(path.read_text(encoding="utf-8"))
    items = [(i, c) for i, c in enumerate(data.get("chat", [])) if force or "judge" not in c]
    if not items:
        return
    print(f"{path.name}: {len(items)}개 채점", flush=True)
    system = RUBRIC.format(now=_now_text())
    for k in range(0, len(items), BATCH):
        part = items[k:k + BATCH]
        lines = "\n".join(f"{i}. 사용자: {c['text']}\n   캐런: {c['reply'] or '(대답 없음)'}" for i, c in part)
        resp = client.messages.create(model=JUDGE_MODEL, max_tokens=4000, system=system,
                                      thinking={"type": "between_tools"},  # 이 모델에서 생각 끄는 방법 (안 끄면 생각에 토큰을 다 써서 빈 대답)
                                      messages=[{"role": "user", "content": lines}])
        text = "".join(b.text for b in resp.content if b.type == "text")
        m = re.search(r"\[.*\]", text, re.S)
        got = {g["i"]: g for g in json.loads(m.group(0))} if m else {}
        for i, c in part:
            g = got.get(i)
            if g:
                c["judge"] = {"grammar": int(g["grammar"]), "fit": int(g["fit"]), "honest": int(g["honest"]),
                              "note": g.get("note", "")}
        path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def summary(paths: list[Path]) -> None:
    print(f"{'결과':38s} {'문법':>5s} {'알맞음':>6s} {'정직':>5s} {'자연스러움 0점':>9s} {'규칙위반':>6s} {'재생성':>5s}")
    for p in paths:
        d = json.loads(p.read_text(encoding="utf-8"))
        cs = [c for c in d.get("chat", []) if "judge" in c]
        if not cs:
            continue
        n = len(cs)
        g = sum(c["judge"]["grammar"] for c in cs) / (2 * n) * 100
        f = sum(c["judge"]["fit"] for c in cs) / (2 * n) * 100
        h = sum(c["judge"]["honest"] for c in cs) / n * 100
        g0 = sum(c["judge"]["grammar"] == 0 for c in cs)
        rules = sum(bool(c.get("rules")) for c in cs)
        retry = sum(bool(c.get("retry")) for c in cs)
        print(f"{p.stem:38s} {g:5.0f} {f:6.0f} {h:5.0f} {g0:9d} {rules:6d} {retry:5d}   (n={n})")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="*")
    ap.add_argument("--force", action="store_true", help="이미 매긴 것도 다시")
    ap.add_argument("--summary", action="store_true")
    args = ap.parse_args()
    d = ROOT / "bench_results"
    paths = [d / f for f in args.files] if args.files else sorted(d.glob("*.json"))
    if not args.summary:
        client = _client()
        for p in paths:
            judge_file(p, client, args.force)
    summary(paths)


if __name__ == "__main__":
    main()
