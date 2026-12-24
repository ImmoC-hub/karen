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

    def test_watched_with_seconds(self):
        page = self.browser.new_page()
        page.set_content("<ul>" + row("초", extra="").replace("3분 / 23분", "6분 12초 / 23분") + "</ul>")
        v = list_videos(page, now=datetime(2026, 12, 1))[0][0]
        page.close()
        self.assertEqual(v.total_min, 23)

    def test_week(self):
        self.assertEqual(self.ids(week=14), ["다른주"])

    def test_no_attend_option(self):
        self.assertIn("미반영", self.ids(skip_no_attend=False))

    def test_period_edges(self):
        self.assertIn("볼것", self.ids(datetime(2026, 12, 6, 23, 59)))
        self.assertNotIn("볼것", self.ids(datetime(2026, 12, 7)))


class ListenExtraTest(unittest.TestCase):
    """영상이 끝나도 3분 더 재생한 뒤에 '학습종료'를 누른다."""

    def run_watch(self, stop_at=None):
        from unittest import mock

        from karen.tools.lecture_watch import watcher as m
        from karen.tools.lecture_watch.videos import Video

        now = [1000.0]
        w = m.Watcher.__new__(m.Watcher)
        w.log, w.finished_at, w.plays = [], None, 0
        w._stop = mock.Mock()
        w._stop.wait.side_effect = lambda s: now.__setitem__(0, now[0] + s)
        w._stop.is_set.side_effect = lambda: stop_at is not None and now[0] >= 1000 + stop_at
        w._check_login = w._dismiss_modal = lambda page: None
        w._handle_popups = lambda *a: False
        w._finish_study = lambda page: setattr(w, "finished_at", now[0] - 1000)
        play = mock.Mock(return_value="btn")
        ended = {"t": 600, "d": 600, "paused": True, "ended": True}
        t = datetime(2026, 12, 1)
        with mock.patch.object(m.time, "time", lambda: now[0]), mock.patch.object(m, "save_cookies"), \
                mock.patch.object(m, "read_player_state", return_value=(ended, object())), \
                mock.patch.object(m, "press_play", play):
            ok, why = w._watch_one(mock.Mock(), mock.Mock(), Video("a", 1, "강의", 10, t, t))
        return w, ok, why, play

    def test_waits_three_minutes(self):
        w, ok, _, play = self.run_watch()
        self.assertTrue(ok)
        self.assertGreaterEqual(w.finished_at, 180)
        self.assertLess(w.finished_at, 210)
        self.assertTrue(play.called)

    def test_stop_during_extra(self):
        w, ok, why, _ = self.run_watch(stop_at=60)
        self.assertEqual((ok, why, w.finished_at), (False, "중지됨", None))


class NoAttendChoiceTest(unittest.TestCase):
    """출석 미반영 영상은 다른 영상이 있든 없든 볼지 물어본다."""

    def setUp(self):
        from karen import io as kio
        from karen.tools.lecture_watch.videos import Video
        from karen.tools.lecture_watch.watcher import Watcher

        self.kio, self.asked = kio, []
        self._old = kio.confirm
        self.w = Watcher.__new__(Watcher)
        self.w.log = []
        t = datetime(2026, 12, 1)
        self.a = ("과목", Video("a", 1, "본강의", 10, t, t))
        self.b = ("과목", Video("b", 1, "참고", 10, t, t, no_attend=True))

    def tearDown(self):
        self.kio.confirm = self._old

    def run_with(self, plan, answer):
        self.kio.confirm = lambda q: (self.asked.append(q), answer)[1]
        return self.w._choose_no_attend(plan, False)

    def test_mixed_yes(self):
        self.assertEqual(self.run_with([self.a, self.b], True), [self.a, self.b])
        self.assertEqual(len(self.asked), 1)

    def test_mixed_no(self):
        self.assertEqual(self.run_with([self.a, self.b], False), [self.a])

    def test_only_no_attend_asks_too(self):
        self.assertEqual(self.run_with([self.b], False), [])
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.run_with([self.b], True), [self.b])
