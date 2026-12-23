"""노션 '할 일 목록' DB에 새 과제를 올린다 (Notion 공식 API, 표준 라이브러리 urllib만 사용).

토큰은 파일이 아니라 Windows 자격 증명 관리자(keyring)에 저장한다: `python -m karen.lms notion`
노션에서 할 일 목록 DB 오른쪽 위 ··· → 연결(Connections)에 그 통합(integration)을 추가해야 쓸 수 있다.
DB는 config.toml [notion] database_id (없으면 아래 기본값).
"""
from __future__ import annotations

import difflib
import json
import re
import urllib.error
import urllib.request

SERVICE = "karen-notion"
_KEY = "token"
API = "https://api.notion.com/v1"
VERSION = "2022-06-28"
DEFAULT_DB = "3822633cecde8034aec9d46195b7cc08"  # 💀 할 일 목록
EVENT = "일정"  # 상태가 이것이면 할 일이 아니라 일정 (완료 처리 없음. 날짜는 '마감일' 칸을 같이 씀)


class NotionError(Exception):
    pass


def get_token() -> str | None:
    import keyring

    return keyring.get_password(SERVICE, _KEY)


def set_token(token: str) -> None:
    import keyring

    keyring.set_password(SERVICE, _KEY, token)


def database_id(cfg=None) -> str:
    if cfg is None:
        from .config import load_config

        cfg = load_config()
    return str(cfg.notion.get("database_id") or DEFAULT_DB).replace("-", "")


def _call(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    token = token or get_token()
    if not token:
        raise NotionError("노션 토큰이 저장 안 돼 있어 (`python -m karen.lms notion`)")
    req = urllib.request.Request(
        API + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        method=method,
        headers={"Authorization": f"Bearer {token}", "Notion-Version": VERSION, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("message", "")
        except Exception:
            msg = ""
        if e.code == 404:
            msg = "DB를 못 찾았어. 노션 DB의 '연결'에 Karen 통합 추가했는지 확인해 봐. " + msg
        raise NotionError(f"노션 API {e.code}: {msg}") from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise NotionError(f"노션에 연결을 못 했어 (네트워크): {e}") from e


def check(token: str | None = None, cfg=None) -> str:
    """토큰과 DB 접근 확인. DB 제목을 돌려준다."""
    d = _call("GET", f"/databases/{database_id(cfg)}", token=token)
    return "".join(t.get("plain_text", "") for t in d.get("title", [])) or "(제목 없음)"


def _key(s: str) -> str:
    return re.sub(r"[\s\-_()\[\]·:,.]+", "", s or "").lower()


def same_task(name: str, title: str) -> bool:
    """사캠 과제 이름과 노션 제목이 같은 과제인지. 숫자(주차·회차·번호)는 꼭 같아야 하고, 글자는 대체로 비슷하면 됨.
    ('과제 2 - Solidity 기초 강의 복습…' ≈ '블록체인 개론 과제 2 - Solidity 기초 복습…', '13주 2회차' ≠ '13주 1회차')"""
    a, b = _key(name), _key(title)
    if not a or not b:
        return False
    if a in b:
        return True
    na, nb = re.findall(r"\d+", a), re.findall(r"\d+", b)
    if na != [x for x in nb if x in na][: len(na)] or any(x not in nb for x in na):
        return False
    if na and len(nb) > len(na) + 1:
        return False
    common = difflib.SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, len(b)).size
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.6 or common >= max(6, int(len(a) * 0.5))


def find_task(name: str, aliases: tuple[str, ...] = (), cfg=None) -> str | None:
    """할 일 목록에 같은 과제가 이미 있으면 그 URL (직접 만들어 둔 과제와 중복 방지). 학습 카테고리 최근 200개를 본다.
    aliases(과목명·줄임말)가 제목에 있으면 비슷하기만 해도 같은 과제로, 없으면 과제 이름이 통째로 들어 있어야 같다고 본다."""
    keys = [_key(a) for a in aliases if len(_key(a)) >= 2]
    body: dict = {"filter": {"and": [{"property": "카테고리", "select": {"equals": "학습"}},
                                     {"property": "상태", "status": {"does_not_equal": EVENT}}]},
                  "sorts": [{"timestamp": "created_time", "direction": "descending"}], "page_size": 100}
    for _ in range(2):
        res = _call("POST", f"/databases/{database_id(cfg)}/query", body)
        for p in res.get("results", []):
            t = p.get("properties", {}).get("작업", {}).get("title", [])
            title = "".join(x.get("plain_text", "") for x in t)
            if any(k in _key(title) for k in keys):
                hit = same_task(name, title)
            else:
                hit = len(_key(name)) >= 8 and _key(name) in _key(title)
            if hit:
                return p.get("url")
        if not res.get("has_more"):
            break
        body["start_cursor"] = res.get("next_cursor")
    return None


def _para(text: str, bold_label: str | None = None, link: str | None = None) -> dict:
    rich = []
    if bold_label:
        rich.append({"type": "text", "text": {"content": bold_label}, "annotations": {"bold": True}})
    rich.append({"type": "text", "text": {"content": text[:1900], "link": {"url": link} if link else None}})
    return {"object": "block", "type": "paragraph", "paragraph": {"rich_text": rich}}


def add_task(title: str, due_iso: str | None, memo: str, course: str, period: str, content: str,
             files: list[str], link: str, cfg=None) -> str:
    """할 일 목록에 과제 한 줄 추가. 만든 페이지 URL을 돌려준다."""
    props = {
        "작업": {"title": [{"text": {"content": title[:200]}}]},
        "카테고리": {"select": {"name": "학습"}},
        "상태": {"status": {"name": "할 일"}},
        "메모": {"rich_text": [{"text": {"content": memo[:1900]}}]},
    }
    if due_iso:
        props["마감일"] = {"date": {"start": due_iso}}
    children = [_para(course, "과목: "), _para(period, "제출 기간: ")]
    if files:
        children.append(_para(", ".join(files), "첨부: "))
    for chunk in [c for c in content.split("\n") if c.strip()][:40]:
        children.append(_para(chunk))
    children.append(_para("사이버캠퍼스 과제", "제출처: ", link=link))
    page = _call("POST", "/pages", {"parent": {"database_id": database_id(cfg)}, "properties": props, "children": children})
    return page.get("url", "")


# ── 할 일 CRUD (karen/tools/todo.py 에서 씀) ──────────────────────────────

def _plain(rich: list) -> str:
    return "".join(x.get("plain_text", "") for x in rich or [])


def task_from_page(p: dict) -> dict:
    """노션 페이지 → {id, url, title, status, due, end, category, priority, memo}"""
    pr = p.get("properties", {})

    def sel(name: str) -> str | None:
        v = pr.get(name, {})
        return (v.get(v.get("type", "")) or {}).get("name") if v else None

    return {
        "id": p.get("id", ""),
        "url": p.get("url", ""),
        "title": _plain(pr.get("작업", {}).get("title", [])),
        "status": sel("상태"),
        "due": ((pr.get("마감일", {}).get("date") or {}).get("start")),
        "end": ((pr.get("마감일", {}).get("date") or {}).get("end")),  # 일정이 끝나는 때 (없으면 None)
        "category": sel("카테고리"),
        "priority": sel("우선순위"),
        "memo": _plain(pr.get("메모", {}).get("rich_text", [])),
    }


def query_tasks(filter_: dict | None = None, limit: int = 1000, cfg=None) -> list[dict]:
    """할 일 목록 조회 (마감일 빠른 순, 마감 없는 건 뒤)."""
    body: dict = {"sorts": [{"property": "마감일", "direction": "ascending"}], "page_size": min(100, limit)}
    if filter_:
        body["filter"] = filter_
    out: list[dict] = []
    while len(out) < limit:
        res = _call("POST", f"/databases/{database_id(cfg)}/query", body)
        out += [task_from_page(p) for p in res.get("results", [])]
        if not res.get("has_more"):
            break
        body["start_cursor"] = res.get("next_cursor")
    return out[:limit]


def task_props(title: str | None = None, status: str | None = None, due: str | None | bool = False,
               category: str | None = None, priority: str | None = None, memo: str | None = None,
               end: str | None = None) -> dict:
    """바꿀 값만 노션 속성으로. due=None 이면 마감일 지우기, False면 그대로. end는 due와 같이 줄 때만."""
    props: dict = {}
    if title is not None:
        props["작업"] = {"title": [{"text": {"content": title[:200]}}]}
    if status is not None:
        props["상태"] = {"status": {"name": status}}
    if due is not False:
        props["마감일"] = {"date": {"start": due, "end": end} if due else None}
    if category is not None:
        props["카테고리"] = {"select": {"name": category}}
    if priority is not None:
        props["우선순위"] = {"select": {"name": priority}}
    if memo is not None:
        props["메모"] = {"rich_text": [{"text": {"content": memo[:1900]}}]}
    return props


def create_task(props: dict, cfg=None) -> dict:
    return task_from_page(_call("POST", "/pages", {"parent": {"database_id": database_id(cfg)}, "properties": props}))


def update_task(page_id: str, props: dict) -> dict:
    return task_from_page(_call("PATCH", f"/pages/{page_id}", {"properties": props}))


def archive_task(page_id: str) -> None:
    """지우기 = 노션 휴지통으로 (30일 안에 되살릴 수 있음)."""
    _call("PATCH", f"/pages/{page_id}", {"archived": True})
