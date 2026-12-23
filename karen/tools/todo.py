"""할 일 목록 (노션 '할 일 목록' DB) 만들기·보기·고치기·완료·지우기 + 일정.

일정 = 같은 DB에서 상태가 '일정'인 것 (회의·약속처럼 완료 처리할 필요 없는 것). 날짜는 '마감일' 칸을 쓰고 끝나는 때도 넣을 수 있다.

LLM은 도구와 사용자가 말한 단어만 고르고, 날짜("내일 밤 11시", "다음 주 금요일")와 어떤 할 일인지는 여기 코드가 푼다.
노션 토큰·DB는 karen/notion.py 와 같음 (`python -m karen.lms notion`).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re

from .. import notion, phonetic
from ..ask import Question
from ..registry import ToolResult, group, tool

EVENT = notion.EVENT
STATUSES = ("할 일", "진행 중", "완료", EVENT)
CATEGORIES = ("학습", "업무", "개인", "독서", "기타")
PRIORITIES = ("높음", "보통", "낮음")
WHEN = ("오늘", "내일", "이번 주", "다음 주", "지난 것", "전체")
_WD = "월화수목금토일"
_TZ = "+09:00"


# ── 날짜 풀기 ────────────────────────────────────────────────────────────

_KNUM = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10,
         "열한": 11, "열두": 12}
_SINO = {"일": 1, "이": 2, "삼": 3, "사": 4, "오": 5, "육": 6, "칠": 7, "팔": 8, "구": 9}


def _sino(s: str) -> int | None:
    """'십삼' → 13, '이십' → 20, '삼' → 3 (1~99)."""
    if not s or any(ch not in "일이삼사오육칠팔구십" for ch in s):
        return None
    if "십" not in s:
        return _SINO.get(s) if len(s) == 1 else None
    a, _, b = s.partition("십")
    tens = _SINO.get(a, 0) if a else 1
    ones = _SINO.get(b, 0) if b else 0
    if (a and not tens) or (b and not ones):
        return None
    return tens * 10 + ones


def _num_words(text: str) -> str:
    """'십이월 삼일' → '12월 3일', '열한시' → '11시' (STT가 숫자를 한글로 쓴 경우)."""
    text = re.sub(r"(열한|열두|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*시(?!간)", lambda m: f"{_KNUM[m.group(1)]}시", text)
    return re.sub(r"([일이삼사오육칠팔구십]{1,3})(?=\s*(월|일|시|분|주))",
                  lambda m: str(_sino(m.group(1))) if _sino(m.group(1)) else m.group(1), text)


def parse_due(text: str, now: dt.datetime | None = None, base: dt.date | None = None) -> str | None:
    """사용자가 말한 마감 → ISO 문자열 ('2026-12-03' 또는 '2026-12-03T23:00:00+09:00'). 못 알아들으면 None.
    base: 시각만 말했을 때의 날짜 (없으면 오늘, 이미 지났으면 내일)."""
    now = now or dt.datetime.now()
    s = (text or "").strip()
    if not s:
        return None
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}[\d:.]*)([+-]\d{2}:\d{2}|Z)?)?", s)
    if m:  # 시간대가 없으면 노션이 UTC로 봐서 한국 시간을 붙임
        try:
            dt.date.fromisoformat(m[1])
        except ValueError:
            return None
        return f"{m[1]}T{m[2]}{m[3] or _TZ}" if m[2] else s
    s = _num_words(s.replace("까지", " ").replace("쯤", " "))
    today = now.date()
    day: dt.date | None = None

    m = re.search(r"(?:(\d{4})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일", s) or re.search(r"\b(?:(\d{4})[/.-])?(\d{1,2})[/.](\d{1,2})\b", s)
    if m:
        y = int(m.group(1)) if m.group(1) else today.year
        try:
            day = dt.date(y, int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
        if not m.group(1) and day < today - dt.timedelta(days=30):  # 12월에 "1월 5일" → 내년 1월
            day = day.replace(year=y + 1)
    elif re.search(r"오늘|금일|이따", s):
        day = today
    elif re.search(r"내일|낼", s):
        day = today + dt.timedelta(days=1)
    elif "모레" in s:
        day = today + dt.timedelta(days=2)
    elif "글피" in s:
        day = today + dt.timedelta(days=3)
    elif m := re.search(r"(\d+)\s*일\s*(뒤|후|있다)", s):
        day = today + dt.timedelta(days=int(m.group(1)))
    elif m := re.search(r"(\d+)\s*주\s*(뒤|후)", s):
        day = today + dt.timedelta(weeks=int(m.group(1)))
    elif m := re.search(r"(다다음\s*주|이번\s*주|금주|다음\s*주|담주)?\s*([월화수목금토일])요일", s):
        wd = _WD.index(m.group(2))
        week = m.group(1) or ""
        monday = today - dt.timedelta(days=today.weekday())
        if "다다음" in week:
            day = monday + dt.timedelta(weeks=2, days=wd)
        elif "다음" in week or "담" in week:
            day = monday + dt.timedelta(weeks=1, days=wd)
        elif week:
            day = monday + dt.timedelta(days=wd)
            if day < today:  # 일요일에 "이번 주 금요일" = 다가오는 금요일
                day += dt.timedelta(weeks=1)
        else:  # 그냥 "금요일" = 오늘 포함 다가오는 금요일
            day = today + dt.timedelta(days=(wd - today.weekday()) % 7)
    elif re.search(r"(이번\s*)?주말", s):
        day = today + dt.timedelta(days=(5 - today.weekday()) % 7)
    elif re.search(r"(다음\s*주|담주)", s):
        day = today - dt.timedelta(days=today.weekday()) + dt.timedelta(weeks=1)
    elif re.search(r"이번\s*주", s):
        day = today - dt.timedelta(days=today.weekday()) + dt.timedelta(days=6)
    elif m := re.search(r"(?<!\d)(\d{1,2})\s*일(?!\s*(뒤|후))", s):
        try:
            day = today.replace(day=int(m.group(1)))
        except ValueError:
            return None
        if day < today:
            day = (day.replace(day=1) + dt.timedelta(days=32)).replace(day=int(m.group(1)))

    hm = _parse_time(s)
    if day is None:
        if hm is None:
            return None
        day = base or today  # "밤 11시까지" = 오늘 (이미 지났으면 내일)
        if base is None and (hm[0], hm[1]) <= (now.hour, now.minute):
            day += dt.timedelta(days=1)
    if hm is None:
        return day.isoformat()
    return f"{day.isoformat()}T{hm[0]:02d}:{hm[1]:02d}:00{_TZ}"


def _parse_time(s: str) -> tuple[int, int] | None:
    if "자정" in s:
        return (23, 59)
    m = re.search(r"(\d{1,2}):(\d{2})", s)
    if m:
        return (int(m.group(1)) % 24, int(m.group(2)) % 60)
    m = re.search(r"(오전|아침|새벽|오후|낮|저녁|밤)?\s*(\d{1,2})\s*시(?!\s*간)\s*(반|(\d{1,2})\s*분)?", s)
    if not m:
        return None
    h = int(m.group(2))
    mi = 30 if m.group(3) == "반" else int(m.group(4) or 0)
    part = m.group(1) or ""
    if part in ("오후", "저녁", "밤") and h < 12:
        h += 12
    elif part == "낮" and h < 6:
        h += 12
    elif not part and 1 <= h <= 6:  # "3시까지" 는 보통 오후
        h += 12
    if part == "밤" and h == 24:
        return (23, 59)
    return (h % 24, mi % 60)


_SPLIT = re.compile(r"\s*(?:부터|[~∼〜]|(?<=[시분반일])\s*에서)\s*")
_HOURS = re.compile(rf"(\d{{1,2}}|{'|'.join(sorted(_KNUM, key=len, reverse=True))})\s*시간(?:\s*(반|\d{{1,2}}\s*분))?(?!\s*(?:뒤|후|있다))(?:\s*(?:동안|정도|짜리))?")


def _iso(d: dt.datetime) -> str:
    return d.strftime("%Y-%m-%dT%H:%M:00") + _TZ


def parse_when(text: str, now: dt.datetime | None = None, base: dt.date | None = None) -> tuple[str, str | None] | None:
    """일정의 때 → (시작, 끝 또는 None). '금요일 3시부터 5시까지', '12월 28일부터 30일까지', '내일 2시부터 두 시간'."""
    now = now or dt.datetime.now()
    s = (text or "").strip()
    length = None
    if m := _HOURS.search(s):
        n = int(m[1]) if m[1].isdigit() else _KNUM[m[1]]
        extra = 30 if m[2] == "반" else int(re.sub(r"\D", "", m[2] or "") or 0)
        length = dt.timedelta(hours=n, minutes=extra)
        s = (s[:m.start()] + s[m.end():]).strip()
    head, *rest = _SPLIT.split(s, maxsplit=1)
    start = parse_due(head, now, base)
    if start is None:
        return None
    tail = _num_words(rest[0].replace("까지", " ").strip()) if rest else ""
    a = _due_dt(start)
    timed = "T" in start
    if length is not None:
        return start, _iso(a + length) if timed else None
    if m := re.match(r"(\d{1,2})\s*일\s*(?:간|동안)", tail):
        return start[:10], (a.date() + dt.timedelta(days=int(m[1]) - 1)).isoformat() if int(m[1]) > 1 else None
    # 끝의 요일·날짜는 시작한 날부터 셈 ('금요일부터 일요일'). '모레' 같은 말만 오늘부터
    end = parse_due(tail, now if re.search(r"오늘|내일|낼|모레|글피", tail) else a, dt.date.min) if tail else None
    if end is None:
        return start, None
    if end.startswith("0001"):  # 시각만 말함
        if not timed:
            return start, None
        h, mi = int(end[11:13]), int(end[14:16])
        if h % 12 == int((re.search(r"\d+", tail) or ["0"])[0]) % 12 and not re.search(r"오전|아침|새벽|오후|낮|저녁|밤|자정|1[3-9]|2\d\s*[시:]", tail):
            steps = [h % 12 + k for k in (0, 12, 24, 36)]  # 오전·오후를 안 말함 → 시작 뒤 가장 가까운 때
        else:
            steps = [h, h + 24]
        day = dt.datetime.combine(a.date(), dt.time())
        b = next(x for k in steps if (x := day + dt.timedelta(hours=k, minutes=mi)) > a)
        return start, _iso(b)
    if timed and "T" not in end:  # 시작과 끝은 둘 다 시각이 있거나 둘 다 없어야 함
        end += f"T23:59:00{_TZ}"
    elif not timed and "T" in end:
        start += f"T00:00:00{_TZ}"
    return start, end if _due_dt(end) > a else None


def _due_dt(due: str | None) -> dt.datetime | None:
    if not due:
        return None
    try:
        d = dt.datetime.fromisoformat(due.replace("Z", "+00:00"))
    except ValueError:
        return None
    return d.replace(tzinfo=None) if d.tzinfo is None else d.astimezone().replace(tzinfo=None)


def fmt_due(due: str | None, now: dt.datetime | None = None) -> str:
    d = _due_dt(due)
    if d is None:
        return ""
    today = (now or dt.datetime.now()).date()
    delta = (d.date() - today).days
    label = {0: "오늘", 1: "내일", 2: "모레", -1: "어제"}.get(delta, f"{d.month}/{d.day}({_WD[d.weekday()]})")
    if "T" in (due or "") and (d.hour, d.minute) != (0, 0):
        label += f" {d.hour:02d}:{d.minute:02d}"
    return label


def is_event(t: dict) -> bool:
    return t.get("status") == EVENT


def _end_dt(t: dict) -> dt.datetime | None:
    """언제 끝나는지 (끝이 없으면 시작). 날짜만 있으면 그날 끝."""
    last = t.get("end") or t.get("due")
    d = _due_dt(last)
    return d if d is None or "T" in last else d.replace(hour=23, minute=59)


def is_past(t: dict, now: dt.datetime) -> bool:
    d = _end_dt(t)
    return d is not None and d < now


def fmt_when(t: dict, now: dt.datetime | None = None) -> str:
    """일정의 때: '내일 15:00~17:00', '12/28(월)~12/30(수)'."""
    out = fmt_due(t.get("due"), now)
    a, b = _due_dt(t.get("due")), _due_dt(t.get("end"))
    if a and b and b > a:
        out += f"~{b:%H:%M}" if a.date() == b.date() else f"~{fmt_due(t['end'], now)}"
    return out


def _line(t: dict, now: dt.datetime | None = None) -> str:
    bits = [t["title"] or "(제목 없음)"]
    if is_event(t):
        if t.get("due"):
            bits.append(fmt_when(t, now))
    elif t.get("due"):
        bits.append(fmt_due(t["due"], now) + "까지")
    if t.get("status") == "진행 중":
        bits.append("진행 중")
    if t.get("priority") == "높음":
        bits.append("중요")
    return " · ".join(bits)


# ── 할 일 찾기 ───────────────────────────────────────────────────────────

def match_tasks(query: str, tasks: list[dict]) -> list[dict]:
    """말한 이름과 가장 잘 맞는 할 일들 (정확히 같으면 그것 하나). 숫자(hw4, 13주)는 꼭 같아야 함."""
    q = notion._key(query)
    if not q:
        return []
    exact = [t for t in tasks if notion._key(t["title"]) == q]
    if exact:
        return exact
    qn = re.findall(r"\d+", q)
    scored = []
    for t in tasks:
        k, q = notion._key(t["title"]), notion._key(phonetic.respell(query, t["title"]))  # '멀록랩' → 'Malloclab'
        if not k or any(n not in re.findall(r"\d+", k) for n in qn):
            continue
        if q in k or k in q:
            score = 1.0
        else:
            score = difflib.SequenceMatcher(None, q, k).ratio()
            common = difflib.SequenceMatcher(None, q, k).find_longest_match(0, len(q), 0, len(k)).size
            if common >= max(2, int(len(q) * 0.6)):
                score = max(score, 0.7)
        if score >= 0.5:
            scored.append((score, t))
    if not scored:
        return []
    best = max(s for s, _ in scored)
    return [t for s, t in scored if s >= best - 0.05]


# 할 일을 가리키는 말 속의 마감 ("시프 과제 오늘까지인 거"). 앞뒤가 띄어져 있을 때만 (제목의 '내일배움카드' 등은 아님)
_N = r"(?:\d{1,2}|[일이삼사오육칠팔구십]{1,3})"
_DUE_IN = re.compile(
    rf"(?<!\S)(?:마감(?:이|일이)?\s*)?"
    rf"(?P<when>오늘|내일|낼|모레|글피|어제|{_N}\s*월\s*{_N}\s*일|\d{{1,2}}/\d{{1,2}}|\d{{1,2}}\s*일"
    rf"|(?:(?:이번|다다음|다음)\s*주|금주|담주)(?:\s*[월화수목금토일]요일)?|[월화수목금토일]요일)"
    rf"(?:\s*까지)?(?:\s*마감)?(?:\s*(?:인|하는|해야\s*하는))?(?:\s*(?:거|것|꺼|건))?(?!\S)")


def split_due(query: str, now: dt.datetime | None = None) -> tuple[str, tuple[dt.date, dt.date] | None]:
    """'시프 과제 오늘까지인 거' → ('시프 과제', (오늘, 오늘)). 마감 얘기가 없으면 (그대로, None)."""
    now = now or dt.datetime.now()
    m = _DUE_IN.search(query or "")
    if not m:
        return query, None
    w, today = m["when"], now.date()
    if w == "어제":
        lo = hi = today - dt.timedelta(days=1)
    elif (n := {"이번주": 0, "금주": 0, "다음주": 1, "담주": 1, "다다음주": 2}.get(re.sub(r"\s", "", w))) is not None:
        lo = today + dt.timedelta(days=7 * n - today.weekday())
        hi = lo + dt.timedelta(days=6)
    else:
        try:
            d = _due_dt(parse_due(w, now))
        except ValueError:  # 다음 달에 없는 날 (31일)
            d = None
        if d is None:
            return query, None
        lo = hi = d.date()
    rest = re.sub(r"\s+", " ", query[:m.start()] + " " + query[m.end():]).strip()
    rest = re.sub(r"(?:^|\s)(?:거|것|꺼|할\s*일)$", "", rest)
    return rest, (lo, hi)


def _in(t: dict, span: tuple[dt.date, dt.date]) -> bool:
    d = _due_dt(t.get("due"))
    return d is not None and d.date() <= span[1] and (_end_dt(t) if is_event(t) else d).date() >= span[0]


def find_tasks(query: str, tasks: list[dict], now: dt.datetime | None = None,
               skip_due: str | None = None) -> tuple[list[dict], bool]:
    """(후보, 확실한지). 이름과 마감을 둘 다 봄. 한쪽만 맞으면 확실하지 않음 → 하나뿐이어도 되묻는다.
    skip_due: 새로 바꿀 마감. LLM이 그걸 task에도 넣었으면 찾는 조건으로 치지 않음."""
    q = notion._key(query)
    exact = [t for t in tasks if notion._key(t["title"]) == q]
    if exact:
        return exact, True
    name, span = split_due(query, now)
    if span is None:
        return match_tasks(query, tasks), True
    new = _due_dt(skip_due)
    if new is not None and name and span == (new.date(), new.date()):
        return match_tasks(name, tasks), True
    dated = [t for t in tasks if _in(t, span)]
    both = match_tasks(name, dated) if name else dated
    titled = [t for t in tasks if q and q in notion._key(t["title"])]  # 날짜 말이 제목에 든 것 ('금요일 회의 준비')
    if both or titled:
        return both + [t for t in titled if t not in both], True
    return (match_tasks(name, tasks) or dated), False


_OPEN = {"and": [{"property": "상태", "status": {"does_not_equal": s}} for s in ("완료", EVENT)]}  # 아직 안 끝난 할 일
_ID = "#id:"  # 되물어서 고른 할 일 (이름으로 다시 찾지 않게)
_FILL = re.compile(r"(?:거|것|꺼|걸로|껄로|그거|까지|까지인|인|마감|할게|할래|해줘|줘|말이야|말야)")
_VERB = {"complete": r"완료|완료해|완료해줘|끝|끝났어|했어|다|체크|체크해|체크해줘", "delete": r"지워|지워줘|삭제|삭제해|삭제해줘",
         "update": r"바꿔|바꿔줘|고쳐|고쳐줘"}


def match_answer(text: str, tasks: list[dict], verb: str = "", now: dt.datetime | None = None) -> list[int] | None:
    """되물은 뒤의 말이 후보 중 어느 것인지. 후보와 상관없는 낱말이 하나라도 있으면 None (새 명령)."""
    name, span = split_due(text, now)
    words = [w for w in name.lower().split() if not _FILL.fullmatch(w) and not re.fullmatch(_VERB.get(verb) or r"(?!)", w)]
    keys: list[str] = []
    for w in words:
        w = re.sub(r"(?<=.)(?:까지인거|까지|인거|거|꺼|것|걸로|으로|이요|요)$", "", w)
        k = notion._key(w)
        if not k or (len(k) < 2 and not k.isdigit() and not any(phonetic.respell(text, t["title"]) != text for t in tasks)):
            return None
        keys.append(k)
    if not keys and span is None:
        return None

    def ok(t: dict) -> bool:
        title = notion._key(t["title"])
        nums = re.findall(r"\d+", title)
        return (span is None or _in(t, span)) and all(
            k in nums if k.isdigit() else k in title and all(n in nums for n in re.findall(r"\d+", k)) for k in keys)

    hits = [i for i, t in enumerate(tasks) if ok(t)]
    if not hits:  # '멀록랩 2' → 'Malloclab 2' 로 바꿔 한 번 더
        for t in tasks:
            alt = phonetic.respell(text, t["title"])
            if alt != text:
                return match_answer(alt, tasks, verb, now)
    return hits or None


def _question(head: str, tasks: list[dict], verb: str) -> Question:
    shown = tasks[:9]
    text = head + "\n" + "\n".join(f"{i}. {_line(t)}" for i, t in enumerate(shown, 1))
    if len(tasks) > len(shown):
        text += f"\n(외 {len(tasks) - len(shown)}개는 이름을 더 자세히 말해 줘)"
    return Question(text, [{"task": _ID + t["id"]} for t in shown], lambda s: match_answer(s, shown, verb),
                    lambda idx: _question("그래도 여러 개야. 어느 거?", [shown[i] for i in idx], verb))


def _pick(query: str, include_done: bool, verb: str = "", skip_due: str | None = None) -> tuple[dict | None, ToolResult | None]:
    query = (query or "").strip()
    if query.startswith(_ID):
        for t in notion.query_tasks():
            if t["id"] == query[len(_ID):]:
                return t, None
        return None, ToolResult("그 할 일은 이제 목록에 없는데?", ok=False)
    flt = None if include_done else _OPEN
    hits, sure = find_tasks(query, notion.query_tasks(flt), skip_due=skip_due)
    if (not hits or not sure) and not include_done:  # 이미 완료된 것까지 찾아봄
        more, more_sure = find_tasks(query, notion.query_tasks(), skip_due=skip_due)
        if not hits or more_sure:
            hits, sure = more, more_sure
    if not hits:
        return None, ToolResult(f"'{query}' 같은 할 일은 목록에 없는데?", ok=False)
    if len(hits) > 1:  # 매주 하는 회의처럼 이름이 같은 일정은 지나간 것을 뺌
        now = dt.datetime.now()
        hits = [t for t in hits if not (is_event(t) and is_past(t, now))] or hits
    if len(hits) == 1 and sure:
        return hits[0], None
    if not sure:
        head = f"'{query}'에 딱 맞는 건 없어. " + ("혹시 이거야?" if len(hits) == 1 else "혹시 이 중에 있어?")
    else:
        head = f"'{query}'에 해당하는 게 {len(hits)}개야. 어느 거?"
    q = _question(head, hits, verb)
    return None, ToolResult(q.text, ask=q)


def _due_arg(due: str | None) -> tuple[str | None | bool, ToolResult | None]:
    """도구 인자 due → (노션에 넣을 값, 오류). False = 안 바꿈, None = 지우기."""
    if due is None or not str(due).strip():
        return False, None
    if re.search(r"없|지워|빼|삭제", due):
        return None, None
    iso = parse_due(due)
    if iso is None:
        return False, ToolResult(f"마감 '{due}'을 날짜로 못 알아들었어. '내일 밤 11시', '12월 5일'처럼 말해 줘.", ask=True)
    return iso, None


_REPEAT = re.compile(r"매주|매일|매달|매월|매년|격주|마다")


def _when_arg(when: str | None, old: dict | None = None) -> tuple[tuple[str, str | None] | None, ToolResult | None]:
    """일정의 때 → ((시작, 끝), 되물음). old: 고치는 일정. 안 말한 날짜·시각·길이는 원래 것을 그대로 둠."""
    if not str(when or "").strip():
        return None, ToolResult("언제야? '금요일 3시', '28일부터 30일까지'처럼 말해 줘.", ask=True)
    if _REPEAT.search(when):
        return None, ToolResult("반복 일정은 아직 못 만들어. 날짜를 하나씩 말해 줘.", ask=True)
    a = _due_dt((old or {}).get("due"))
    got = parse_when(when, base=a.date() if a else None)
    if got is None:
        return None, ToolResult(f"'{when}'을 날짜로 못 알아들었어. '금요일 3시', '28일부터 30일까지'처럼 말해 줘.", ask=True)
    start, end = got
    if a and end is None:
        if "T" in old["due"] and "T" not in start:
            start = f"{start}T{a:%H:%M}:00{_TZ}"
        b = _due_dt(old.get("end"))
        if b and ("T" in old["due"]) == ("T" in start):
            new_end = _due_dt(start) + (b - a)
            end = _iso(new_end) if "T" in start else new_end.date().isoformat()
    return (start, end), None


def _choice(val: str | None, options: tuple[str, ...]) -> str | None:
    if not val:
        return None
    v = val.strip()
    if v in options:
        return v
    alias = {"공부": "학습", "과제": "학습", "일": "업무", "회사": "업무", "책": "독서", "사적": "개인",
             "중요": "높음", "급함": "높음", "급해": "높음", "안 급함": "낮음", "나중": "낮음",
             "진행": "진행 중", "하는 중": "진행 중", "끝": "완료", "다 함": "완료", "다시": "할 일", "안 함": "할 일"}
    for k, o in alias.items():
        if k in v:
            return o
    close = difflib.get_close_matches(v, options, n=1, cutoff=0.5)
    return close[0] if close else None


# ── 도구 ─────────────────────────────────────────────────────────────────

# 라우터 1단계에는 'todo' 묶음 하나(한 줄)만 보이고, 골리면 2단계에서 아래 도구들만 넣고 다시 고른다 (registry.group).
GROUP = group(
    "todo",
    "노션 할 일 목록(투두)과 일정(회의·약속)에 대한 요청: 추가·보기·완료·고치기·지우기, 마감 확인",
    hint="- 회의·약속·예약·여행처럼 그 시간에 있는 일이나 '일정'이라고 말한 것은 일정(add_event, list_events), "
         "끝내야 하는 일이나 '할 일'이라고 말한 것은 할 일(add_todo, list_todos)이다. 고치기·지우기는 둘 다 update_todo, delete_todo.\n"
         "- 마감 날짜는 계산하지 말고 사용자가 말한 표현 그대로 due에 넣어라. 말에 날짜가 없으면 due를 넣지 마라.\n"
         "- 새 할 일 이름(title)에는 마감 표현을 빼고 넣어라. 이미 있는 할 일(task)을 가리킬 때는 '시프 과제 오늘까지인 거'처럼 "
         "마감으로 짚은 말도 그대로 넣고, 새로 바꿀 마감은 due에만 넣어라.\n"
         "- 할 일 얘기를 해도 시키는 말이 아니면(할 일이 많아 힘들다, 마감이 빡세다 같은 기분·잡담) 도구를 호출하지 마라.",
    keywords=r"할\s*일|투두|todo|to-do|마감|일정(?!하|한)|스케줄",
)
_DUE_DESC = "마감. 사용자가 말한 그대로 (예: '내일', '금요일 밤 11시', '12월 5일')"


@tool(
    name="add_todo",
    description="할 일을 새로 추가한다. '내일까지 알고리즘 과제 할 일에 넣어줘', '금요일에 은행 가기 추가해'",
    parameters={
        "title": {"type": "string", "description": "할 일 이름 (마감 표현은 빼고)"},
        "due": {"type": "string", "description": _DUE_DESC},
        "category": {"type": "string", "enum": list(CATEGORIES), "description": "사용자가 말했을 때만"},
        "priority": {"type": "string", "enum": list(PRIORITIES), "description": "중요하다/급하다고 했을 때만"},
        "memo": {"type": "string", "description": "덧붙인 메모가 있을 때만"},
    },
    required=["title"],
    group=GROUP,
)
def add_todo(title: str, due: str | None = None, category: str | None = None,
             priority: str | None = None, memo: str | None = None) -> ToolResult:
    title = (title or "").strip()
    if not title:
        return ToolResult("뭘 할 일로 적을지 말해 줘.", ask=True)
    due_iso, err = _due_arg(due)
    if err:
        return err
    open_ = notion.query_tasks(_OPEN)
    if any(notion._key(t["title"]) == notion._key(title) and not is_event(t) for t in open_):
        return ToolResult(f"'{title}'는 이미 할 일에 있어.")
    t = notion.create_task(notion.task_props(
        title=title, status="할 일", due=due_iso or False, category=_choice(category, CATEGORIES),
        priority=_choice(priority, PRIORITIES), memo=memo or None))
    when = f" {fmt_due(t['due'])}까지로" if t.get("due") else ""
    return ToolResult(f"할 일에{when} 넣어 놨어: {t['title']}", changed=True)


@tool(
    name="list_todos",
    description="할 일 목록을 읽어 준다. '할 일 뭐 있어?', '오늘 할 일', '이번 주 마감 뭐야', '밀린 거 있어?', '다 한 것도 보여줘'",
    parameters={
        "when": {"type": "string", "enum": list(WHEN),
                 "description": "기간 (오늘/내일/이번 주/다음 주 = 그때까지 마감, 지난 것 = 마감 지난 것). 말 안 하면 넣지 마라"},
        "category": {"type": "string", "enum": list(CATEGORIES), "description": "사용자가 말했을 때만"},
        "include_done": {"type": "boolean", "description": "완료한 것도 보여 달라고 했을 때만 true"},
    },
    group=GROUP,
)
def list_todos(when: str | None = None, category: str | None = None, include_done: bool = False) -> ToolResult:
    now = dt.datetime.now()
    conds: list[dict] = list(_OPEN["and"]) if not include_done else [_OPEN["and"][1]]  # 일정은 list_events에서
    cat = _choice(category, CATEGORIES)
    if cat:
        conds.append({"property": "카테고리", "select": {"equals": cat}})
    tasks = [t for t in notion.query_tasks({"and": conds}) if not is_event(t)]

    today = now.date()
    end = {"오늘": today, "내일": today + dt.timedelta(days=1),
           "이번 주": today + dt.timedelta(days=6 - today.weekday() + (7 if today.weekday() >= 5 else 0)),  # 주말엔 다음 주 일요일까지
           "다음 주": today + dt.timedelta(days=13 - today.weekday())}.get(when or "")
    if end is not None:
        tasks = [t for t in tasks if (d := _due_dt(t["due"])) and d.date() <= end]
    elif when == "지난 것":
        tasks = [t for t in tasks if (d := _due_dt(t["due"])) and d < now and t["status"] != "완료"]

    scope = {"지난 것": "마감 지난 ", "전체": ""}.get(when or "", f"{when} " if when else "")
    scope += f"{cat} " if cat else ""
    if not tasks:
        return ToolResult(f"{scope}할 일 없어. 웬일이래." if scope else "할 일 목록이 비었어. 웬일이래.")
    overdue = [t for t in tasks if (d := _due_dt(t["due"])) and d < now and t["status"] != "완료"]
    head = f"{scope}할 일 {len(tasks)}개" + (f", 그중 {len(overdue)}개는 마감 지났어" if overdue else "")
    pending = [t for t in tasks if t["status"] != "완료"] or tasks
    first = _line(pending[0], now)
    lines = [f"{head}. 제일 급한 건 {first}." if len(tasks) > 1 else f"{head}: {first}."]
    lines += [f"- {_line(t, now)}" + (" ✓" if t["status"] == "완료" else "") for t in tasks[:30]]
    if len(tasks) > 30:
        lines.append(f"…외 {len(tasks) - 30}개")
    return ToolResult("\n".join(lines))


@tool(
    name="add_event",
    description="일정을 새로 추가한다 (완료 처리가 필요 없는 회의·약속·예약). '금요일 7시에 미용실 일정 넣어줘', '28일부터 30일까지 부산 여행 일정 추가'",
    parameters={
        "title": {"type": "string", "description": "일정 이름 (날짜·시각은 빼고)"},
        "when": {"type": "string", "description": "언제. 사용자가 말한 그대로 (예: '내일 3시', '금요일 2시부터 4시까지', '28일부터 30일까지')"},
        "category": {"type": "string", "enum": list(CATEGORIES), "description": "사용자가 말했을 때만"},
        "memo": {"type": "string", "description": "장소 등 덧붙인 말이 있을 때만"},
    },
    required=["title"],
    group=GROUP,
)
def add_event(title: str, when: str | None = None, category: str | None = None, memo: str | None = None) -> ToolResult:
    title = (title or "").strip()
    if not title:
        return ToolResult("무슨 일정인지 말해 줘.", ask=True)
    got, err = _when_arg(when)
    if err:
        return err
    start, end = got
    a = _due_dt(start)
    for t in notion.query_tasks({"property": "상태", "status": {"equals": EVENT}}):
        if is_event(t) and notion._key(t["title"]) == notion._key(title) and _due_dt(t["due"]) == a:
            return ToolResult(f"'{title}'는 이미 일정에 있어: {fmt_when(t)}")
    t = notion.create_task(notion.task_props(title=title, status=EVENT, due=start, end=end,
                                             category=_choice(category, CATEGORIES), memo=memo or None))
    return ToolResult(f"일정에 넣어 놨어: {_line(t)}", changed=True)


def event_span(when: str | None, now: dt.datetime) -> tuple[dt.date, dt.date] | None:
    """'이번 주', '다음 달', '주말', '금요일', '28일' → (첫날, 끝날). 말이 없거나 '전체'면 오늘부터 쭉. 못 알아들으면 None."""
    w = re.sub(r"\s", "", when or "")
    today = now.date()
    if w in ("", "전체", "앞으로", "다가오는"):
        return today, dt.date.max
    if w.startswith(("지난것", "지난일정")):
        return dt.date.min, today
    if m := re.search(r"(이번|다음)달", w):
        first = today.replace(day=1)
        if m[1] == "다음":
            first = (first + dt.timedelta(days=32)).replace(day=1)
        return first, (first + dt.timedelta(days=32)).replace(day=1) - dt.timedelta(days=1)
    if "주말" in w:
        sat = today + dt.timedelta(days=5 - today.weekday() + (7 if "다음" in w else 0))
        return sat, sat + dt.timedelta(days=1)
    span = split_due(when, now)[1]
    if span is None and (d := _due_dt(parse_due(when, now))):
        span = d.date(), d.date()
    return span


@tool(
    name="list_events",
    description="일정을 읽어 준다. '이번 주 일정 뭐 있어?', '내일 일정', '앞으로 일정 알려줘'",
    parameters={"when": {"type": "string", "description": "기간. 말한 그대로 (예: '오늘', '이번 주', '다음 달', '금요일', '지난 것'). 말 안 하면 넣지 마라"}},
    group=GROUP,
)
def list_events(when: str | None = None) -> ToolResult:
    now = dt.datetime.now()
    span = event_span(when, now)
    if span is None:
        return ToolResult(f"'{when}'이 언제인지 못 알아들었어. '이번 주', '금요일'처럼 말해 줘.", ask=True)
    events = [t for t in notion.query_tasks({"property": "상태", "status": {"equals": EVENT}}) if is_event(t) and _in(t, span)]
    if span[0] == dt.date.min:
        events = [t for t in events if is_past(t, now)][::-1]
    elif span[1] > now.date():
        events = [t for t in events if not is_past(t, now)]
    whole = span[1] == dt.date.max
    scope = "" if whole else f"{when.strip()} " if span[0] != dt.date.min else "지난 "
    if not events:
        return ToolResult(f"{scope}일정 없어." if scope else "앞으로 잡힌 일정 없어.")
    if len(events) == 1:
        return ToolResult(f"{scope}일정 1개: {_line(events[0], now)}.")
    first = "" if span[0] == dt.date.min else f" 제일 먼저 {_line(events[0], now)}."
    lines = [f"{scope}일정 {len(events)}개야.{first}", *(f"- {_line(t, now)}" for t in events[:30])]
    if len(events) > 30:
        lines.append(f"…외 {len(events) - 30}개")
    return ToolResult("\n".join(lines))


@tool(
    name="complete_todo",
    description="할 일을 완료로 표시한다. '알고리즘 hw4 다 했어', '장보기 끝났어', '은행 가기 완료'",
    parameters={"task": {"type": "string", "description": "할 일 이름 (말한 그대로)"}},
    required=["task"],
    group=GROUP,
)
def complete_todo(task: str) -> ToolResult:
    t, err = _pick(task, include_done=False, verb="complete")
    if err:
        return err
    if is_event(t):
        return ToolResult(f"'{t['title']}'는 일정이라 완료 체크 안 해도 돼.")
    if t["status"] == "완료":
        return ToolResult(f"'{t['title']}'는 이미 완료돼 있어.")
    notion.update_task(t["id"], notion.task_props(status="완료"))
    return ToolResult(f"'{t['title']}' 완료 체크했어. 잘했네.", changed=True)


@tool(
    name="update_todo",
    description=(
        "할 일이나 일정의 내용을 고친다. '장보기 마감 토요일로 바꿔', 'hw4 진행 중으로', '시프 과제 중요로 표시해', "
        "'은행 가기를 통장 정리로 이름 바꿔', '랩미팅 일정 4시로 옮겨'. 바꾸라는 것만 넣는다"
    ),
    parameters={
        "task": {"type": "string", "description": "고칠 할 일·일정 이름 (말한 그대로)"},
        "title": {"type": "string", "description": "새 이름 (이름을 바꾸라고 할 때만)"},
        "due": {"type": "string", "description": _DUE_DESC + ". 일정이면 새 날짜·시각. 마감을 없애라고 하면 '없음'"},
        "status": {"type": "string", "enum": list(STATUSES), "description": "할 일을 일정으로 바꾸라고 하면 '일정'"},
        "priority": {"type": "string", "enum": list(PRIORITIES)},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "memo": {"type": "string", "description": "새 메모 (메모를 바꾸라고 할 때만)"},
    },
    required=["task"],
    group=GROUP,
)
def update_todo(task: str, title: str | None = None, due: str | None = None, status: str | None = None,
                priority: str | None = None, category: str | None = None, memo: str | None = None) -> ToolResult:
    due_val, err = _due_arg(due)
    if err:
        return err
    status = _choice(status, STATUSES)
    props = notion.task_props(title=(title or "").strip() or None, status=status, due=due_val,
                              category=_choice(category, CATEGORIES), priority=_choice(priority, PRIORITIES),
                              memo=memo if memo else None)
    if not props:
        return ToolResult("뭘 바꾸라는 건지 모르겠어. 마감·이름·상태 중에 말해 줘.", ask=True)
    t, err = _pick(task, include_done=True, verb="update", skip_due=due_val or None)
    if err:
        return err
    if is_event(t) and status == "완료":
        return ToolResult(f"'{t['title']}'는 일정이라 완료 체크 안 해도 돼.")
    event = (status or t["status"]) == EVENT
    if event and due_val is None:
        return ToolResult("일정은 날짜가 있어야 해. 날짜가 필요 없으면 할 일로 바꾸거나 지워 줘.", ask=True)
    if event and due_val:
        got, err = _when_arg(due, t if is_event(t) else None)
        if err:
            return err
        props |= notion.task_props(due=got[0], end=got[1])
    elif event and not t.get("due"):
        return ToolResult(f"'{t['title']}'는 날짜가 없어. 일정으로 바꾸려면 언제인지도 말해 줘.", ask=True)
    new = notion.update_task(t["id"], props)
    changes = []
    if "작업" in props:
        changes.append(f"이름 → {new['title']}")
    if "마감일" in props:
        changes.append(f"날짜 → {fmt_when(new)}" if event else f"마감 → {fmt_due(new['due']) or '없음'}")
    if "상태" in props:
        changes.append(f"상태 → {new['status']}")
    if "우선순위" in props:
        changes.append(f"우선순위 → {new['priority']}")
    if "카테고리" in props:
        changes.append(f"카테고리 → {new['category']}")
    if "메모" in props:
        changes.append("메모 바꿈")
    return ToolResult(f"'{t['title']}' 고쳤어: " + ", ".join(changes), changed=True)


@tool(
    name="delete_todo",
    description="할 일이나 일정을 목록에서 지운다. '장보기 할 일 지워', '금요일 미용실 일정 취소해줘' (다 했다는 말은 complete_todo)",
    parameters={"task": {"type": "string", "description": "지울 할 일·일정 이름 (말한 그대로)"}},
    required=["task"],
    confirm=True,
    group=GROUP,
)
def delete_todo(task: str, dry_run: bool = False) -> ToolResult:
    t, err = _pick(task, include_done=True, verb="delete")
    if err:
        return err
    if dry_run:
        return ToolResult(f"이거 지울게 (노션 휴지통으로): {_line(t)}", changed=True)
    notion.archive_task(t["id"])
    return ToolResult(f"'{t['title']}' 지웠어. 노션 휴지통에서 30일 동안은 되살릴 수 있어.", changed=True)
