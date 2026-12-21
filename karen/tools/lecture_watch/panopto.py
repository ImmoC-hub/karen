"""Panopto 플레이어·SSO 로그인 팝업을 다루는 브라우저 헬퍼 (상태 없는 함수들)."""
from __future__ import annotations

import time

from ...lms.auth import get_credentials

# 재생 상태: <video>가 있으면 그걸, 없으면(Panopto는 재생 전엔 <video>를 안 만든다) 플레이어 화면의 시간 표시로 읽는다
_VIDEO_JS = r"""() => {
    const v = document.querySelector('video');
    if (v && v.duration > 0) return {t: v.currentTime, d: v.duration, paused: v.paused, ended: v.ended};
    const player = document.querySelector('#player');
    if (!player) return null;
    const td = document.querySelector('#playbackControls .time-display') || document.querySelector('.time-display');
    const sec = s => (s || '').trim().split(':').reduce((a, x) => a * 60 + (+x || 0), 0);
    const t = sec(td && td.querySelector('.elapsed') && td.querySelector('.elapsed').innerText);
    const d = sec(td && td.querySelector('.duration') && td.querySelector('.duration').innerText);
    const pp = document.querySelector('#playbackControls .play-pause');
    const paused = player.classList.contains('is-splash') || !pp || (pp.title || '').toLowerCase() === 'play';
    return {t: t, d: d, paused: paused, ended: d > 0 && t >= d};
}"""

# Panopto 재생 버튼들. 'Play' 상태인 것만 누르므로 재생 중인 영상을 멈추지 않는다
_PLAY_BUTTONS = (
    "#playIconContainer",
    "#splashPlayIconContainer .play",
    "#playbackControls .play-pause[title='Play']",
)

_PLAY_JS = r"""() => { const v = document.querySelector('video'); if (v) { v.play().catch(() => {}); } }"""


def seek_to(frame, sec: float) -> bool:
    """재생 중인 <video>를 sec초로 옮긴다. <video>가 아직 없으면(재생 전) False."""
    try:
        return bool(frame.evaluate(
            "s => { const v = document.querySelector('video');"
            " if (!v || !(v.duration > 0)) return false; v.currentTime = Math.min(s, v.duration - 5); return true }", sec))
    except Exception:
        return False


def read_player_state(page) -> tuple[dict | None, object | None]:
    """페이지의 Panopto 프레임에서 재생 상태를 읽는다. (상태, 프레임) — 못 읽으면 (None, None)."""
    for fr in page.frames:
        if "panopto" in fr.url:
            try:
                st = fr.evaluate(_VIDEO_JS)
            except Exception:
                st = None
            if st:
                return st, fr
    return None, None


def select_cnu(popup) -> None:
    """SSO 폼의 '소속대학 선택'에서 충남대학교를 고른다.
    클릭 처리는 <a> 안의 이름 칸(span.clickUniv)에만 걸려 있어서 <a> 가운데(로고)를 누르면 선택이 안 된다."""
    popup.locator(".btn_univ_select").first.click(timeout=5_000)
    univ = popup.locator(".clickUniv[data-univno='CNU']").first
    univ.wait_for(state="visible", timeout=10_000)  # 목록은 열린 뒤 API로 채워진다
    univ.click(timeout=5_000)
    popup.wait_for_function("() => document.loginForm && document.loginForm.univ_no.value", timeout=5_000)


def sso_login(popup) -> str | None:
    """Panopto가 띄운 사캠 SSO 로그인 팝업을 저장된 계정으로 처리. 성공하면 None, 아니면 이유."""
    try:
        popup.wait_for_load_state("domcontentloaded", timeout=10_000)
        form = popup.locator("form[name=loginForm]")
        if not form.count() or not form.first.is_visible():
            return "로그인 폼 없음"  # 세션이 살아 있어 바로 넘어가는 경우
        creds = get_credentials()
        if creds is None:
            return "저장된 계정 없음"
        select_cnu(popup)
        popup.locator("#user_id").fill(creds[0])
        popup.locator("#user_password").fill(creds[1])
        form.locator("button[type=submit]").first.click()
        return None
    except Exception as e:
        return f"{type(e).__name__}: {str(e).splitlines()[0][:80]}"


def press_play(frame) -> str | None:
    """Panopto 플레이어의 재생 버튼을 누른다. 누른 버튼 이름, 없으면 <video>.play() 시도 후 None."""
    for sel in _PLAY_BUTTONS:
        btn = frame.locator(sel)
        try:
            if btn.count() and btn.first.is_visible():
                try:
                    btn.first.click(timeout=3_000)
                except Exception:  # 재생 아이콘이 계속 움직여서(깜빡임) '멈춰 있음'을 못 기다리면 직접 누른다
                    btn.first.evaluate("e => e.click()")
                return sel
        except Exception:
            pass
    try:
        frame.evaluate(_PLAY_JS)
    except Exception:
        pass
    return None


def click_signin(page) -> bool:
    """Panopto 임베드의 'Click to sign in and play video'를 누른다. 눌렀으면 True."""
    for fr in page.frames:
        if "panopto" not in fr.url:
            continue
        btn = fr.locator(".bounce-message-container")
        try:
            if btn.count() and btn.first.is_visible():
                btn.first.click(timeout=5_000)
                return True
        except Exception:
            pass
    return False


def dump_debug(ctx) -> str:
    """플레이어가 안 뜰 때 모든 탭의 주소·프레임·화면·HTML을 data/watch_debug/<시각>/ 에 저장."""
    from ...config import ROOT

    out = ROOT / "data" / "watch_debug" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    lines: list[str] = []
    for i, p in enumerate(ctx.pages):
        lines.append(f"[page {i}] {p.url}")
        for fr in p.frames:
            lines.append(f"    frame {fr.url[:300]}")
        try:
            p.screenshot(path=str(out / f"page{i}.png"))
        except Exception as e:
            lines.append(f"    screenshot err {e}")
        for k, fr in enumerate(p.frames):
            if k == 0 or "panopto" in fr.url or "SSO" in fr.url or fr.url == "about:blank":  # k==0: 사캠 페이지 자체(팝업 구조 확인용)
                try:
                    (out / f"page{i}_frame{k}.html").write_text(fr.content(), encoding="utf-8")
                except Exception:
                    pass
    (out / "pages.txt").write_text("\n".join(lines), encoding="utf-8")
    return str(out)
