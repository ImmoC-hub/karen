"""사이버캠퍼스용 브라우저 세션.

Karen 전용 Chrome 프로필(data/chrome-profile)을 쓴다.
사이트가 '세션 쿠키'(브라우저를 닫으면 사라지는 쿠키)로 로그인을 유지하므로 프로필만으로는 로그인이 안 남는다.
그래서 로그인이 확인될 때마다 쿠키를 data/lms_cookies.json 에 저장하고 다음 실행 때 다시 넣는다.
서버 쪽 세션까지 만료됐으면, 자격 증명 관리자에 저장된 계정(auth.py)으로 자동 로그인한다.
"""
from __future__ import annotations

import json
from contextlib import contextmanager

from ..config import ROOT

BASE = "https://dcs-learning.cnu.ac.kr"
PROFILE = ROOT / "data" / "chrome-profile"
COOKIES = ROOT / "data" / "lms_cookies.json"  # 로그인 토큰이 들어 있음. 공유 금지


@contextmanager
def open_context(headless: bool = True, args: list[str] | None = None, profile: str | None = None):
    """profile: 다른 작업(시청 중 사캠 확인·캡처 등)과 동시에 돌 때 쓸 별도 프로필 이름. 로그인은 쿠키 파일로 공유된다."""
    from playwright.sync_api import sync_playwright

    prof = PROFILE if profile is None else PROFILE.with_name(f"chrome-profile-{profile}")
    prof.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(prof), channel="chrome", headless=headless, accept_downloads=True, args=args or []
        )
        if COOKIES.exists():
            ctx.add_cookies(json.loads(COOKIES.read_text(encoding="utf-8")))
        ctx.karen_logged_in = False
        try:
            yield ctx
        finally:
            if ctx.karen_logged_in:  # 작업하는 동안 연장된 세션을 다음 실행을 위해 저장
                try:
                    save_cookies(ctx)
                except Exception:
                    pass
            ctx.close()


COOKIE_DOMAINS = ("cnu.ac.kr", "panopto.com")  # 사캠·로그인 서버 + 영상(Panopto). 둘 다 세션 쿠키로 로그인을 유지함


def save_cookies(ctx) -> int:
    cookies = [c for c in ctx.cookies() if any(d in c["domain"] for d in COOKIE_DOMAINS)]
    COOKIES.write_text(json.dumps(cookies, ensure_ascii=False), encoding="utf-8")
    return len(cookies)


class LoggedOut(Exception):
    """작업 도중 사캠 로그인이 풀림 (다른 곳에서 로그인, 세션 만료 등). 자동으로 다시 로그인하지 않고 멈춰서 보고한다."""


class BrowserClosed(Exception):
    """캐런이 쓰던 브라우저 창(또는 브라우저 전체)이 바깥에서 닫힘."""


def is_closed_error(e: BaseException) -> bool:
    """Playwright가 '창/브라우저가 닫혔다'고 낸 오류인지."""
    return isinstance(e, BrowserClosed) or type(e).__name__ == "TargetClosedError" or "has been closed" in str(e)


def on_login_page(page) -> bool:
    """사캠이 로그인 페이지로 돌려보낸 상태인지. 잠깐 거쳐 가는 경우도 있어 몇 초 뒤 다시 본다."""
    for wait in (3_000, 0):
        if "dcs-lcms.cnu.ac.kr/login" not in page.url:
            return False
        if wait:
            page.wait_for_timeout(wait)
    return True


def is_logged_in(page) -> bool:
    """홈에서 '로그아웃' 버튼이 보이면 로그인 상태."""
    page.goto(f"{BASE}/home", wait_until="domcontentloaded")
    page.wait_for_timeout(1500)
    return page.get_by_role("button", name="로그아웃").count() > 0


def ensure_login(page) -> bool:
    """로그인 상태로 만든다. 세션이 살아 있으면 그대로, 만료됐으면 저장된 계정으로 자동 로그인."""
    from .auth import auto_login

    ok = is_logged_in(page) or (auto_login(page, BASE) and is_logged_in(page))
    if ok:
        page.context.karen_logged_in = True
        save_cookies(page.context)
    return ok
