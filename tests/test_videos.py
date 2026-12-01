"""영상 목록 읽기 (손으로 만든 HTML을 실제 크롬으로)."""
import unittest
from datetime import datetime

from karen.tools.lecture_watch.videos import list_videos


def row(i, week=13, badge="동영상", state="N", extra="", period="26-11-30 00:00 ~ 26-12-06 23:59"):
    return (f'<li class="learningRow" id="{i}" data-weekno="{week}" data-state="{state}"><span class="badge">{badge}</span>'
            f'<a data-act="titleDetailContents">{i} 제목</a><p>{period} 3분 / 23분 {extra}</p></li>')


HTML = "<ul>" + "".join([
    row("볼것"), row("다른주", week=14), row("완료", state="F"), row("자료", badge="자료"), row("미반영", extra="출석 미반영"),
    row("지남", period="26-10-01 00:00 ~ 26-10-05 23:59"), row("아직", period="26-12-10 00:00 ~ 26-12-16 23:59"),
    row("기간없음", period="")]) + "</ul>"


class Videos(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import Error, sync_playwright

        cls.pw = sync_playwright().start()
        try:
            cls.browser = cls.pw.chromium.launch(channel="chrome", headless=True)
        except Error as e:
            cls.pw.stop()
            raise unittest.SkipTest(f"크롬 없음: {e}")
        cls.page = cls.browser.new_page()
        cls.page.set_content(HTML)

    @classmethod
    def tearDownClass(cls):
        cls.browser.close()
        cls.pw.stop()

    def ids(self, now=datetime(2026, 12, 1), **k):
        return [v.row_id for v in list_videos(self.page, now=now, **k)[0]]

    def test_filters(self):
        todo, skipped = list_videos(self.page, now=datetime(2026, 12, 1))
        self.assertEqual([v.row_id for v in todo], ["볼것", "다른주"])
        self.assertEqual([("지남" in s, "아직" in s) for s in skipped], [(True, False), (False, True)])
        self.assertEqual(todo[0].total_min, 23)

    def test_week(self):
        self.assertEqual(self.ids(week=14), ["다른주"])

    def test_no_attend_option(self):
        self.assertIn("미반영", self.ids(skip_no_attend=False))

    def test_period_edges(self):
        self.assertIn("볼것", self.ids(datetime(2026, 12, 6, 23, 59)))
        self.assertNotIn("볼것", self.ids(datetime(2026, 12, 7)))
