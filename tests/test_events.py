"""일정 (완료 처리 없는 것): 때 풀기, 추가·보기·고치기·지우기 (가짜 노션)."""
import datetime as dt
import unittest
from unittest import mock

import tests  # noqa: F401
from karen import ask, mcp_server, notion, remind
from karen.tools import todo

NOW = dt.datetime(2026, 12, 23, 10, 0)  # 수요일


class FakeDT(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 23, 10, 0)


def T(day, hm):
    return f"2026-12-{day:02d}T{hm}:00+09:00"


def row(i, title, status, due=None, end=None):
    return dict(id=i, title=title, status=status, due=due, end=end, priority=None, category=None)


class When(unittest.TestCase):
    def test_parse(self):
        for text, want in (
                ("금요일 7시", (T(25, "07:00"), None)), ("금요일 저녁 7시", (T(25, "19:00"), None)), ("28일", ("2026-12-28", None)),
                ("금요일 3시부터 5시까지", (T(25, "15:00"), T(25, "17:00"))), ("내일 오전 10시부터 1시까지", (T(24, "10:00"), T(24, "13:00"))),
                ("내일 오후 7시~9시", (T(24, "19:00"), T(24, "21:00"))), ("내일 밤 11시부터 1시까지", (T(24, "23:00"), T(25, "01:00"))),
                ("내일 세시에서 네시 반", (T(24, "15:00"), T(24, "16:30"))), ("내일 2시부터 두 시간", (T(24, "14:00"), T(24, "16:00"))),
                ("내일 2시에 1시간 반 동안", (T(24, "14:00"), T(24, "15:30"))), ("내일 15:00~17:00", (T(24, "15:00"), T(24, "17:00"))),
                ("12월 28일부터 30일까지", ("2026-12-28", "2026-12-30")), ("28일부터 3일간", ("2026-12-28", "2026-12-30")),
                ("금요일부터 일요일까지", ("2026-12-25", "2026-12-27")), ("내일부터 모레까지", ("2026-12-24", "2026-12-25")),
                ("30일부터 1월 2일까지", ("2026-12-30", "2027-01-02")), ("28일 3시부터 30일까지", (T(28, "15:00"), T(30, "23:59"))),
                ("2026-12-28T15:00:00", (T(28, "15:00"), None)), ("2026-12-28 15:00:00~2026-12-28 17:00:00", (T(28, "15:00"), T(28, "17:00"))),
                ("언젠가", None), ("2026-13-40", None)):
            with self.subTest(text):
                self.assertEqual(todo.parse_when(text, NOW), want)


class Events(unittest.TestCase):
    def setUp(self):
        ask.clear()
        self.rows = [row("t1", "알고리즘 hw4", "할 일", T(24, "23:59")), row("e0", "랩미팅", "일정", T(22, "16:00")),
                     row("e1", "랩미팅", "일정", T(29, "10:00"), T(29, "11:00")), row("e2", "부산 여행", "일정", "2026-12-22", "2026-12-24"),
                     row("t2", "어대회 회의", "할 일", T(27, "14:00")), row("t3", "책 정리", "할 일")]
        self.archived = []

        def apply(r, props):
            if "작업" in props:
                r["title"] = props["작업"]["title"][0]["text"]["content"]
            if "상태" in props:
                r["status"] = props["상태"]["status"]["name"]
            if "마감일" in props:
                d = props["마감일"]["date"] or {}
                r["due"], r["end"] = d.get("start"), d.get("end")
            return r

        for obj, name, fn in ((notion, "query_tasks", lambda f=None: [dict(r) for r in self.rows]),
                              (notion, "update_task", lambda i, p: apply(self.get(i), p)),
                              (notion, "create_task", lambda p: (self.rows.append(apply(row("new", "", ""), p)), self.rows[-1])[1]),
                              (notion, "archive_task", self.archived.append), (todo.dt, "datetime", FakeDT)):
            p = mock.patch.object(obj, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def get(self, i):
        return next(r for r in self.rows if r["id"] == i)

    def test_add(self):
        r = todo.add_event("미용실", "금요일 저녁 7시부터 8시까지")
        self.assertTrue(r.ok and r.changed)
        self.assertEqual((self.get("new")["status"], self.get("new")["due"], self.get("new")["end"]), ("일정", T(25, "19:00"), T(25, "20:00")))
        self.assertIn("19:00~20:00", r.text)
        self.assertFalse(todo.add_event("미용실", "금요일 저녁 7시").changed)  # 같은 것 두 번
        self.assertTrue(todo.add_event("미용실", "다음 주 금요일").changed)  # 같은 이름 다른 날은 됨

    def test_add_asks(self):
        for when in (None, "", "언젠가", "매주 화요일 10시"):
            self.assertTrue(todo.add_event("회의", when).ask)
        self.assertEqual(len(self.rows), 6)

    def test_lists_are_separate(self):
        todos = todo.list_todos().text
        self.assertNotIn("랩미팅", todos)
        self.assertIn("hw4", todos)
        self.assertNotIn("랩미팅", todo.list_todos(include_done=True).text)
        ev = todo.list_events().text
        self.assertIn("일정 2개", ev)  # 지난 랩미팅은 빠지고, 진행 중인 여행은 들어감
        self.assertNotIn("hw4", ev)

    def test_list_when(self):
        for when, n in (("오늘", 1), ("이번 주", 1), ("다음 주", 1), ("이번 달", 2), ("다음 달", 0), ("29일", 1), ("2026-12-29", 1), ("주말", 0)):
            with self.subTest(when):
                text = todo.list_events(when).text
                self.assertEqual(sum(x in text for x in ("랩미팅", "부산 여행")), n, text)
        self.assertIn("랩미팅", todo.list_events("지난 것").text)
        self.assertTrue(todo.list_events("언젠가").ask)

    def test_move_keeps_the_rest(self):
        for due, want in (("30일", (T(30, "10:00"), T(30, "11:00"))), ("4시", (T(30, "16:00"), T(30, "17:00"))),
                          ("30일 2시부터 3시 반", (T(30, "14:00"), T(30, "15:30")))):
            with self.subTest(due):  # 지난 랩미팅은 후보에서 빠져서 되묻지 않음
                r = todo.update_todo("랩미팅", due=due)
                self.assertTrue(r.changed, r.text)
                self.assertEqual((self.get("e1")["due"], self.get("e1")["end"]), want)
        self.assertEqual(self.get("e0")["due"], T(22, "16:00"))

    def test_no_completion(self):
        for r in (todo.complete_todo("부산 여행"), todo.update_todo("부산 여행", status="완료")):
            self.assertFalse(r.changed)
            self.assertIn("일정이라", r.text)
        self.assertEqual(self.get("e2")["status"], "일정")

    def test_convert(self):
        self.assertTrue(todo.update_todo("어대회 회의", status="일정").changed)
        self.assertEqual((self.get("t2")["status"], self.get("t2")["due"]), ("일정", T(27, "14:00")))
        self.assertTrue(todo.update_todo("책 정리", status="일정").ask)  # 날짜가 없음
        self.assertTrue(todo.update_todo("부산 여행", due="없음").ask)

    def test_delete(self):
        self.assertIn("부산 여행", todo.delete_todo("부산 여행", dry_run=True).text)
        todo.delete_todo("부산 여행")
        self.assertEqual(self.archived, ["e2"])

    def test_mcp(self):
        self.assertIn("부산 여행", mcp_server.get_events("오늘"))
        self.assertNotIn("부산 여행", mcp_server.get_todos())
        with self.assertRaises(ValueError):
            mcp_server.get_events("언젠가")

    def test_reminder_words(self):
        text = remind.message([self.get("t1"), self.get("e1")], NOW)
        self.assertIn("마감이 코앞이야.\n- 알고리즘 hw4", text)
        self.assertIn("곧 있을 일정이야.\n- 랩미팅", text)


if __name__ == "__main__":
    unittest.main()
