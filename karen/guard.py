"""라우터가 고른 도구를 실행하기 전에 거르는 규칙 (LLM 안 거침, 프롬프트는 그대로).

- 말하지 않은 주차(week)를 지어냈으면 뺀다.
- 말하지 않은 '모든 주차'(all_weeks)를 지어냈으면 뺀다.
- '다운로드에서 정리'를 사캠 내려받기로 골랐으면 파일 정리로 바꾼다.
- 말한 것과 다른 스킬을 골랐으면 말한 이름으로 바꾼다 (없는 스킬이면 없다고 대답하게 됨).
- 하지 말라거나 나중에 하겠다는 말이면 실행하지 않는다 (남는 게 없으면 대화로).
- 확인해 달라는 말이 없는데 사캠 확인(파일을 받고 노션에 올림)을 골랐으면 실행하지 않고 먼저 묻는다.
빠른 실행·스킬처럼 사용자가 직접 정한 호출은 여기를 거치지 않는다.
"""
from __future__ import annotations

import re

from .ask import Question
from .router import Call

_KOR = "일이삼사오육칠팔구"
_NATIVE = {"첫": 1, "한": 1, "하나": 1, "두": 2, "둘": 2, "세": 3, "셋": 3, "네": 4, "넷": 4, "다섯": 5, "여섯": 6,
           "일곱": 7, "여덟": 8, "아홉": 9}
# 사캠을 확인해 달라는 뜻이 드러나는 말
_CHECK = re.compile(r"[사싸]\s*[캠켐]|사이버\s*캠퍼스|확인|체크|점검|훑")
_NO = re.compile(r"하지\s*마|하지\s*말|안\s*해도|할\s*필요\s*없|말고|됐어|나중에|이따가?|내일\s*할|했어|했는데|했다")
_AGAIN = re.compile(r"다시|한\s*번\s*더|또\s*해")
_YES = re.compile(r"(?:응|어|예|네|그래|좋아)?\s*(?:사캠\s*)?(?:확인\s*)?(?:해|해\s*줘|해\s*봐|해\s*주라|부탁해)")

# 말 끝이 '안 한다 / 나중에 한다 / 고민 중'인 것
_LATER = r"(?:내일|모레|나중에|이따가?|담에|다음에|주말에)"
_DONT = re.compile(rf"지\s*(?:마|말아|말자)(?:\s*줘|라|요)?$|까\s*말까$|안\s*해도\s*(?:돼|되|될\s*것\s*같아)$"
                   rf"|할\s*필요\s*없어$|{_LATER}\s*(?:\S+\s*)?(?:할래|할게|하자|할\s*거야|할\s*거|하려고|받을래|받을게|볼래|볼게)$")
_REQUEST = re.compile(r"(?:줘|주라|주세요|다오|해라)(?=\s|[.,!?~]|$)")
_ACTIONS = {"lms_download", "organize_files", "start_watch_lecture", "capture_lecture_week", "run_skill"}
_TIDY = re.compile(r"정리|치워|옮겨")
_FETCH = re.compile(r"받아|받고|받은\s*다음|받자|바다|내려\s*받|가져|사\s*캠|싸캠|사켐|사이버")
_ALL = re.compile(r"전부|전체|모두|모든|몽땅|싹|처음부터|전\s*주차|(?<!\S)다(?!\S)|다\s*(?:받|바[다더]|가져|내려|다운)")
_SKILL = re.compile(r"(.+?)\s*(?:스킬|루틴)\s*(?:을|를|좀|도|만)?\s*(?:다시\s*)?(?:실행|시작|돌려|돌리|틀어|켜)")
_SKILL_FILLER = {"내", "그", "이", "저", "그거", "저장된", "저장한", "아까", "방금", "다른", "무슨", "어떤", "아무", "좀", "캐런", "캐런아"}


def _declined(text: str) -> bool:
    s = re.sub(r"[.!?~,…]+", " ", text or "").strip()
    m = _DONT.search(s)
    return bool(m) and not _REQUEST.search(s[:m.start()])  # '자료는 받아줘, 정리는 하지 마'는 시키는 말


def _said_skill(text: str) -> tuple[str, str] | None:
    """'아침루틴 말고 저녁정리 스킬 실행해' → (앞말 전체, '저녁정리')."""
    m = _SKILL.search(text or "")
    if not m:
        return None
    head = re.split(r"말고\s", m[1])[-1]
    word = head.split()[-1] if head.split() else ""
    return (head, word) if word and word not in _SKILL_FILLER and len(word) > 1 else None


def _fix_skill(c: Call, text: str) -> Call:
    said = _said_skill(text)
    if said is None:
        return c
    from difflib import SequenceMatcher

    from . import skills
    from .phonetic import hangul

    flat = lambda t: re.sub(r"\s+", "", t or "").lower()  # noqa: E731
    head, word = flat(said[0]), said[1]

    def same(name: str) -> bool:  # 받아쓰기 오타('수업쭌비')까지 같은 이름으로 봄
        n = flat(name)
        for end in ("", "루틴", "스킬"):
            part = (head + end)[-len(n):] if n else ""
            if part and (part == n or (len(n) >= 3 and (hangul(part) == hangul(n) or SequenceMatcher(None, part, n).ratio() >= 0.7))):
                return True
        return False

    for sk in skills.load_all():  # 저장된 스킬을 말했으면 그것
        if any(same(n) for n in (sk.name, *sk.triggers)):
            return Call("run_skill", {"name": sk.name})
    return Call("run_skill", {"name": word})  # 없는 스킬: 딴 걸 돌리지 않고 '아직 없는데?' 하고 답함


def numbers(text: str) -> set[int]:
    """말에 나온 수: '13주차', '십삼 주차' → 13."""
    from .tools.todo import _sino

    out = {int(n) for n in re.findall(r"\d{1,2}", text or "")}
    # 받아쓰기 오타('쭈차')와 띄어쓰기('열 세 주차'), '열세 번째 주'까지
    for m in re.finditer(rf"((?:[{_KOR}십]\s*){{1,4}})(?:번째\s*)?[주쭈]", text or ""):
        word = re.sub(r"\s", "", m.group(1))
        for k in range(len(word)):  # '컴구 삼주차'의 '구'까지 묶인 경우 → 뒤쪽 조각도 봄
            n = _sino(word[k:])
            if n:
                out.add(n)
    for m in re.finditer(rf"(열)?\s*({'|'.join(_NATIVE)})?\s*(?:번\s*째\s*)?[주쭈]", text or ""):
        if m.group(1) or m.group(2):
            out.add((10 if m.group(1) else 0) + _NATIVE.get(m.group(2) or "", 0))
    return out


def _week_said(week, text: str, context: str) -> bool:
    try:
        week = int(week)
    except (TypeError, ValueError):
        return False
    return week in numbers(text) or week in {n for m in re.finditer(r"\S+\s*주\s*차", context or "") for n in numbers(m.group())}


# 받아쓰기에서 자주 나오는 오타 (다른 뜻으로 쓰일 수 있는 말은 앞뒤를 봄)
_TYPOS = [(re.compile(a), b) for a, b in (
    (r"[사싸](?:켐|캠|껨)(?!프|핑)", "사캠"), (r"쭈\s*차", "주차"), (r"캡[쳐져](?=$|[\s해하본])", "캡처"),
    (r"(자료|자로|파일|강의자료)(.{0,12}?)\s바다\s*(줘|조|와|다)", r"\1\2 받아\3"),
    (r"자로(?=\s*(?:전부|다|좀)?\s*(?:받아|내려|정리))", "자료"), (r"(스킬|루틴)\s*시래캐", r"\1 실행해"))]


def fix_typos(text: str) -> str:
    for pat, to in _TYPOS:
        text = pat.sub(to, text or "")
    return text


def decide(router, text: str, context: str = ""):
    """라우터 → 거르기. (라우터 결과, 실행할 호출, 먼저 물어볼 것). 벤치도 이걸로 잰다."""
    result = router.route(text, context)
    run, asks = check_calls(result.calls, text, context)
    return result, run, asks


STOP_WATCH = re.compile(r"(?:시청|강의|영상|인강|재생|동영상).*(?:그만|멈춰|멈추|중지|꺼|끄)")


_STOP_END = re.compile(r"(?:시청|강의|영상|인강|재생|동영상).*(?:그만(?:\s*(?:틀어|봐|봐도\s*(?:돼|될\s*것\s*같아)|돌려|재생해?|꺼|해|하자))?"
                       r"|멈춰|중지(?:해)?|꺼)\s*(?:줘|줄래|주라)?[\s.!~]*$")


def check_calls(calls: list[Call], text: str, context: str = "") -> tuple[list[Call], list[tuple[Question, Call]]]:
    """(실행할 호출, 먼저 물어볼 것)."""
    run: list[Call] = []
    asks: list[tuple[Question, Call]] = []
    declined = _declined(text)
    for c in calls:
        if c.name in ("start_watch_lecture", "watch_lecture_status") and _STOP_END.search(text):
            continue  # '강의 그만 틀어', '시청 중지' (중지 도구는 없음)
        if c.name == "start_watch_lecture" and STOP_WATCH.search(text) and not re.search(r"틀어|재생해|봐\s*줘|돌려", text):
            continue  # '시청 그만'을 시작으로 잘못 고름
        if declined and c.name in _ACTIONS:
            continue
        if c.name in ("run_skill", "list_skills"):
            c = _fix_skill(c, text)
        if c.name == "lms_download" and all(x.name in ("lms_download", "organize_files") for x in calls) and _TIDY.search(text) and not _FETCH.search(text):
            if any(x.name == "organize_files" for x in calls):  # 둘 다 골랐으면 내려받기만 뺌
                continue
            c = Call("organize_files", {k: v for k, v in c.args.items() if k == "course"})
        if c.name == "lms_download" and c.args.get("all_weeks") and not _ALL.search(re.sub(r"(?:모든|전체|전)\s*과목", "", text))                 and not (_AGAIN.search(text) and _ALL.search(context or "")):
            args = {k: v for k, v in c.args.items() if k != "all_weeks"}
            said = numbers(text)
            if args.get("week") is None and len(said) == 1 and re.search(r"[주쭈]\s*차", text):
                args["week"] = said.pop()  # '칠 쭈차'를 못 알아듣고 전체로 받으려던 것
            c = Call("lms_download", args)
        if c.args.get("week") is not None and not _week_said(c.args["week"], text, context):
            args = {k: v for k, v in c.args.items() if k != "week"}
            if c.name == "capture_lecture_week":
                if any(x is not c for x in calls):  # 다른 일을 하면서 주차를 지어내 덧붙인 캡처 → 뺌
                    continue
                args["week"] = None  # 캡처만 시켰으면 도구가 '몇 주차?' 하고 되물음
            c = Call(c.name, args)
        if c.name == "lms_check":
            again = bool(_AGAIN.search(text)) and "lms_check" in (context or "")
            if _NO.search(text) or not (_CHECK.search(text) or again):
                asks.append((Question("사캠 확인해 줄까? 새 자료도 받아 둘게.", [{}],
                                      lambda s: [0] if _YES.fullmatch(s) else None), c))
                continue
        run.append(c)
    return run, asks
