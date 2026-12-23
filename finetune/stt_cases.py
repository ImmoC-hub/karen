"""음성 인식 오류가 섞인 도구 호출 예시 200개 (클로드가 하나씩 직접 씀, 도구 고르기만).

  python finetune/stt_cases.py     # 검사하고 → data/tool_stt.jsonl

gen_data.py 의 틀·자동 오타와 달리 문장마다 다른 오류를 넣었다: 비슷한 소리, 띄어쓰기, 끊기거나 되풀이한 말, 고쳐 말하기.
정답 규칙은 실제 라우터와 같다
- 과목(course)과 할 일 이름(task·title)은 잘못 들렸어도 '들은 글자 그대로' (진짜 이름 찾기는 코드가 함).
- 주차는 숫자로, 스킬 이름은 저장된 이름으로, 고쳐 말했으면 마지막에 말한 것으로.
기록 형식은 train.jsonl 과 같다 (할 일은 1·2단계로 나뉘어 줄 수가 200보다 조금 많음).
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gen_data as g  # noqa: E402
from check_data import problems  # noqa: E402
from karen import guard, skills as saved_skills  # noqa: E402
from karen.router import Call  # noqa: E402

CASES: list[tuple[str, list[tuple[str, dict]], str]] = []  # (들린 말, 정답 호출, 앞 대화)


def add(text: str, *calls: tuple[str, dict], ctx: str = "") -> None:
    CASES.append((text, list(calls), ctx))


def _call(name: str):
    return lambda **a: (name, a)


tidy, undo, down, watch, watched, capture, check, status, remember, forget, run, save, skills, unskill = map(_call, (
    "organize_files", "undo_organize", "lms_download", "start_watch_lecture", "watch_lecture_status", "capture_lecture_week",
    "lms_check", "karen_status", "remember", "forget", "run_skill", "save_skill", "list_skills", "delete_skill"))
new, todos, done, edit, remove = map(_call, ("add_todo", "list_todos", "complete_todo", "update_todo", "delete_todo"))

# ── 다운로드 정리 (18) ────────────────────────────────────────
add("다운로드 폴더 정리 쫌 해 도", tidy())
add("다운노드에 싸인 강의 자료 분류 좀 해 줘", tidy())
add("따운로드 폴더 싹 다 치어 줘", tidy())
add("다운 로드 폴 더 청소 한번 하자", tidy())
add("바다 놓은 강의 파일들 과목 별로 나나 줘", tidy())
add("다운로드 폴더가 터질라 그래 강의 파일 좀 옴겨 놔", tidy())
add("내려바든 피디에프들 제 자리에 너어 줘", tidy())
add("그 어 다운로드 거기 막 쌓인 거 있잖아 그거 정리 좀", tidy())
add("파일 정리 파일 정리 한번 돌려 봐", tidy())
add("다운로드 폴도 강의자료 과목 폴더로 싹 보내 조", tidy())
add("다운로드에 있는 컴고 파일만 옮겨 줄래", tidy(course="컴고"))
add("쉬프 받아 둔 거 강의 폴더에다 너 놔", tidy(course="쉬프"))
add("다운로드에서 알고리듬 것만 골라서 정니해", tidy(course="알고리듬"))
add("불체프 피피티 다운로드 폴더에 이쓸 텐데 제자리로 좀", tidy(course="불체프"))
add("인구 아니 인고 파일들만 다운로드에서 빼서 정리해 줘", tidy(course="인고"))
add("내려받은 객 지설 자료 폴더에 넣어 나", tidy(course="객 지설"))
add("운체 강이자료 다운로드에 굴러다니는데 좀 치워 줘", tidy(course="운체"))
add("다 말고 디비 꺼만 다운로드에서 정리해 줘바", tidy(course="디비"))

# ── 정리 되돌리기 (8) ─────────────────────────────────────────
add("방금 옴긴 파일들 도로 갖다 나", undo())
add("아까 정리한 거 업던 걸로 해 줘", undo())
add("정리 하기 전으로 돌려 나 줘", undo())
add("파일들 다시 다운로드 폴더로 보네 줘", undo())
add("어 어 아니야 그거 옮기면 안 돼 원상복귀 시켜", undo())
add("방금 파일 옮긴 거 취소오 취소해 줘", undo())
add("정니한 거 물러 빨리", undo())
add("마지막에 정리한 거 원 위치 시켜 조", undo())

# ── 사캠 자료 받기 (36) ───────────────────────────────────────
add("컴꾸 자료 좀 내려바다 줘", down(course="컴꾸"))
add("쉬프 새로 올라온 자료 이쓰면 받아 줘", down(course="쉬프"))
add("사 캠 가서 블채프 자료 좀 챙겨 와", down(course="블채프"))
add("알고리츰 이번 주 피피티 바다 놔", down(course="알고리츰"))
add("객지썰 강의 노트 사캠에서 다운해 줄레", down(course="객지썰"))
add("불개론 수업 차료 다운로드 부탁캐", down(course="불개론"))
add("교수님이 잉고 자료 올리셔때 받아 줘", down(course="잉고"))
add("이따 운영 체제 수업인데 자료 좀 받아 줄 쑤 있어", down(course="운영 체제"))
add("싸캠에서 컴내 강의자료 가져와", down(course="컴내"))
add("시스템 프로 그래밍 최신 자료만 다운 바다 줘", down(course="시스템 프로 그래밍"))
add("내일 공부하게 선대 자료 미리 바다 둬", down(course="선대"))
add("이산 수악 자료 사이버 캠퍼스에서 좀 가꼬 와", down(course="이산 수악"))
add("컴구 자료 아 아니 시프 자료 내려받아 줘", down(course="시프"))
add("블체프 말고 블게론 거 받아 줘", down(course="블게론"))
add("컴 구조 자료 컴 구조 자료 받아 줘", down(course="컴 구조"))
add("그 뭐더라 그 자구 자료 사캠에서 좀 받아", down(course="자구"))
add("쉬프 십이 쭈차 자료 내려받아 줘", down(course="쉬프", week=12))
add("컴구 팔주 차 피피티 가저와", down(course="컴구", week=8))
add("알고리듬 5주자 아니 6주차 자료 받아 줘", down(course="알고리듬", week=6))
add("객채지향 삼 주차 것만 다운해 줘", down(course="객채지향", week=3))
add("나 블체프 구 주차 수업 빠져꺼든 자료 좀 바다 줘", down(course="블체프", week=9))
add("인고 열 한 번째 주 강이자료 받아 줄래", down(course="인고", week=11))
add("불개론 이 주차 피디에프 사캠에서 챙겨 조", down(course="불개론", week=2))
add("십사 주차 운체 자료 내려 받아 놔", down(course="운체", week=14))
add("디비 7주차 자료가 업네 받아 줘", down(course="디비", week=7))
add("확통 전체 말고 4 주차 자료만 내려받아", down(course="확통", week=4))
add("시험 기가니까 컴고 자료 전부 내려받아 줘", down(course="컴고", all_weeks=True))
add("객 지설 자료 처음부터 끄까지 다 바다 줘", down(course="객 지설", all_weeks=True))
add("알골 자료 몽땅 바다 놔", down(course="알골", all_weeks=True))
add("블체프 모든 주차 자료 가저와 줘", down(course="블체프", all_weeks=True))
add("씨프 빠진 자료 업게 싹 다 받아 도", down(course="씨프", all_weeks=True))
add("소공 피피티 전 주차 꺼 다 내려받아", down(course="소공", all_weeks=True))
add("싸캠에서 강의자료 좀 내려바다 줘", down())
add("이번 쭈 강의자료 과목마다 다 챙겨 줘", down())
add("전 꽈목 최신 자료 내려받아 나 줘", down())
add("수업 자료 새로 나온 거 이쓰면 내려받아 줄래", down())

# ── 강의 틀기 (20) ────────────────────────────────────────────
add("컴꾸 인강 좀 돌려 조", watch(course="컴꾸"))
add("쉬프 안 본 강이 재생해 줘", watch(course="쉬프"))
add("불체프 출석해야 되니까 영상 트러 놔", watch(course="불체프"))
add("알고리즘 강의 니가 대신 쫌 들어 줘", watch(course="알고리즘"))
add("객지설 밀린 영산 처리해 줘", watch(course="객지설"))
add("인꼬 동영상 강의 켜 나 줘 나 밥 먹고 올께", watch(course="인꼬"))
add("사캠 드러가서 블 개론 강의 재생 좀", watch(course="블 개론"))
add("운체 틀지 말고 디비 강의 트러 줘", watch(course="디비"))
add("컴네 강 강의 그 안 본 거 틀어 줘", watch(course="컴네"))
add("정보 보호 출석 영상 자동으로 바 줘", watch(course="정보 보호"))
add("쉬프 십 주차 강의 돌려 줘", watch(course="쉬프", week=10))
add("육 주차 컴구 영상 켜 조", watch(course="컴구", week=6))
add("블채프 11쭈차 인강 대신 봐 줘", watch(course="블채프", week=11))
add("알고리즘 3주차 말고 4주차 강이 재생해 줘", watch(course="알고리즘", week=4))
add("객지설 다섯 번째 주 꺼 출석해야 돼 틀어 줘", watch(course="객지설", week=5))
add("불개론 구주 차 동영상 재생 부탁캐", watch(course="불개론", week=9))
add("아직 안 본 강이 이쓰면 전부 다 트러 줘", watch())
add("나 잘 꺼니까 강의 영상 틀어 놔 조", watch())
add("인강 밀린 거 니가 다 바 줘", watch())
add("오늘까지인 강의 영상 트러 놔 줘", watch())

# ── 시청 상태 (8) ─────────────────────────────────────────────
add("강의 어디까지 봐써", watched())
add("틀어 논 영상 얼마나 나마써", watched())
add("지금 몇 번 째 강의 보고 이써", watched())
add("인강 다 끈났나", watched())
add("영상 시청 진행률 좀 알려 조", watched())
add("아까 트러 둔 강의 다 봤나 확인 좀", watched())
add("강의 재생 잘 되고 인나", watched())
add("시청 끝나려면 아직 머러써", watched())

# ── 강의 캡처 (12) ────────────────────────────────────────────
add("컴구 칠 주차 영상 캡쳐해 줘", capture(course="컴구", week=7))
add("쉬프 13주차 강의 슬라이드 피디에프로 만드러 줘", capture(course="쉬프", week=13))
add("이 주차 알고리듬 강의 갭처 부탁해", capture(course="알고리듬", week=2))
add("불체프 십오 주차 영상 화면 찌거서 피디에프로 묶어 줘", capture(course="불체프", week=15))
add("객지설 8주차 캡처뽄 하나 만들어 줘", capture(course="객지설", week=8))
add("인고 4주차 말고 5 주차 캡쳐해 조", capture(course="인고", week=5))
add("틀지는 말고 블개론 삼 쭈차 캡처만 해 줘", capture(course="블개론", week=3))
add("운체 열 두 번째 주 영상 캡처 떠 줘", capture(course="운체", week=12))
add("컴네 육주차 영상 장면들 캡처해서 폴더에 너 줘", capture(course="컴네", week=6))
add("디비 디비 9주차 그거 캡처 좀 해 줘", capture(course="디비", week=9))
add("씨프 영상 캡쳐해 줘", capture(course="씨프"))
add("컴고 강의 캡처본 만드러 놔", capture(course="컴고"))

# ── 사캠 확인 · 현황 (14) ─────────────────────────────────────
add("싸캠 확인 쫌 해 줘", check())
add("사이버 캠퍼스에 새로 뜬 거 인나 봐 줘", check())
add("사켐 한번 훌터 줘 확인 좀", check())
add("새 과제 올라완는지 사캠 확인해 조", check())
add("사 캠에 새 공지 인는지 봐 줘", check())
add("오늘 사캠 체크 안 해찌 한번 체크해 줘", check())
add("사캠 사캠 그 새 소식 확인", check())
add("사이버캠퍼스 전체 점검 함 해 줘", check())
add("너 지금 모 하는 중이야", status())
add("현항 보고 해 줘", status())
add("지금 무슨 작업 도라가고 이써", status())
add("시킨 거 어떠케 돼 가", status())
add("작업 진행 상왕 보고해 봐", status())
add("캡쳐하던 거 얼마나 돼써", status())

# ── 기억 (10) ─────────────────────────────────────────────────
add("나 수욜마다 동아리 인는 거 기억캐 둬", remember(fact="사용자는 수요일마다 동아리가 있음"))
add("내 생일 십일 월 이 일이야 기억해 조", remember(fact="사용자 생일은 11월 2일"))
add("나 오이 못 멍는 거 외어 둬", remember(fact="사용자는 오이를 못 먹음"))
add("나 버스 타고 통학 하니까 기억해 나", remember(fact="사용자는 버스로 통학함"))
add("우리 집 고양이 이르미 보리야 기억해", remember(fact="사용자 고양이 이름은 보리"))
add("금요일은 그 뭐냐 공강 공강이라고 기억해 줘", remember(fact="사용자는 금요일이 공강임"))
add("동아리 얘기 기억칸 거 지어 줘", forget(keyword="동아리"))
add("내 생일 기억해 둔 거 이저버려", forget(keyword="생일"))
add("오이 못 먹는다는 거 이제 잊어 조", forget(keyword="오이"))
add("고양이 이름 기억한 거 지워 져", forget(keyword="고양이"))

# ── 스킬 (20) ─────────────────────────────────────────────────
add("수업 쭌비 스킬 켜 줘", run(name="수업준비"))
add("아침 정검 루틴 시작해 줘", run(name="아침점검"))
add("시험 모두 스킬 한번 돌려 줘", run(name="시험모드"))
add("주간 정니 루틴 지금 좀 돌려 줘", run(name="주간정리"))
add("복씁 모드 스킬 실행 부탁캐", run(name="복습모드"))
add("시험모드 말고 과재준비 스킬 돌려 줘", run(name="과제준비"))
add("출석 채크 루틴 실행해 조", run(name="출석체크"))
add("도서간 스킬 켜 줘", run(name="도서관"))
add("주간 정리 스킬 삭제해 줄레", unskill(name="주간정리"))
add("복습 모드 루틴 이제 안 써 업애 줘", unskill(name="복습모드"))
add("하교 스킬 이제 피료 없어 지어 줘", unskill(name="하교"))
add("저장해 둔 출석채크 스킬 삭제 부탁해", unskill(name="출석체크"))
add("저장해 둔 스킬 보여 조", skills())
add("나 스킬 모모 만들어찌", skills())
add("루틴 목녹 좀 읽어 줘", skills())
add("등록된 스킬 다 말해 바", skills())
add("앞으로 자습 시작이라고 말하면 컴꾸 자료 받고 다운로드 정니해 줘",
    save(name="자습시작", description="컴꾸 자료 받기, 다운로드 정리", triggers=["자습 시작"],
         steps=[{"tool": "lms_download", "args": {"course": "컴꾸"}}, {"tool": "organize_files", "args": {}}]))
add("이제 내가 퇴근 하면 사캠 확인하고 알고리즘 강의 트러 줘",
    save(name="퇴근", description="사캠 확인, 알고리즘 강의 틀기", triggers=["퇴근"],
         steps=[{"tool": "lms_check", "args": {}}, {"tool": "start_watch_lecture", "args": {"course": "알고리즘"}}]))
add("쉬프 자료 전부 받고 다운로드 정리하는 거 이걸 기말 대비 스킬로 저장해 조",
    save(name="기말대비", description="쉬프 자료 전부 받기, 다운로드 정리", triggers=["기말 대비"],
         steps=[{"tool": "lms_download", "args": {"course": "쉬프", "all_weeks": True}}, {"tool": "organize_files", "args": {}}]))
add("한 주 시작 스킬 하나 만드러 줘 다운로드 정리하고 사캠 확인해 줘",
    save(name="한주시작", description="다운로드 정리, 사캠 확인", triggers=["한 주 시작"],
         steps=[{"tool": "organize_files", "args": {}}, {"tool": "lms_check", "args": {}}]))

# ── 두 가지 일 (8) ────────────────────────────────────────────
add("컴고 자료 내려받고 다운로드 폴더도 정니해 줘", down(course="컴고"), tidy())
add("쉬프 자료랑 불체프 자료 받아 조", down(course="쉬프"), down(course="불체프"))
add("다운로드 치우고 나서 객지썰 영상 재생해 줘", tidy(), watch(course="객지썰"))
add("알고리듬 7주차 자료 받고 그 강의도 트러 줘", down(course="알고리듬", week=7), watch(course="알고리듬", week=7))
add("사캠 확인하고 그다음에 다운로드 폴더 정리까지 해 도", check(), tidy())
add("인고 삼 주차 영상 캡쳐하고 자료도 받아 줘", capture(course="인고", week=3), down(course="인고", week=3))
add("운체 강의 틀고 디비 강의도 이어서 트러 줘", watch(course="운체"), watch(course="디비"))
add("방금 정리한 거 되돌리고 불개론 것만 다시 정니해 줘", undo(), tidy(course="불개론"))

# ── 할 일 (36) ────────────────────────────────────────────────
add("할 일에 빨레 추가해 줘", new(title="빨레"))
add("치과 예약 할일로 저거 줘", new(title="치과 예약"))
add("투 두에 교재 주문 너어 줘", new(title="교재 주문"))
add("하릴에 방 청소 추가해 조", new(title="방 청소"))
add("할 일 하나 추가 그 택배 보내기", new(title="택배 보내기"))
add("금요일가지 독후감 할 일에 추가해 줘", new(title="독후감", due="금요일"))
add("할 일에 월세 보내기 너 줘 마감은 모레", new(title="월세 보내기", due="모레"))
add("내일 밤 11시까지 쉬프 실습 제출 투두에 적어 나", new(title="쉬프 실습 제출", due="내일 밤 11시"))
add("다음 주 월요일까지 자소서 쓰기 해야 대 할 일에 올려 줘", new(title="자소서 쓰기", due="다음 주 월요일"))
add("하릴 추가해 줘 이번 주 토요일까지 선물 사기", new(title="선물 사기", due="이번 주 토요일"))
add("조별 과제 회의 할 일로 적어 줘 내일 아니 모레까지", new(title="조별 과제 회의", due="모레"))
add("중요한 거야 오늘 저녁 6시까지 장학금 신청 할 일에 너어 줘", new(title="장학금 신청", due="오늘 저녁 6시", priority="높음"))
add("할 일 몽록 읽어 줘", todos())
add("나 하릴 뭐 나마써", todos())
add("투두 쫌 보여 조", todos())
add("오늘 할 일 모 있어", todos(when="오늘"))
add("내일 마감인 거 모야", todos(when="내일"))
add("이번 쭈 마감인 거 알려 도", todos(when="이번 주"))
add("다음 주까지 할 일 보여 조바", todos(when="다음 주"))
add("마감 지난 거 이써", todos(when="지난 것"))
add("끈낸 것도 포함해서 할 일 보여 줘", todos(include_done=True))
add("빨래 다 해써 할 일에서 체크해 줘", done(task="빨래"))
add("할 일 중에 컴꾸 hw3 끈냈어", done(task="컴꾸 hw3"))
add("투두에서 은행 가기 완뇨 처리해 줘", done(task="은행 가기"))
add("장보기 말고 방 청소 할 일 완료로 해 조", done(task="방 청소"))
add("영어 단어 외우기 해쓰니까 하릴 완료 표시", done(task="영어 단어 외우기"))
add("독후감 마감 일요일로 미러 줘", edit(task="독후감", due="일요일"))
add("알고리듬 과제 마감 내일로 당겨 조", edit(task="알고리듬 과제", due="내일"))
add("할 일 노트북 수리 마감일은 업애 줘", edit(task="노트북 수리", due="없음"))
add("발표 자료 만들기 할 일 진행 쭝으로 바꿔 줘", edit(task="발표 자료 만들기", status="진행 중"))
add("할 일 이력서 고치기 우선 순위 높여 조", edit(task="이력서 고치기", priority="높음"))
add("할 일 장보기 이름을 마트 가기로 바까 줘", edit(task="장보기", title="마트 가기"))
add("헬쓰장 등록 할 일 지어 줘", remove(task="헬쓰장 등록"))
add("투두에 인는 교재 주문 삭제해 줘", remove(task="교재 주문"))
add("선물 사기 안 하기로 해써 할 일에서 빼 조", remove(task="선물 사기"))
add("하릴에서 치과 예약 빼 줘", remove(task="치과 예약"))

# ── 앞 대화를 이어받는 말 (10) ────────────────────────────────
_DOWN = "사용자: {0} 자료 받아 줘\n캐런: [lms_download 완료] {0} 자료 3개 받아 왔어:"
_TIDY = "사용자: 다운로드 폴더 정리해 줘\n캐런: [organize_files 완료] 파일 4개를 강의 폴더에 정리해 뒀어:"
_WATCH = "사용자: {0} 강의 틀어 줘\n캐런: [start_watch_lecture 완료] {0} 미완료 영상을 틀기 시작할게."
add("쉬프도 바다 줘", down(course="쉬프"), ctx=_DOWN.format("컴구"))
add("이버넨 불개론 자료", down(course="불개론"), ctx=_DOWN.format("알고리즘"))
add("그거 5주차 것도 바다 줘", down(course="객지설", week=5), ctx=_DOWN.format("객지설"))
add("어 잘못 옴겼네 돌려 나", undo(), ctx=_TIDY)
add("그거 다시 되돌려 조", undo(), ctx=_TIDY)
add("디비도 트러 줘", watch(course="디비"), ctx=_WATCH.format("운체"))
add("얼마나 봐써", watched(), ctx=_WATCH.format("블체프"))
add("컴고", down(course="컴고"), ctx="사용자: 자료 좀 받아 줄래\n캐런: 어느 과목 자료 받아 줄까?")
add("알고리듬으로 해 조", watch(course="알고리듬"), ctx="사용자: 강의 틀어야 되는데\n캐런: 어느 과목 강의 틀어 줄까?")
add("어 어 해 조", tidy(), ctx="사용자: 파일 정리할까\n캐런: 다운로드 폴더 정리해 줄까?")


class _Skill:
    def __init__(self, name: str, trigger: str, description: str):
        self.name, self.triggers, self.description = name, [trigger], description


def pick_skills(calls) -> list:
    """예시마다 다른 스킬 목록. 정답에 나온 스킬은 꼭 넣는다."""
    need = [s for s in g.SKILLS for n, a in calls if n in ("run_skill", "delete_skill") and s[0] == a["name"]]
    rest = [s for s in g.SKILLS if s not in need]
    out = need + g.R.sample(rest, g.R.randint(1, 3))
    g.R.shuffle(out)
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    old = {json.loads(ln)["messages"][1]["content"] for p in ("train", "val") for ln in open(g.OUT / f"{p}.jsonl", encoding="utf-8")}
    bench, bad, seen, rows = g.bench_skeletons(), [], set(), []
    for raw, calls, ctx in CASES:
        text = guard.fix_typos(raw)  # 실사용도 라우터에 넣기 전에 고침
        picked = pick_skills(calls)
        if (text, ctx) in seen:
            bad.append((raw, "같은 문장이 두 번"))
        seen.add((text, ctx))
        if not ctx and g.in_bench(text, bench):
            bad.append((raw, "벤치와 겹침"))
        if not ctx and text in old:
            bad.append((raw, "기존 학습 데이터에 있음"))
        saved_skills.load_all = lambda p=picked: [_Skill(*s) for s in p]  # 내 진짜 스킬 대신
        ran, asks = guard.check_calls([Call(n, dict(a)) for n, a in calls], text, ctx)
        if asks or [(c.name, {k: v for k, v in c.args.items() if v is not None}) for c in ran] != calls:
            bad.append((raw, f"실행 전 거르기에서 정답이 바뀜: {ran} {asks}"))
        for stage, rec in g.records(text, calls, ctx, picked):
            bad += [(raw, f"{stage} {p}") for p in problems(rec)]
            rows.append(rec)
    for raw, why in bad:
        print("  ❌", raw, "→", why)
    print(f"예시 {len(CASES)}개, 기록 {len(rows)}줄, 문제 {len(bad)}개")
    print("  " + ", ".join(f"{k} {v}" for k, v in Counter(n for _, cs, _ in CASES for n, _ in cs).most_common()))
    if bad or len(CASES) != 200:
        sys.exit("고친 뒤 다시 실행하세요 (파일은 안 씀)")
    (g.OUT / "tool_stt.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    print("→", g.OUT / "tool_stt.jsonl")


if __name__ == "__main__":
    main()
