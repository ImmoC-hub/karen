"""라우터 파인튜닝용 데이터 생성 (PC에서 실행).

python finetune/gen_data.py --n 3000
→ finetune/data/train.jsonl, val.jsonl

- 문장 틀과 정답은 finetune/cases.py (클로드가 씀). 여기서는 과목·주차·할 일을 채우고 오타를 섞는다.
- 도구 스키마와 시스템 프롬프트는 실제 Karen 코드(registry, router)에서 그대로 가져온다
  → 학습과 실사용 입력이 같아짐. 도구를 바꾸면 cases.py를 고치고 다시 생성해서 재학습할 것.
- 라우터가 두 단계라 기록도 두 가지: 1단계(전체 도구, 할 일은 todo 하나) / 2단계(할 일 도구 5개만).
- 벤치 문장과 같은 틀은 학습에서 뺀다. 검증은 틀 단위로 나눠서 학습에 없는 틀만 쓴다.
"""
from __future__ import annotations

import argparse
import copy
import json
import random
import re
import sys
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import cases  # noqa: E402
from karen import bench_cases, registry, tools  # noqa: E402,F401
from karen.bench import CASES as BENCH, CONTEXT_CASES  # noqa: E402
from karen.config import load_config  # noqa: E402
from karen.guard import fix_typos  # noqa: E402
from karen.router import OllamaRouter, _group_system, _router_system  # noqa: E402

OUT = Path(__file__).resolve().parent / "data"
R = random.Random(0)

# ---------- 자리표에 넣을 말 ----------
_cfg = load_config(live=False)
KNOWN = sorted({n for c in _cfg.courses for n in (c.name, *c.aliases)} | {"컴퓨터 구조", "시스템 프로그래밍", "블록체인 개론"})
# 학기마다 과목이 바뀌므로 모르는 과목도 '말한 그대로' 넣는 것을 배우게 함
OTHER = ["운영체제", "운체", "데이터베이스", "디비", "인공지능", "선형대수", "선대", "확률과 통계", "확통", "컴퓨터 네트워크", "컴네",
         "자료구조", "자구", "이산수학", "소프트웨어공학", "소공", "블록체인 응용", "블체응", "컴파일러", "기계학습", "미적분학",
         "대학영어", "일반물리", "한국사", "웹프로그래밍", "웹프", "정보보호", "캡스톤디자인"]
SKILLS = [("수업준비", "수업 준비", "알고리즘 최신 자료 받고 다운로드 정리"), ("아침점검", "아침 점검", "사캠 확인하고 다운로드 정리"),
          ("시험모드", "시험 모드", "시프 자료 전부 받고 정리"), ("주간정리", "주간 정리", "다운로드 폴더 정리"),
          ("복습모드", "복습 모드", "컴구 자료 전부 받기"), ("과제준비", "과제 준비", "운영체제 최신 자료 받고 정리"),
          ("출석체크", "출석 체크", "안 본 강의 전부 틀기"), ("하교", "하교", "사캠 확인"), ("도서관", "도서관", "전 과목 자료 받기")]
TODOS = ["빨래", "장보기", "은행 가기", "알고리즘 과제", "컴구 hw3", "발표 자료 만들기", "치과 예약", "월세 보내기", "방 청소",
         "자소서 쓰기", "조별 과제 회의", "운영체제 보고서", "택배 보내기", "영어 단어 외우기", "헬스장 등록", "선물 사기",
         "장학금 신청", "시프 실습 제출", "노트북 수리", "독후감", "교재 주문", "이력서 고치기"]
DUES = ["오늘", "내일", "모레", "금요일", "다음 주 월요일", "이번 주 토요일", "내일 밤 11시", "금요일 오후 3시", "3일 뒤", "12월 28일",
        "1월 5일", "다음 주 수요일", "일요일 밤 12시", "오늘 저녁 6시"]
SINO = "일이삼사오육칠팔구"
NATIVE = ["첫", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한", "열두", "열세", "열네", "열다섯"]


def say_week(n: int) -> str:
    sino = ("십" if n >= 10 else "") + (SINO[n % 10 - 1] if n % 10 else "")
    return R.choice([f"{n}주차"] * 6 + [f"{n} 주차", f"{n}주", f"{sino} 주차", f"{sino}주차", f"{NATIVE[n - 1]} 번째 주"])


def fill(tpl: str, calls, skills) -> tuple[str, list]:
    """틀의 자리표를 채우고, 정답의 "$이름"도 같은 값으로."""
    c, c2 = (R.choice(KNOWN if R.random() < 0.6 else OTHER) for _ in range(2))
    while c2.replace(" ", "") == c.replace(" ", ""):
        c2 = R.choice(OTHER)
    w, w2 = R.sample(range(1, 16), 2)
    t, t2 = R.sample(TODOS, 2)
    d = R.choice(DUES)
    s, s2 = R.sample(skills, 2) if len(skills) > 1 else (SKILLS[0], SKILLS[1])
    value = {"c": c, "c2": c2, "w": w, "t": t, "t2": t2, "d": d, "s": s[0], "s2": s2[0]}
    said = {**value, "w": say_week(w), "w2": say_week(w2), "s": R.choice(s[:2]), "s2": R.choice(s2[:2])}
    tpl = re.sub(r"\{t2\}로", "{t2}" + _ro(t2), tpl)
    out = [(n, {k: value[v[1:]] if isinstance(v, str) and v.startswith("$") else v for k, v in a.items()}) for n, a in calls]
    return tpl.format(**said), out


def _ro(word: str) -> str:
    k = (ord(word[-1]) - 0xAC00) % 28 if "가" <= word[-1] <= "힣" else 0
    return "으로" if k not in (0, 8) else "로"


# ---------- 스킬 저장 (단계가 있어서 따로) ----------
TRIGGERS = ["공부 시작", "시험 기간", "집 도착", "수업 끝", "밤 정리", "주말 루틴", "월요일", "출근", "벼락치기", "개강"]
STEPS = [("{c} 자료 받", "아 줘", "{c} 자료 받기", ("lms_download", {"course": "$c"})),
         ("{c} 자료 전부 받", "아 줘", "{c} 자료 전부 받기", ("lms_download", {"course": "$c", "all_weeks": True})),
         ("다운로드 정리하", "", "다운로드 정리", ("organize_files", {})),
         ("사캠 확인하", "", "사캠 확인", ("lms_check", {})),
         ("{c} 강의 틀", "어 줘", "{c} 강의 틀기", ("start_watch_lecture", {"course": "$c"}))]
SAVE = ["앞으로 {trig}이라고 말하면 {steps}", "'{trig}' 하면 {steps} 이렇게 기억해 둬", "{trig} 스킬 하나 만들어 줘 {steps}",
        "이제 내가 {trig} 하면 {steps}", "{steps} 이걸 {trig} 스킬로 저장해 줘"]


def g_save(held: bool):
    trig = R.choice(TRIGGERS[-2:] if held else TRIGGERS[:-2])
    said, desc, steps = [], [], []
    picks = R.sample(STEPS, R.choice([2, 2, 3]))
    for i, (stem, end, d, call) in enumerate(picks):
        c = R.choice(KNOWN + OTHER)
        last = i == len(picks) - 1
        said.append(stem.format(c=c) + ("고" if not last else end) if not (last and not end) else stem.format(c=c)[:-1] + "해 줘")
        desc.append(d.format(c=c))
        steps.append({"tool": call[0], "args": {k: c if v == "$c" else v for k, v in call[1].items()}})
    form = R.choice(SAVE)
    if form.startswith("앞으로") and (ord(trig[-1]) - 0xAC00) % 28 == 0:
        form = form.replace("이라고", "라고")
    return form.format(trig=trig, steps=" ".join(said)), [("save_skill", {
        "name": trig.replace(" ", ""), "description": ", ".join(desc), "triggers": [trig], "steps": steps})]


# ---------- 앞 대화 (convo.context_text() 형식, 대답은 실제 도구 말투) ----------
def _of(a: dict, tail: str) -> str:
    return f"{a['course']} {tail}" if a.get("course") else tail


DONE = {
    "organize_files": lambda a: f"파일 {R.randint(1, 9)}개를 강의 폴더에 정리해 뒀어:",
    "undo_organize": lambda a: f"파일 {R.randint(1, 9)}개 다운로드 폴더로 되돌려 놨어.",
    "lms_download": lambda a: _of(a, f"자료 {R.randint(1, 6)}개 받아 왔어:"),
    "start_watch_lecture": lambda a: _of(a, "미완료 영상을 틀기 시작할게."),
    "watch_lecture_status": lambda a: f"{R.randint(3, 6)}개 중 {R.randint(0, 2)}개 봤어.",
    "capture_lecture_week": lambda a: f"다 됐어. 장면 {R.randint(8, 60)}장을 PDF로 묶어 뒀어:",
    "lms_check": lambda a: "사캠 확인 시작했어. 끝나면 알려 줄게.",
}
_CTX_KINDS = ("organize", "download", "watch", "undo", "check", "capture")


def g_context(pool: list, skills, held: bool):
    """(최근 대화, 문장, 정답)."""
    def part(xs):  # 뒤쪽 일부는 검증에만
        k = max(1, len(xs) // 5)
        return R.choice(xs[-k:] if held else xs[:-k])

    r = R.random()
    if r < 0.15:
        u, a, tpl, calls = part(cases.ASKED)
        text, calls = fill(tpl, calls, skills)
        return f"사용자: {u}\n캐런: {a}", text, calls
    _, calls, tpl = R.choice(pool)
    now, now_calls = fill(tpl, calls, skills)
    if r < 0.27:
        u, a = part(cases.CHAT_BEFORE)
        return f"사용자: {u}\n캐런: {a}", now, now_calls
    _, calls, tpl = R.choice([x for x in pool if x[0] in _CTX_KINDS and len(x[1]) == 1 and x[1][0][0] in DONE])
    before, prev = fill(tpl, calls, skills)
    name, args = prev[0]
    ctx = f"사용자: {before}\n캐런: [{name} 완료] {DONE[name](args)}"
    if r < 0.42 and name != "undo_organize":
        return ctx, part(cases.AGAIN), prev
    if r < 0.57 and name in cases.ALSO:
        text, new = fill(part(cases.ALSO[name]), [(name, {"course": "$c"})], skills)
        return ctx, text, new
    if r < 0.64 and name == "organize_files":
        return ctx, part(cases.WRONG_TIDY), [("undo_organize", {})]
    if r < 0.80:
        return ctx, part(cases.THANKS), []
    if r < 0.90:
        return ctx, part(cases.NOT_AGAIN), []
    return ctx, now, now_calls  # 앞 일과 상관없는 새 말


# ---------- 받아쓰기 오류 흉내 ----------
NOISE = [("자료", "자로"), ("해 줘", "해죠"), ("받아 줘", "바다 줘"), ("정리", "정니"), ("다운로드", "다운노드"), ("주차", "쭈차"),
         ("틀어 줘", "트러 줘"), ("강의", "강이"), ("사캠", "사켐"), ("캡처", "캡쳐"), ("옮겨", "옴겨"), ("영상", "영산")]
FILLER = ["음 ", "어 ", "캐런 ", "저기 ", "아 맞다 ", "그 "]


def noisy(text: str, calls, keep: list[str]):
    """keep(과목·할 일 이름)은 안 건드림: 정답은 '들은 글자 그대로'라서."""
    out = text
    if R.random() < 0.2:
        a, b = R.choice([n for n in NOISE if n[0] in out] or [("", "")])
        if a:
            out = out.replace(a, b, 1)
    if R.random() < 0.35:
        out = re.sub(r" (줘|줄래|놔|둬)(?=\s|$)", r"\1", out)
    if R.random() < 0.12:
        out = R.choice(FILLER) + out
    out = fix_typos(out)  # 실사용도 라우터에 넣기 전에 고침
    return out if all(k in out for k in keep) else fix_typos(text)


# ---------- 벤치와 겹치는 틀 빼기 ----------
def canon(text: str) -> str:
    """과목·주차·스킬 이름을 지운 뼈대."""
    t = re.sub(r"\{(c|c2)\}", "과목", text)
    t = re.sub(r"\{(w|w2)\}", "N주차", t)
    t = re.sub(r"\{(s|s2)\}", "스킬명", t)
    for n in sorted(KNOWN, key=len, reverse=True):
        t = t.replace(n, "과목")
    t = re.sub(r"아침루틴|시험준비|저녁정리|수업\s*준비", "스킬명", t)
    t = re.sub(r"\d+\s*주\s*차?|[일이삼사오육칠팔구십]+\s*주\s*차", "N주차", t)
    return re.sub(r"[^\w]", "", t)


def bench_skeletons() -> set[str]:
    b = bench_cases
    rows = [*BENCH, *b.TOOL_CASES, *b.HARD_TOOL_CASES, *b.HARD2_TOOL_CASES, *b.NEW_TOOL_CASES]
    texts = [r[0] for r in rows] + [r[1] for r in CONTEXT_CASES] + b.CHAT_CASES + b.HARD_CHAT_CASES
    return {canon(t) for t in texts}


def in_bench(text: str, bench: set[str]) -> bool:
    k = canon(text)
    return k in bench or (len(k) >= 7 and any(SequenceMatcher(None, k, b).ratio() >= 0.9 for b in bench))


# ---------- 기록 ----------
def stage1_tools(skills) -> list[dict]:
    out = OllamaRouter._tools(copy.deepcopy(registry.schemas()))
    for t in out:
        f = t["function"]
        if f["name"] == "run_skill":  # 내 진짜 스킬 대신, 예시마다 다른 스킬 목록 (_run_skill_hook 과 같은 모양)
            f["description"] = registry.get("run_skill").description
            f["parameters"]["properties"]["name"].pop("enum", None)
            if skills:
                f["description"] += " 저장된 스킬: " + "; ".join(f"'{n}' = {d}" for n, _, d in skills)
                f["parameters"]["properties"]["name"]["enum"] = [n for n, _, _ in skills]
            else:
                f["description"] += " (지금은 저장된 스킬이 없음)"
    return out


def record(text: str, calls, system: str, tools_: list[dict]) -> dict:
    asst: dict = {"role": "assistant", "content": ""}  # 도구가 필요 없으면 빈 대답 (대답은 대화 쪽에서 따로 함)
    if calls:
        asst["tool_calls"] = [{"type": "function", "function": {"name": n, "arguments": a}} for n, a in calls]
    return {"messages": [{"role": "system", "content": system}, {"role": "user", "content": text}, asst], "tools": tools_}


TODO = registry.get_group("todo")
TODO_TOOLS = OllamaRouter._tools(registry.schemas("todo"))


def records(text: str, calls, ctx: str, skills) -> list[tuple[str, dict]]:
    """한 문장 → 실제 라우터가 거치는 단계만큼 (router.two_stage)."""
    is_todo = bool(calls) and registry.get(calls[0][0]).group == "todo"
    hit = bool(re.search(TODO.keywords, text))
    out = []
    if is_todo or (hit and not calls):
        out.append(("2단계", record(text, calls, _group_system(TODO, ctx), TODO_TOOLS)))
    if not is_todo or not hit:
        first = [("todo", {"request": text})] if is_todo else calls
        out.append(("1단계", record(text, first, _router_system(ctx), stage1_tools(skills))))
    return out


WEIGHTS = {"organize": 8, "undo": 3, "download": 13, "watch": 9, "watch_status": 3, "capture": 5, "check": 4, "status": 3,
           "memory": 5, "skill": 7, "multi": 4, "todo": 11, "save": 3, "context": 12,
           "none_not_now": 9, "none_past": 6, "none_question": 7, "none_cannot": 6, "none_chat": 6, "none_todo": 4}
MAX_REPEAT = 2  # 같은 문장(글자까지 같은 것)은 최대 2번


def build(pool: list, n: int, held: bool) -> list[tuple[str, str, dict]]:
    by_kind: dict[str, list] = {}
    for x in pool:
        by_kind.setdefault(x[0], []).append(x)
    kinds = [k for k in WEIGHTS if k in by_kind or k in ("save", "context")]
    seen: Counter = Counter()
    rows: list[tuple[str, str, dict]] = []
    for _ in range(n * 60):
        if len(rows) >= n:
            break
        kind = R.choices(kinds, weights=[WEIGHTS[k] for k in kinds])[0]
        skills = R.sample(SKILLS, R.randint(0, 4))
        ctx = ""
        if kind == "save":
            text, calls = g_save(held)
        elif kind == "context":
            ctx, text, calls = g_context([x for x in pool if x[0] != "todo"], skills or SKILLS[:2], held)
        else:
            _, spec, tpl = R.choice(by_kind[kind])
            if "{s" in tpl and len(skills) < 2:
                skills = R.sample(SKILLS, 3)
            text, calls = fill(tpl, spec, skills)
        if any(n_ in ("run_skill", "delete_skill") for n_, _ in calls) and not any(a.get("name") in [s[0] for s in skills] for _, a in calls):
            continue  # 목록에 없는 스킬은 정답이 될 수 없음
        keep = [str(a[k]) for _, a in calls for k in ("course", "title", "task", "due") if a.get(k) and str(a[k]) in text]
        text = noisy(text, calls, keep)
        key = (ctx, text)
        if seen[key] >= MAX_REPEAT:
            continue
        seen[key] += 1
        rows += [(kind, stage, r) for stage, r in records(text, calls, ctx, skills)]
    return rows


def split(bench: set[str]) -> tuple[list, list, list[str]]:
    dropped, by = [], {}
    for x in cases.CASES:
        if in_bench(x[2], bench):
            dropped.append(x[2])
        else:
            by.setdefault((x[0], json.dumps(x[1], ensure_ascii=False) if x[1] else ""), []).append(x)
    train, val = [], []
    for xs in by.values():
        R.shuffle(xs)
        k = max(1, round(len(xs) * 0.12)) if len(xs) >= 5 else 0
        val += xs[:k]
        train += xs[k:]
    return train, val, dropped


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--val", type=float, default=0.08)
    a = ap.parse_args()
    bench = bench_skeletons()
    for name in ("AGAIN", "THANKS", "NOT_AGAIN", "WRONG_TIDY"):
        setattr(cases, name, [t for t in getattr(cases, name) if not in_bench(t, bench)])
    cases.ALSO = {k: [t for t in v if not in_bench(t, bench)] for k, v in cases.ALSO.items()}
    train_pool, val_pool, dropped = split(bench)
    print(f"문장 틀 {len(cases.CASES)}개: 학습 {len(train_pool)} / 검증 {len(val_pool)} / 벤치와 겹쳐 뺌 {len(dropped)}")
    print("  뺀 것:", " | ".join(dropped))
    nv = int(a.n * a.val)
    OUT.mkdir(exist_ok=True)
    for name, pool, n, held in (("train", train_pool, a.n - nv, False), ("val", val_pool, nv, True)):
        rows = build(pool, n, held)
        R.shuffle(rows)
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for _, _, r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
        got = Counter("도구 없음" if not r["messages"][2].get("tool_calls") else r["messages"][2]["tool_calls"][0]["function"]["name"]
                      for _, _, r in rows)
        print(f"\n{name} {len(rows)}개, 단계 {dict(Counter(s for _, s, _ in rows))}")
        print("  " + ", ".join(f"{k} {v}" for k, v in got.most_common()))


if __name__ == "__main__":
    main()
