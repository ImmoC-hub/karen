"""python -m karen.lms setpw   : 사이버캠퍼스 계정(학번/포털 비밀번호)을 Windows 자격 증명 관리자에 저장
python -m karen.lms forget  : 저장한 계정 삭제
python -m karen.lms login   : 저장한 계정으로 자동 로그인, 계정이 없으면 창을 열어 직접 로그인
python -m karen.lms status  : 로그인 상태 확인 (만료됐으면 저장한 계정으로 자동 로그인 시도)
python -m karen.lms videos 과목 [주차] : 지금 볼 수 있는 미완료 영상 목록 (재생 안 함)
python -m karen.lms watch 과목 [주차]  : 미완료 영상을 크롬 창에서 차례로 끝까지 재생 (Ctrl+C로 중지)
python -m karen.lms testplay 과목 행ID : 영상 하나를 30초만 틀어 Panopto 로그인·재생 확인 (완료한 영상으로 테스트)
python -m karen.lms check   : '사캠 확인'을 터미널에서 실행 (자료·과제 받기, 새 과제 노션 등록, 새 공지·영상 보고)
python -m karen.lms capture 과목 주차 : 그 주차 영상을 10초 간격으로 캡처해 PDF
python -m karen.lms notion  : 노션 통합(integration) 토큰을 자격 증명 관리자에 저장하고 할 일 목록 DB 접근 확인
"""
from __future__ import annotations

import getpass
import sys

from .auth import delete_credentials, get_credentials, set_credentials
from .browser import BASE, ensure_login, is_logged_in, open_context, save_cookies


def _manual_login() -> None:
    with open_context(headless=False) as ctx:
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(BASE)
        print("열린 창에서 사이버캠퍼스에 로그인하세요. 로그인이 끝나면 이 터미널에서 Enter.")
        input()
        ok = is_logged_in(page)
        print("로그인 상태:", ok)
        if ok:
            n = save_cookies(ctx)
            print(f"로그인 쿠키 {n}개 저장함 (창은 자동으로 닫혀요)")
        else:
            print("로그인이 확인되지 않아 저장하지 않았어요. 다시 시도해 주세요.")


def _videos_or_watch(cmd: str, rest: list[str]) -> None:
    """videos 과목 [주차] : 지금 볼 미완료 영상 목록만 (재생 안 함)
    watch  과목 [주차] : 터미널에서 직접 시청 실행 (Ctrl+C로 중지)"""
    import time

    from ..config import load_config
    from ..tools.lecture_watch import Watcher, list_videos
    from ..tools.lms_download import _open_course
    from ..tools.organize_files import resolve_course, resolve_course_smart

    if not rest:
        print(_videos_or_watch.__doc__)
        return
    cfg = load_config()
    course = resolve_course_smart(cfg, rest[0])
    week = int(rest[1]) if len(rest) > 1 else None
    if course is None:
        print("모르는 과목:", rest[0])
        return
    if cmd == "videos":
        with open_context(headless=True) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not ensure_login(page) or not _open_course(page, course):
                print("로그인 또는 과목 열기 실패")
                return
            todo, skipped = list_videos(page, week)
        print(f"볼 영상 {len(todo)}개:")
        for v in todo:
            print(f"  {v.week}주차 {v.title} ({v.total_min}분, ~{v.end:%m/%d %H:%M})")
        if skipped:
            print(f"기간 밖이라 건너뜀 {len(skipped)}개:")
            for s in skipped:
                print("  " + s)
        return
    w = Watcher(course, week, capture=False, mute=bool(cfg.watch.get("mute", True)))
    w.start()
    shown = 0
    try:
        while w.running:
            time.sleep(15)
            for line in w.log[shown:]:  # 새로 생긴 로그(Panopto 로그인, 완료/실패 등)
                print("   ", line)
            shown = len(w.log)
            print(time.strftime("%H:%M:%S"), w.status().splitlines()[0])
    except KeyboardInterrupt:
        w.stop()
    print(w.status())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "setpw":
        uid = input("학번: ").strip()
        pw = getpass.getpass("충남대 포털 비밀번호(입력해도 화면에 안 보여요): ")
        if not uid or not pw:
            print("비어 있어서 저장하지 않았어요.")
            return
        set_credentials(uid, pw)
        print("Windows 자격 증명 관리자에 저장했어요. 확인 삼아 로그인해 볼게요…")
        with open_context(headless=True) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            print("로그인 상태:", ensure_login(page))
    elif cmd == "forget":
        print("삭제했어요." if delete_credentials() else "저장된 계정이 없어요.")
    elif cmd == "login":
        if get_credentials() is None:
            _manual_login()
            return
        with open_context(headless=True) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            ok = ensure_login(page)
        print("로그인 상태:", ok)
        if not ok:
            print("자동 로그인 실패. 비밀번호가 바뀌었으면 setpw로 다시 저장하거나, 팝업(약관 등) 때문이면 창을 열어 직접 로그인할게요.")
            _manual_login()
    elif cmd in ("videos", "watch"):
        _videos_or_watch(cmd, sys.argv[2:])
    elif cmd == "testplay":
        from ..config import load_config
        from ..tools.lecture_watch import test_playback
        from ..tools.organize_files import resolve_course, resolve_course_smart

        if len(sys.argv) < 4:
            print("사용법: python -m karen.lms testplay 과목 행ID   (예: testplay 블체프 learning13_3_1)")
            return
        print(test_playback(resolve_course(load_config(), sys.argv[2]), sys.argv[3]))
    elif cmd == "notion":
        from .. import notion

        print("노션 → 설정 → 연결 → 통합 개발(https://www.notion.so/profile/integrations)에서 내부 통합을 만들고,")
        print("'할 일 목록' DB 오른쪽 위 ··· → 연결에 그 통합을 추가한 뒤 토큰(ntn_… / secret_…)을 붙여 넣으세요.")
        tok = getpass.getpass("노션 토큰(화면에 안 보여요): ").strip()
        if not tok:
            print("비어 있어서 저장하지 않았어요.")
            return
        try:
            title = notion.check(tok)
        except notion.NotionError as e:
            print("확인 실패:", e)
            print("저장하지 않았어요. DB에 통합을 연결했는지 확인해 주세요.")
            return
        notion.set_token(tok)
        print(f"저장했어요. DB '{title}'에 접근돼요.")
    elif cmd in ("check", "capture"):
        import time

        from ..config import load_config

        cfg = load_config()
        if cmd == "check":
            from ..tools.lms_check import Checker

            w = Checker(cfg, list(cfg.courses))
        else:
            from ..tools.lecture_watch.week_capture import WeekCapturer
            from ..tools.organize_files import resolve_course, resolve_course_smart

            if len(sys.argv) < 4:
                print("사용법: python -m karen.lms capture 과목 주차   (예: capture 컴구 13)")
                return
            w = WeekCapturer(resolve_course_smart(cfg, sys.argv[2]), int(sys.argv[3]))
        w.start()
        try:
            while w.running:
                time.sleep(5)
                print(time.strftime("%H:%M:%S"), w.status().splitlines()[0], flush=True)
        except KeyboardInterrupt:
            w.stop()
        print(w.summary())
        rp = getattr(w, "report_path", None) or getattr(w, "out", None)
        if rp:
            print("결과:", rp)
    elif cmd == "status":
        with open_context(headless=True) as ctx:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            print("로그인 상태:", ensure_login(page))
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
