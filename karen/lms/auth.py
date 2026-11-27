"""사이버캠퍼스 계정 저장과 자동 로그인.

계정은 파일이 아니라 Windows 자격 증명 관리자(keyring)에 저장한다.
`python -m karen.lms setpw` 로 한 번 등록해 두면, 세션이 만료됐을 때 Karen이 알아서 다시 로그인한다.
"""
from __future__ import annotations

SERVICE = "karen-cnu-lms"
_ID_KEY = "__user_id__"  # 학번은 이 이름으로, 비밀번호는 학번 이름으로 저장


def get_credentials() -> tuple[str, str] | None:
    import keyring

    uid = keyring.get_password(SERVICE, _ID_KEY)
    if not uid:
        return None
    pw = keyring.get_password(SERVICE, uid)
    return (uid, pw) if pw else None


def set_credentials(uid: str, pw: str) -> None:
    import keyring

    keyring.set_password(SERVICE, _ID_KEY, uid)
    keyring.set_password(SERVICE, uid, pw)


def delete_credentials() -> bool:
    import keyring
    from keyring.errors import PasswordDeleteError

    uid = keyring.get_password(SERVICE, _ID_KEY)
    if not uid:
        return False
    for key in (uid, _ID_KEY):
        try:
            keyring.delete_password(SERVICE, key)
        except PasswordDeleteError:
            pass
    return True


def auto_login(page, base: str) -> bool:
    """저장된 계정으로 로그인 폼을 채워 로그인한다. 성공하면 True."""
    creds = get_credentials()
    if creds is None:
        return False
    uid, pw = creds
    page.goto(base, wait_until="networkidle")
    if "dcs-lcms.cnu.ac.kr/login" not in page.url:
        return True  # 이미 로그인돼 있어 로그인 페이지로 안 넘어감
    form = page.locator("form[name=loginForm]")
    sw = form.locator("#cnu_auth")
    if sw.count() and not sw.is_checked():  # '충남대 포털 로그인' 스위치 (기본 켜짐)
        sw.check(force=True)
    form.locator("input[name=user_id]").fill(uid)
    form.locator("input[name=user_password]").fill(pw)
    form.locator("button.btn_login_normal").click()
    try:
        page.wait_for_url("https://dcs-learning.cnu.ac.kr/**", timeout=20_000)
    except Exception:
        return False  # 비밀번호 오류, 약관 동의·비밀번호 변경 팝업 등
    return True
