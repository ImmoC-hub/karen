"""매일 사캠 확인: 언제 돌고, 언제 안 도는지."""
import datetime as dt
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401
from karen import daily, history
from karen.tools import lms_check

D = dt.datetime


class Due(unittest.TestCase):
    def test_due(self):
        day = dt.date(2026, 12, 23)
        for now, last, want in (
                (D(2026, 12, 23, 0, 30), "2026-12-22", True),  # 그날 처음 켬 → 바로
                (D(2026, 12, 23, 14), "2026-12-23", False),  # 다시 켬
                (D(2026, 12, 24, 0, 1), "2026-12-23", False), (D(2026, 12, 24, 8, 59), "2026-12-23", False),  # 켜진 채 날짜가 바뀜
                (D(2026, 12, 24, 9, 0), "2026-12-23", True), (D(2026, 12, 24, 13, 0), "2026-12-23", True),  # 자고 있다가 깨어남
                (D(2026, 12, 24, 9, 30), "2026-12-24", False), (D(2026, 12, 23, 14), "", True)):
            with self.subTest(now=now, last=last):
                self.assertEqual(daily.due(now, day, last), want)


class FakeChecker:
    def __init__(self, stopped=False):
        self.running, self.stopped = False, stopped


class Run(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.began, self.shown, self.checker = [], [], FakeChecker()
        for p in (mock.patch.object(daily, "STATE", Path(tmp.name) / "d.json"), mock.patch.object(daily, "EVERY", 0.02),
                  mock.patch.object(daily, "online", lambda: self.net),
                  mock.patch.object(lms_check, "begin", lambda auto: self.began.append(auto) or self.checker)):
            p.start()
            self.addCleanup(p.stop)
        self.net = True

    def go(self, **cfg):
        done = threading.Event()
        stop = daily.start(mock.Mock(daily=cfg), lambda c: (self.shown.append(c), done.set()), lambda: True, wait=0)
        done.wait(0.4)
        if stop:
            threading.Event().wait(0.1)  # 더 도는지 봄
            stop.set()
            threading.Event().wait(0.05)

    def test_once_a_day(self):
        self.go()
        self.assertEqual((self.began, len(self.shown), daily._last()), ([True], 1, dt.date.today().isoformat()))
        self.go()  # 같은 날 다시 켬
        self.assertEqual(len(self.began), 1)

    def test_offline_waits(self):
        self.net = False
        self.go()
        self.assertEqual((self.began, daily._last()), ([], ""))

    def test_stopped_is_not_done(self):
        self.checker = FakeChecker(stopped=True)
        self.go()
        self.assertEqual((self.shown, daily._last()), ([], ""))

    def test_off(self):
        self.go(lms_check=False)
        self.assertEqual(self.began, [])

    def test_auto_is_quiet(self):
        """자동 확인은 스스로 말하지 않고 이력에만 남김."""
        rec = []
        with mock.patch.object(lms_check.Checker, "start", lambda c: None), mock.patch.object(lms_check, "_active", None), \
                mock.patch.object(history, "record", lambda *a, **k: rec.append(k)), \
                mock.patch("karen.io.say") as say, mock.patch("karen.io.error") as err:
            c = REAL_BEGIN(auto=True)
            c.on_end("끝", None, True)
        self.assertEqual(rec, [{"by": "auto"}])
        say.assert_not_called()
        err.assert_not_called()


REAL_BEGIN = lms_check.begin

if __name__ == "__main__":
    unittest.main()
