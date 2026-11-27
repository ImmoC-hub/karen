"""라우터 파인튜닝용 데이터 생성 (PC에서 실행).

python finetune/gen_data.py --n 2500
→ finetune/data/train.jsonl, val.jsonl

- 도구 스키마와 시스템 프롬프트는 실제 Karen 코드(registry, router.SYSTEM)에서 그대로 가져온다
  → 학습과 실사용 입력이 같아짐. 도구를 바꾸면 다시 생성해서 재학습할 것.
- 정답은 템플릿으로 만들어서 100% 정확 (LLM이 라벨을 지어내지 않음).
- karen/bench.py 의 평가 문장은 학습 데이터에서 제외한다 (평가 오염 방지).
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from karen import registry, tools  # noqa: E402,F401
from karen.bench import CASES  # noqa: E402
from karen.config import load_config  # noqa: E402
from karen.router import SYSTEM  # noqa: E402

OUT = Path(__file__).resolve().parent / "data"
R = random.Random(0)

# ---------- 슬롯 ----------
cfg = load_config()
COURSE_FORMS: list[str] = []
for c in cfg.courses:
    COURSE_FORMS += [c.name, *c.aliases]
COURSE_FORMS += ["컴퓨터 구조", "시스템 프로그래밍", "객체지향 설계", "블록체인 개론", "블록체인 프로그래밍"]
UNKNOWN_COURSES = ["물리학", "선형대수", "운영체제", "데이터베이스", "인공지능", "확률통계"]  # 등록 안 된 과목도 말한 그대로
SKILL_POOL = [
    ("수업준비", "알고리즘 최신 자료 받고 다운로드 정리"),
    ("아침루틴", "모든 과목 최신 자료 받기"),
    ("시험모드", "시프 자료 전부 받고 정리"),
    ("주간정리", "다운로드 폴더 정리"),
    ("컴구복습", "컴구 자료 전부 받기"),
    ("과제준비", "객설 최신 자료 받고 정리"),
]


def course() -> str:
    return R.choice(UNKNOWN_COURSES) if R.random() < 0.08 else R.choice(COURSE_FORMS)


def week() -> int:
    return R.randint(1, 16)


def wk(w: int) -> str:
    return R.choice([f"{w}주차", f"{w}주차", f"{w}주", f"{w} 주차"])


END = ["해줘", "해 줘", "해", "해주세요", "좀 해줘", "부탁해", "해줄래", "", "하자"]
GET = ["받아줘", "다운받아줘", "다운로드해줘", "받아", "다운받아", "가져와줘", "받아 줄래", "다운해줘"]

# ---------- 의도별 생성기: (문장, [(도구, 인자)]) ----------


def g_organize():
    if R.random() < 0.45:
        c = course()
        t = R.choice([
            "{c} 자료 정리" + R.choice(END), "{c} 파일 정리" + R.choice(END), "다운로드에 있는 {c} 자료 옮겨줘",
            "{c} 강의자료 폴더로 옮겨줘", "{c} 거 다운로드 폴더에서 정리", "다운받은 {c} 파일 강의 폴더에 넣어줘",
            "{c} 자료들 제자리에 넣어줘",
        ]).format(c=c)
        return t, [("organize_files", {"course": c})]
    t = R.choice([
        "다운로드 정리" + R.choice(END), "다운로드 폴더 정리" + R.choice(END), "다운로드 폴더 좀 비워줘",
        "받은 파일들 강의 폴더로 옮겨줘", "다운로드 폴더 청소해줘", "다운받은 자료 정리" + R.choice(END),
        "파일 정리 좀", "다운로드 폴더 깔끔하게 해줘", "강의자료 분류해줘", "다운로드에 쌓인 거 정리해",
    ])
    return t, [("organize_files", {})]


def g_undo():
    t = R.choice([
        "방금 정리한 거 취소해줘", "정리 취소", "되돌려줘", "원래대로 돌려놔", "아까 옮긴 거 다시 돌려놔",
        "파일 정리 되돌리기", "방금 거 취소", "정리한 거 원위치", "실행 취소해줘", "옮긴 파일 다시 다운로드로",
    ])
    return t, [("undo_organize", {})]


def g_lms():
    c = course()
    r = R.random()
    src = R.choice(["사캠에서 ", "사이버캠퍼스에서 ", "LMS에서 ", "", "", ""])
    if r < 0.35:
        w = week()
        t = R.choice([
            f"{src}{c} {wk(w)} 자료 " + R.choice(GET), f"{c} {wk(w)} 강의자료 " + R.choice(GET),
            f"{src}{c} {wk(w)} pdf " + R.choice(GET), f"{wk(w)} {c} 자료 " + R.choice(GET),
        ])
        return t, [("lms_download", {"course": c, "week": w})]
    if r < 0.6:
        t = R.choice([
            f"{src}{c} 자료 전부 " + R.choice(GET), f"{c} 강의자료 다 " + R.choice(GET), f"{src}{c} 전체 주차 자료 " + R.choice(GET),
            f"{c} 자료 없는 거 다 " + R.choice(GET), f"{src}{c} 자료 몽땅 " + R.choice(GET),
        ])
        return t, [("lms_download", {"course": c, "all_weeks": True})]
    t = R.choice([
        f"{src}{c} 자료 " + R.choice(GET), f"{src}{c} 최신 강의자료 " + R.choice(GET), f"{c} 이번 주 자료 " + R.choice(GET),
        f"{src}{c} 새로 올라온 자료 " + R.choice(GET), f"{c} 강의자료 다운", f"{src}{c} 자료 있나 보고 받아줘",
    ])
    return t, [("lms_download", {"course": c})]


def g_cap_start():
    c = course()
    if R.random() < 0.4:
        w = week()
        t = R.choice([
            f"{c} {wk(w)} 캡처 시작", f"{c} {wk(w)} 강의 캡처 시작할게", f"{c} {wk(w)} 강의 화면 캡처해줘",
            f"{wk(w)} {c} 강의 들을 건데 캡처 켜줘",
        ])
        return t, [("start_lecture_capture", {"course": c, "week": w})]
    t = R.choice([
        f"{c} 강의 캡처 시작", f"{c} 들으면서 화면 찍어줘", f"{c} 수업 캡처해서 PDF로 만들어줘", f"{c} 강의 볼 건데 캡처해줘",
        f"지금부터 {c} 강의 화면 저장해줘", f"{c} 인강 캡처 켜", f"{c} 영상 슬라이드 캡처 시작해줘",
    ])
    return t, [("start_lecture_capture", {"course": c})]


def g_cap_stop():
    t = R.choice([
        "캡처 끝", "캡처 그만", "그만 찍어", "캡처 중지", "캡처 끝내고 PDF로 만들어줘", "강의 다 들었어 캡처 종료",
        "녹화 끝", "캡처 멈춰줘", "이제 PDF로 저장해줘", "화면 캡처 종료", "다 봤어 캡처 꺼줘",
    ])
    return t, [("stop_lecture_capture", {})]


WATCH = ["틀어줘", "틀어 줘", "봐줘", "재생해줘", "돌려줘", "틀어놔", "켜줘", "들어줘"]


def g_watch_start():
    c = course()
    args: dict = {"course": c}
    cap = R.random() < 0.25
    if R.random() < 0.35:
        w = week()
        args["week"] = w
        what = R.choice([f"{c} {wk(w)} 강의", f"{c} {wk(w)} 영상", f"{wk(w)} {c} 강의", f"{c} {wk(w)} 동영상"])
    else:
        what = R.choice([f"{c} 강의", f"{c} 영상", f"{c} 인강", f"{c} 동영상 강의", f"{c} 안 들은 강의", f"{c} 밀린 강의",
                         f"사캠 {c} 강의", f"{c} 출석 영상"])
    if cap:
        args["capture"] = True
        t = R.choice([f"{what} 캡처하면서 " + R.choice(WATCH), f"{what} " + R.choice(WATCH) + " 슬라이드도 캡처해줘",
                      f"{what} 틀고 PDF로 캡처해줘"])
    else:
        t = f"{what} " + R.choice(WATCH)
    return t, [("start_watch_lecture", args)]


def g_watch_status():
    t = R.choice(["강의 다 봤어?", "시청 상태", "시청 어디까지 됐어", "강의 몇 개 남았어", "영상 다 끝났어?", "인강 진행 상황 알려줘",
                  "틀어둔 강의 어떻게 됐어", "시청 상태 알려줘", "강의 몇 분 남았어", "아직 보고 있어?"])
    return t, [("watch_lecture_status", {})]


def g_watch_stop():
    t = R.choice(["시청 그만", "강의 그만 틀어", "영상 꺼줘", "시청 멈춰", "강의 재생 중지", "인강 그만 봐", "틀어둔 강의 꺼",
                  "시청 중지해줘", "강의 끄자", "영상 그만 돌려"])
    return t, [("stop_watch_lecture", {})]


def g_list():
    t = R.choice(["스킬 목록 보여줘", "내 스킬 뭐 있어", "저장된 루틴 알려줘", "무슨 스킬 있지", "스킬 리스트", "내가 만든 루틴 뭐였지",
                  "등록된 스킬 보여줘", "루틴 목록", "스킬 뭐뭐 만들어놨지", "저장해둔 거 뭐 있어", "스킬 확인"])
    return t, [("list_skills", {})]


def g_delete(skills):
    n = R.choice(skills)[0]
    t = R.choice([f"{n} 스킬 지워줘", f"{n} 삭제해줘", f"{n} 루틴 없애줘", f"{n} 스킬 이제 필요 없어 지워"])
    return t, [("delete_skill", {"name": n})]


def g_run(skills):
    n = R.choice(skills)[0]
    t = R.choice([f"{n} 스킬 실행해줘", f"{n} 루틴 돌려줘", f"{n} 실행", f"{n} 스킬 써줘", f"{n} 돌려"])
    return t, [("run_skill", {"name": n})]


STEP_PHRASES = [
    (lambda c: f"{c} 자료 받고", lambda c: ("lms_download", {"course": c})),
    (lambda c: f"{c} 자료 전부 받고", lambda c: ("lms_download", {"course": c, "all_weeks": True})),
    (lambda c: "다운로드 정리하고", lambda c: ("organize_files", {})),
    (lambda c: f"{c} 자료 정리하고", lambda c: ("organize_files", {"course": c})),
]


def g_save():
    trig = R.choice(["아침 루틴", "수업 시작", "공부 모드", "시험 준비", "주말 정리", "복습 모드", "등교", "과제 모드"])
    k = R.choice([2, 2, 3])
    picks = R.sample(STEP_PHRASES, k)
    cs = [course() for _ in picks]
    phrases = [p[0](c) for p, c in zip(picks, cs)]
    last = phrases[-1][:-1]  # 마지막 '고' 떼고 어미 붙이기: '받고'→'받아줘', '하고'→'해줘'
    phrases[-1] = last[:-1] + ("받아줘" if last.endswith("받") else "해줘")
    text_steps = " ".join(phrases)
    t = R.choice([f"앞으로 '{trig}'라고 하면 {text_steps}", f"{trig}라고 말하면 {text_steps}", f"'{trig}' 스킬 만들어줘. {text_steps}"])
    steps = []
    for p, c in zip(picks, cs):
        name, args = p[1](c)
        steps.append({"tool": name, "args": args})
    desc = text_steps
    return t, [("save_skill", {"name": trig.replace(" ", ""), "description": desc, "triggers": [trig], "steps": steps})]


def g_multi():
    c = course()
    t = R.choice([f"{c} 자료 받고 다운로드 정리도 해줘", f"사캠에서 {c} 자료 받은 다음에 다운로드 폴더 정리해"])
    return t, [("lms_download", {"course": c}), ("organize_files", {})]


NO_TOOL = [
    "오늘 날씨 어때", "점심 뭐 먹지", "음", "어...", "고마워", "넌 누구야", "이메일 좀 보내줘", "유튜브 틀어줘",
    "지금 몇 시야", "노래 추천해줘", "농담 하나 해봐", "알람 맞춰줘", "카톡 보내줘", "환율 알려줘", "그거 해줘",
    "아 잠깐만", "아니야 됐어", "배고프다", "내일 시험 잘 볼 수 있을까", "번역해줘",
    "오늘 일정 뭐 있어", "피곤하다", "버스 언제 와", "학식 메뉴 알려줘", "이 문제 풀어줘", "코드 짜줘",
    "음악 꺼줘", "볼륨 올려줘", "화면 밝기 낮춰", "컴퓨터 꺼줘", "택시 불러줘", "뉴스 읽어줘",
    "재밌는 얘기 해줘", "공부하기 싫다", "잘 자", "안녕", "뭐 할 수 있어", "도움말", "테스트", "아아 마이크 테스트",
    "성적 언제 나와", "등록금 얼마야", "친구한테 전화해줘", "사진 찍어줘", "와이파이 연결해줘", "메모 남겨줘",
]
NO_TOOL_REPLY = [
    "그건 아직 할 수 없어요. 강의자료 정리, 사이버캠퍼스 자료 다운로드, 강의 캡처, 강의 시청, 스킬 관리를 도와드릴 수 있어요.",
    "무엇을 도와드릴까요? 자료 정리, 자료 다운로드, 강의 캡처, 강의 시청 중에서 말씀해 주세요.",
]

# ---------- 음성 인식 오류 흉내 ----------
NOISE = [("자료", "자로"), ("해줘", "해져"), ("해줘", "해죠"), ("받아줘", "바다줘"), ("정리", "정니"), ("캡처", "캡쳐"),
         ("다운로드", "다운로두"), ("주차", "주 차"), ("스킬", "스킬을"), ("폴더", "폴더를"),
         ("틀어줘", "틀어져"), ("시청", "시정"), ("강의", "강이")]


def noisy(t: str, calls):
    """잡음을 넣고, 띄어쓰기를 지웠으면 정답 인자의 과목명도 똑같이 지운다 (말한 그대로 원칙)."""
    if R.random() < 0.25:
        a, b = R.choice(NOISE)
        t = t.replace(a, b, 1)
    if R.random() < 0.1:
        t = t.replace(" ", "")
        calls = [(n, _despace(a)) for n, a in calls]
    if R.random() < 0.1:
        t = R.choice(["음 ", "어 ", "카렌 ", "저기 "]) + t
    return t, calls


def _despace(a: dict) -> dict:
    a = json.loads(json.dumps(a, ensure_ascii=False))
    if isinstance(a.get("course"), str):
        a["course"] = a["course"].replace(" ", "")
    for st in a.get("steps", []):
        if isinstance(st.get("args", {}).get("course"), str):
            st["args"]["course"] = st["args"]["course"].replace(" ", "")
    return a


# ---------- 스키마 ----------

def tools_schema(skills: list[tuple[str, str]]) -> list[dict]:
    out = []
    for t in registry.all_tools():
        s = t.schema()
        if t.name == "run_skill":  # 실사용의 _run_skill_hook 과 같은 모양으로, 예시마다 다른 스킬 목록
            s = {"name": t.name, "description": t.description, "input_schema": json.loads(json.dumps(
                {"type": "object", "properties": t.parameters, "required": t.required}))}
            if skills:
                s["description"] += " 저장된 스킬: " + "; ".join(f"'{n}' = {d}" for n, d in skills)
                s["input_schema"]["properties"]["name"]["enum"] = [n for n, _ in skills]
            else:
                s["description"] += " (지금은 저장된 스킬이 없음)"
        out.append({"type": "function", "function": {"name": s["name"], "description": s["description"], "parameters": s["input_schema"]}})
    return out


def record(text: str, calls, skills) -> dict:
    if calls:
        asst = {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {"name": n, "arguments": a}} for n, a in calls]}
    else:
        asst = {"role": "assistant", "content": R.choice(NO_TOOL_REPLY)}
    return {"messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}, asst],
            "tools": tools_schema(skills)}


WEIGHTS = [(g_organize, 14), (g_undo, 6), (g_lms, 20), (g_cap_start, 10), (g_cap_stop, 7),
           (g_watch_start, 10), (g_watch_status, 4), (g_watch_stop, 4), (g_list, 3),
           ("delete", 4), ("run", 6), (g_save, 6), (g_multi, 4), ("none", 8)]
MAX_REPEAT = 3  # 같은 문장은 최대 3번까지 (스킬 목록 등 다른 맥락으로)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2500)
    ap.add_argument("--val", type=float, default=0.08)
    a = ap.parse_args()
    banned = {c[0].replace(" ", "") for c in CASES}
    gens, w = zip(*WEIGHTS)
    seen: dict[str, int] = {}
    rows: list[dict] = []
    tries = 0
    while len(rows) < a.n and tries < a.n * 50:
        tries += 1
        skills = R.sample(SKILL_POOL, R.randint(0, 4))
        g = R.choices(gens, weights=w)[0]
        if g in ("delete", "run") and not skills:
            skills = R.sample(SKILL_POOL, 2)
        if g == "delete":
            text, calls = g_delete(skills)
        elif g == "run":
            text, calls = g_run(skills)
        elif g == "none":
            text, calls = R.choice(NO_TOOL), []
        else:
            text, calls = g()
        if g != "none":
            text, calls = noisy(text, calls)
        key = text.replace(" ", "")
        if key in banned or seen.get(key, 0) >= MAX_REPEAT:
            continue
        seen[key] = seen.get(key, 0) + 1
        rows.append(record(text, calls, skills))
    R.shuffle(rows)
    nv = int(len(rows) * a.val)
    OUT.mkdir(exist_ok=True)
    for name, part in (("val", rows[:nv]), ("train", rows[nv:])):
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"train {len(rows) - nv} / val {nv} → {OUT}")
    for r in rows[:8]:
        u = r["messages"][1]["content"]
        tc = r["messages"][2].get("tool_calls")
        print(" ", u, "→", [(c["function"]["name"], c["function"]["arguments"]) for c in tc] if tc else "(답변)")


if __name__ == "__main__":
    main()
