"""마감 알림 (시각을 바꿔 가며)."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from karen import notion, remind


def task(i, due, status="할 일"):
    return dict(id=i, title=i, due=due, status=status, priority=None)


class Remind(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tasks, self.shown = [], []
        for p in (mock.patch.object(remind, "STATE", Path(tmp.name) / "r.json"),
                  mock.patch.object(notion, "query_tasks", lambda f=None: self.tasks)):
            p.start()
            self.addCleanup(p.stop)

    def at(self, *a):
        return [t["id"] for t in remind.check(self.shown.append, dt.datetime(*a))]

    def test_window_and_once(self):
        self.tasks = [task("a", "2026-12-02T23:59:00+09:00")]
        self.assertEqual(self.at(2026, 12, 1, 8, 59), [])
        self.assertEqual(self.at(2026, 12, 1, 9), ["a"])  # 23:59 마감은 전날 아침 9시부터
        self.assertEqual(self.at(2026, 12, 2, 10), [])  # 한 번만 (기록 파일에서 읽음)
        self.assertEqual(len(self.shown), 1)

    def test_morning_due_is_24h(self):
        self.tasks = [task("a", "2026-12-03T08:00:00+09:00")]
        self.assertEqual(self.at(2026, 12, 2, 7, 59), [])
        self.assertEqual(self.at(2026, 12, 2, 8), ["a"])

    def test_changed_due_again(self):
        self.tasks = [task("a", "2026-12-02T12:00:00+09:00")]
        self.at(2026, 12, 1, 13)
        self.tasks = [task("a", "2026-12-04T12:00:00+09:00")]
        self.assertEqual(self.at(2026, 12, 1, 14), [])
        self.assertEqual(self.at(2026, 12, 3, 14), ["a"])

    def test_date_only_is_end_of_day(self):
        self.tasks = [task("a", "2026-12-02")]
        self.assertEqual(self.at(2026, 12, 1, 8), [])
        self.assertEqual(self.at(2026, 12, 2, 20), ["a"])

    def test_skips(self):
        self.tasks = [task("지남", "2026-12-01T09:00:00+09:00"), task("완료", "2026-12-01T20:00:00+09:00", "완료"),
                      task("없음", None)]
        self.assertEqual(self.at(2026, 12, 1, 10), [])

    def test_broken_state_file(self):
        remind.STATE.write_text("{", encoding="utf-8")
        self.tasks = [task("a", "2026-12-01T20:00:00+09:00")]
        self.assertEqual(self.at(2026, 12, 1, 10), ["a"])
