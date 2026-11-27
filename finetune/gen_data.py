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
from karen.bench import CASES, CONTEXT_CASES  # noqa: E402
from karen.config import load_config  # noqa: E402
from karen.router import _router_system  # noqa: E402  (실사용과 같은 시스템 프롬프트 + '최근 대화' 형식)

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
        # 내가 직접 듣는 중 + 화면 찍기 = 캡처 (캐런이 강의를 '틀어 주는' start_watch_lecture와 구분)
        f"{c} 듣는 동안 화면 찍어줘", f"{c} 들을 테니까 화면 캡처해줘", f"지금 {c} 듣고 있는데 슬라이드 좀 찍어줘",
        f"{c} 수업 들으면서 캡처 켜줘", f"{c} 보는 중이니까 화면만 저장해줘", f"내가 {c} 들을게 넌 화면 찍어",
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
    # 잡담·감정
    "오늘 너무 힘들다", "요즘 잠을 못 자", "심심해", "기분 좋다", "우울해", "졸려 죽겠다", "과제 드디어 끝냈다",
    "주말에 뭐 하지", "저녁 뭐 먹을까", "커피 마실까", "운동 해야 되는데", "집에 가고 싶다", "오늘 비 온대",
    "너 이름이 뭐야", "넌 몇 살이야", "캐런 너 귀엽다", "칭찬해줘", "응원해줘", "위로해줘", "나 잘하고 있는 걸까",
    "아 망했다", "헐 대박", "좋은 아침", "다녀올게", "나 왔어", "잘 있었어?", "오늘 하루 어땠어", "보고 싶었어",
    "됐어 그만", "아무것도 아니야", "잠깐만 기다려", "혼잣말이야", "미안 잘못 불렀어", "알겠어", "오케이", "응",
    # 일반 질문 (도구 없음)
    "자바 상속이 뭐야", "재귀 함수 설명해줘", "블록체인이 뭐야", "오늘 무슨 요일이야", "포인터가 뭐야",
    "시간 복잡도 쉽게 설명해줘", "영어 단어 하나 알려줘", "집중 잘 되는 방법 있어?", "공부 계획 어떻게 세워",
    "캐시 메모리가 뭐야", "해시 함수가 뭐야", "좋은 노트 정리법 알려줘", "시험 공부 어떻게 해",
    # 헷갈리는 말: 도구 단어가 들어가지만 시키는 말이 아님
    "어제 강의 정리 하나도 못 했어", "사캠 비밀번호 바꿨어", "캡처 기능 진짜 편하다", "다운로드 폴더가 뭐야",
    "컴구 시험 언제더라", "블체프 교수님 좋으시다", "강의 보다가 졸았어", "자료 정리하는 거 귀찮다",
    "오늘 시프 수업 너무 길었어", "스킬이 뭐야", "캡처한 PDF 잘 나왔더라", "강의 다 들어서 뿌듯해",
    "다운로드 속도 왜 이렇게 느리지", "객설 과제 마감 언제지", "알고리즘 몇 주차까지 했더라", "사캠 접속이 잘 안 되네",
    "영상 강의 너무 지루해", "아까 받은 자료 좋더라", "알고리즘 너무 어려워", "컴구 교수님 말 빠르다",
    "강의자료 언제 올라오려나", "정리는 나중에 할래", "캡처는 안 해도 돼", "오늘은 강의 안 볼래",
]
NO_TOOL_PRE = ["", "", "", "아 ", "음 ", "캐런 ", "야 ", "근데 ", "진짜 "]
NO_TOOL_POST = ["", "", "", "ㅋㅋ", "..", "~", "ㅠㅠ", "?"]


def g_none():
    t = R.choice(NO_TOOL)
    return (R.choice(NO_TOOL_PRE) + t + R.choice(NO_TOOL_POST)).strip(), []


# ---------- 이전 대화가 있을 때 (convo.context_text() 형식) ----------
DONE_LINE = {
    "organize_files": lambda a: f"파일 {R.randint(1, 6)}개를 강의 폴더에 정리해 뒀어요:",
    "undo_organize": lambda a: f"파일 {R.randint(1, 6)}개를 다운로드 폴더로 되돌려 놨어요.",
    "lms_download": lambda a: f"{a.get('course', '')} 자료 {R.randint(1, 4)}개를 받아 왔어요:".strip(),
    "start_lecture_capture": lambda a: f"{a.get('course', '')} 캡처를 시작했어요. 끝나면 '캡처 끝'이라고 말해주세요.",
    "stop_lecture_capture": lambda a: f"다 됐어요! 장면 {R.randint(8, 40)}장을 PDF로 묶어 뒀어요:",
    "start_watch_lecture": lambda a: f"{a.get('course', '')} 미완료 영상을 틀기 시작할게요.",
    "watch_lecture_status": lambda a: f"{R.randint(1, 5)}개 중 {R.randint(0, 4)}개 봤어요.",
    "stop_watch_lecture": lambda a: "강의 재생을 멈췄어요.",
    "list_skills": lambda a: "스킬 '수업준비': 알고리즘 최신 자료 받고 다운로드 정리",
}
CHAT_PAIRS = [
    ("오늘 너무 피곤하다", "많이 피곤하셨군요. 잠깐 쉬어 가는 건 어때요?"),
    ("안녕", "안녕하세요! 무엇을 도와드릴까요?"),
    ("심심해", "그럼 잠깐 산책이라도 다녀오는 건 어때요?"),
    ("과제 끝났다", "와, 고생 많으셨어요!"),
]
AGAIN = ["그거 다시 해줘", "한 번 더 해줘", "다시 해줘", "방금 거 또 해줘", "그거 한 번만 더", "똑같이 다시"]
ALSO = ["{c}도 해줘", "{c}도", "{c}도 부탁해", "이번엔 {c}", "{c} 것도 해줘"]
ALSO_LMS = ["{c}도 받아줘", "{c} 자료도 받아줘", "{c}도 다운받아줘"]
THANKS = ["고마워", "잘했어", "오 빠르다", "알겠어", "좋아", "굿", "고마워 잘했어", "오 깔끔하네", "됐다", "수고했어", "땡큐"]
SINGLE_GENS = None  # main에서 채움 (함수 정의 순서 때문)


def ctx_line(user: str, calls) -> str:
    if not calls:
        return f"사용자: {user}"
    n, a = calls[0]
    done = DONE_LINE.get(n, lambda a: "완료했어요.")(a)
    return f"사용자: {user}\n캐런: [{n} 완료] {done}"


def g_context():
    """(최근 대화, 문장, 정답 호출)."""
    r = R.random()
    if r < 0.15:  # 앞은 잡담, 지금은 명령 → 평소대로
        u, a = R.choice(CHAT_PAIRS)
        t, calls = R.choice(SINGLE_GENS)()
        return f"사용자: {u}\n캐런: {a}", t, calls
    prev_t, prev = R.choice(SINGLE_GENS)()
    ctx = ctx_line(prev_t, prev)
    name, args = prev[0]
    if r < 0.40:  # "그거 다시" → 같은 호출
        return ctx, R.choice(AGAIN), prev
    if r < 0.60 and "course" in args and name in ("lms_download", "organize_files", "start_watch_lecture", "start_lecture_capture"):
        c = course()
        pool = ALSO_LMS if name == "lms_download" else ALSO
        return ctx, R.choice(pool).format(c=c), [(name, {"course": c})]
    if r < 0.85:  # 고맙다·감탄 → 예전 명령을 다시 부르면 안 됨
        return ctx, R.choice(THANKS) + R.choice(["", "", "!", "ㅋㅋ"]), []
    t, calls = R.choice(SINGLE_GENS)()  # 앞 작업과 상관없는 새 명령
    return ctx, t, calls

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


def record(text: str, calls, skills, context: str = "") -> dict:
    if calls:
        asst = {"role": "assistant", "content": "", "tool_calls": [
            {"type": "function", "function": {"name": n, "arguments": a}} for n, a in calls]}
    else:
        # 도구가 필요 없으면 빈 대답: 대답은 대화 모델이 따로 하므로, 라우터는 아무것도 안 만드는 게 가장 빠름
        asst = {"role": "assistant", "content": ""}
    return {"messages": [{"role": "system", "content": _router_system(context)}, {"role": "user", "content": text}, asst],
            "tools": tools_schema(skills)}


WEIGHTS = [(g_organize, 14), (g_undo, 6), (g_lms, 20), (g_cap_start, 12), (g_cap_stop, 7),
           (g_watch_start, 10), (g_watch_status, 4), (g_watch_stop, 4), (g_list, 3),
           ("delete", 4), ("run", 6), (g_save, 6), (g_multi, 4), (g_none, 26), ("context", 14)]
MAX_REPEAT = 3  # 같은 문장은 최대 3번까지 (스킬 목록 등 다른 맥락으로)


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=3000)
    ap.add_argument("--val", type=float, default=0.08)
    a = ap.parse_args()
    global SINGLE_GENS
    SINGLE_GENS = [g_organize, g_lms, g_lms, g_cap_start, g_cap_stop, g_watch_start, g_watch_status, g_watch_stop, g_list]
    banned = {c[0].replace(" ", "") for c in CASES} | {c[1].replace(" ", "") for c in CONTEXT_CASES}
    gens, w = zip(*WEIGHTS)
    seen: dict[str, int] = {}
    rows: list[dict] = []
    kinds: dict[str, int] = {}
    tries = 0
    while len(rows) < a.n and tries < a.n * 50:
        tries += 1
        skills = R.sample(SKILL_POOL, R.randint(0, 4))
        g = R.choices(gens, weights=w)[0]
        if g in ("delete", "run") and not skills:
            skills = R.sample(SKILL_POOL, 2)
        context = ""
        if g == "delete":
            text, calls = g_delete(skills)
        elif g == "run":
            text, calls = g_run(skills)
        elif g == "context":
            context, text, calls = g_context()
        else:
            text, calls = g()
        if g not in (g_none, "context"):
            text, calls = noisy(text, calls)
        key = (context[:40] if g == "context" else "") + text.replace(" ", "")
        if text.replace(" ", "") in banned or seen.get(key, 0) >= MAX_REPEAT:
            continue
        seen[key] = seen.get(key, 0) + 1
        kind = "context" if g == "context" else ("none" if not calls else "tool")
        kinds[kind] = kinds.get(kind, 0) + 1
        rows.append(record(text, calls, skills, context))
    R.shuffle(rows)
    nv = int(len(rows) * a.val)
    OUT.mkdir(exist_ok=True)
    for name, part in (("val", rows[:nv]), ("train", rows[nv:])):
        with open(OUT / f"{name}.jsonl", "w", encoding="utf-8") as f:
            for r in part:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"train {len(rows) - nv} / val {nv} → {OUT}")
    print("구성:", ", ".join(f"{k} {v} ({v / len(rows):.0%})" for k, v in sorted(kinds.items())))
    for r in rows[:12]:
        sysmsg = r["messages"][0]["content"]
        ctx = sysmsg.split("\n")[-1] if "최근 대화" in sysmsg else ""
        u = r["messages"][1]["content"]
        tc = r["messages"][2].get("tool_calls")
        print(" ", (f"[앞: {ctx}] " if ctx else "") + u, "→",
              [(c["function"]["name"], c["function"]["arguments"]) for c in tc] if tc else "(도구 없음)")


if __name__ == "__main__":
    main()
