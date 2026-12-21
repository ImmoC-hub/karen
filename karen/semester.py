"""사캠의 '현재 학기'와 그 학기 내 과목을 읽어 data/semester.json 에 저장한다.

load_config() 가 이 파일이 있으면 config.toml 의 semester·[[courses]] 대신 여기 적힌 학기·과목을 쓴다.
- 과목 이름이 config.toml 의 과목(이름·별칭, 띄어쓰기 무시)과 같으면 거기 적은 폴더·별칭·하위폴더 규칙을 그대로 씀
- 없으면 사캠 이름으로 새 과목을 만듦 (폴더 = 띄어쓰기 뺀 이름)
- 학기는 사캠이 '현재'로 잡은 학기를 그대로 따름 (계절학기 포함. 내 과목이 없으면 확인할 과목도 없음)
"""
from __future__ import annotations

import json
import re
from datetime import datetime

from .config import ROOT

STATE = ROOT / "data" / "semester.json"

# 사캠 term_cd → 강의자료 학기 폴더 이름 끝 (예전부터 쓰던 '2026-1', '2026-2' 형식 유지)
_REGULAR = {"10": "1", "20": "2"}

_CALL = """(a) => new Promise(res => {
    try { comm.send(a[0], a[1], "post", d => res(d)); } catch (e) { res({__error: String(e)}); }
    setTimeout(() => res({__error: "timeout"}), 15000);
})"""


class AgreementRequired(Exception):
    """사캠이 '생성형 AI 교수·학습 활용 기본 원칙' 동의 전에는 강의실을 못 쓰게 막음."""


AGREE_MSG = ("사캠이 '생성형 AI 교수·학습 활용 기본 원칙'에 동의해야 강의실을 열어 줘. "
             "사캠에 직접 들어가서 동의하고 다시 시켜 줘.")


def norm(s: str) -> str:
    return re.sub(r"\s+", "", s or "")


def folder_name(year: str, term_cd: str, term_nm: str) -> str:
    return f"{year}-{_REGULAR.get(term_cd) or norm(term_nm) or term_cd}"


def load() -> dict | None:
    try:
        d = json.loads(STATE.read_text(encoding="utf-8"))
        return d if d.get("semester") and isinstance(d.get("courses"), list) else None
    except Exception:
        return None


def _call(page, path: str, param: dict | None = None) -> dict:
    d = page.evaluate(_CALL, [path, param])
    if not isinstance(d, dict) or "__error" in d:
        raise RuntimeError(f"사캠 {path} 응답 이상: {str(d)[:100]}")
    return d


def fetch(page) -> dict:
    """로그인된 page(사캠 /home 에 있어야 comm.send 가 있음)에서 현재 학기와 내 과목을 읽음."""
    if not page.evaluate("() => typeof comm !== 'undefined' && typeof comm.send === 'function'"):
        from .lms.browser import BASE

        page.goto(f"{BASE}/home", wait_until="networkidle")
    user = _call(page, "/user/getUserInfo")
    if user.get("user_type") in ("S", "P") and user.get("ai_agree_yn") != "Y":
        raise AgreementRequired(AGREE_MSG)
    terms = _call(page, "/term/getYearTermList").get("list") or []
    # 사캠 화면과 같은 순서: 사용자 정보의 현재 학기 → 목록의 current_term_yn
    cur = next((t for t in terms if t.get("term_year") == user.get("cur_term_year")
                and str(t.get("term_cd")) == str(user.get("cur_term_cd"))), None) \
        or next((t for t in terms if t.get("current_term_yn") == "Y"), None)
    if cur is None:
        raise RuntimeError("사캠에서 현재 학기를 못 찾았어.")
    d = _call(page, "/course/getStdMyCourseList",
              {"term_year": cur["term_year"], "term_cd": cur["term_cd"], "is_current": "Y"})
    courses = [{"name": c["course_nm"].strip(), "id": c.get("course_id")}
               for c in d.get("course_list") or [] if (c.get("course_nm") or "").strip()]
    return {
        "term_year": cur["term_year"], "term_cd": str(cur["term_cd"]), "term_nm": cur.get("term_nm", ""),
        "semester": folder_name(cur["term_year"], str(cur["term_cd"]), cur.get("term_nm", "")),
        "courses": courses,
    }


def label(d: dict) -> str:
    return f"{d['term_year']}년 {d.get('term_nm') or d['semester']}"


def diff(old: dict | None, new: dict) -> str | None:
    """바뀐 게 있으면 사용자에게 알릴 한 줄, 없으면 None."""
    names = [c["name"] for c in new["courses"]]
    if old and old.get("semester") == new["semester"]:
        before = {norm(c["name"]) for c in old.get("courses", [])}
        after = {norm(n) for n in names}
        if before == after:
            return None
        add = [n for n in names if norm(n) not in before]
        gone = [c["name"] for c in old["courses"] if norm(c["name"]) not in after]
        bits = ([f"추가 {', '.join(add)}"] if add else []) + ([f"빠짐 {', '.join(gone)}"] if gone else [])
        return f"사캠 {label(new)} 과목이 바뀌어서 맞췄어 ({'; '.join(bits)})."
    if not names:
        return f"사캠 학기가 {label(new)}로 바뀌었는데, 이번 학기엔 내 과목이 없어."
    return f"사캠 학기가 {label(new)}로 바뀌어서 과목 {len(names)}개로 맞췄어: {', '.join(names)}."


def sync(page) -> str | None:
    """사캠에서 읽어 저장하고 학기 폴더·과목 폴더를 만든다. 바뀐 게 있으면 알릴 말을 돌려줌.
    동의가 필요하면 AgreementRequired, 그 밖의 실패는 예외 (부르는 쪽에서 예전 목록으로 계속)."""
    new = fetch(page)
    old = load()
    msg = diff(old, new)
    if msg is not None or old is None:
        new["checked"] = datetime.now().isoformat(timespec="seconds")
        STATE.parent.mkdir(parents=True, exist_ok=True)
        STATE.write_text(json.dumps(new, ensure_ascii=False, indent=1), encoding="utf-8")
        try:
            from .config import load_config

            cfg = load_config()
            for c in cfg.courses:
                (cfg.semester_dir / c.folder).mkdir(parents=True, exist_ok=True)
        except Exception:
            pass
    return msg
