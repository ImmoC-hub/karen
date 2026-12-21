"""할 일 찾기·되묻기 (가짜 노션 목록, LLM 없음)."""
import datetime as dt
import unittest
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import ask, convo, history, io, main, notion
from karen.router import Call, RouteResult
from karen.tools import todo

TODAY = dt.date(2026, 12, 1)  # 화요일


class FakeDT(dt.datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 1, 10, 0)


class FakeRouter:
    def __init__(self):
        self.seen = []

    def route(self, text, context=""):
        self.seen.append(text)
        return RouteResult()


class Base(unittest.TestCase):
    def setUp(self):
        ask.clear()
        convo.clear()
        self.acts, self.said, self.errors, self.confirms = [], [], [], []
        rows = [("시프 과제 (Malloclab 1)", 0), ("시프 과제 (Malloclab 2)", 6), ("알고리즘 hw4", 1),
                ("인문고전 13주 1회차 과제", 1), ("인문고전 13주 2회차 과제", 3), ("금요일 회의 준비", 10), ("팀 회의", None)]
        self.tasks = [dict(id=f"p{i}", title=n, status="할 일", priority=None, category=None,
                           due=None if d is None else f"{TODAY + dt.timedelta(d)}T23:59:00+09:00")
                      for i, (n, d) in enumerate(rows)]
        self.router = FakeRouter()

        def update(i, props):
            self.acts.append(("완료" if "상태" in props else "고침", i))
            return next(t for t in self.tasks if t["id"] == i)

        for obj, name, fn in (
                (notion, "query_tasks", lambda f=None: list(self.tasks)), (notion, "update_task", update),
                (notion, "archive_task", lambda i: self.acts.append(("지움", i))), (io, "say", self.said.append),
                (io, "error", lambda s, *a, **k: self.errors.append(s)),
                (io, "confirm", lambda q: (self.confirms.append(q), True)[1]),
                (history, "record", lambda *a: None), (main, "chat", lambda *a: None),
                (todo.dt, "datetime", FakeDT)):
            p = mock.patch.object(obj, name, fn)
            p.start()
            self.addCleanup(p.stop)

    def run_tool(self, task, op="complete_todo", **args):
        main.run_calls([Call(op, {"task": task, **args})])

    def again(self):
        ask.clear()
        for x in (self.acts, self.errors, self.said, self.router.seen):
            x.clear()


class Find(Base):
    def test_by_deadline(self):
        for q, want in (("시프 과제 오늘까지", "p0"), ("시프 과제 오늘까지인거", "p0"), ("오늘까지인 시프 과제", "p0"),
                        ("오늘 마감인 거", "p0"), ("인문고전 과제 내일까지", "p3"), ("시프 과제 12월 7일까지", "p1"),
                        ("시프 과제 다음 주", "p1"), ("알고리즘 hw4", "p2"), ("금요일 회의 준비", "p5"),
                        ("시프과제 mallocLab1", "p0"), ("멀록랩 오늘까지인거", "p0"), ("말록랩 2", "p1"), ("멀록 랩2", "p1")):
            with self.subTest(q):
                self.again()
                self.run_tool(q)
                self.assertEqual(self.acts, [("완료", want)])

    def test_unsure_asks(self):
        for q in ("시프 과제", "멀록랩", "우주여행 오늘까지인거", "시프 과제 어제까지", "인문고전 과제"):
            with self.subTest(q):
                self.again()
                self.run_tool(q)
                self.assertEqual((self.acts, self.errors), ([], []))
                self.assertIsNotNone(ask.current())

    def test_new_due_is_not_a_search_word(self):
        self.run_tool("알고리즘 hw4 토요일", "update_todo", due="토요일")
        self.assertEqual(self.acts, [("고침", "p2")])

    def test_missing_is_error(self):
        self.run_tool("우주여행")
        self.assertTrue(self.errors)

    def test_bad_arg_is_question(self):
        self.run_tool("알고리즘 hw4", "update_todo")
        self.assertEqual(self.errors, [])


class Answer(Base):
    def ask(self, say, q="시프 과제", op="complete_todo"):
        self.again()
        self.run_tool(q, op)
        main.handle(self.router, say)

    def test_picks(self):
        for say, want in (("1번", "p0"), ("2번", "p1"), ("두 번째 거", "p1"), ("마지막 거", "p1"), ("오늘 거", "p0"),
                          ("오늘까지인 거", "p0"), ("malloclab 2", "p1"), ("malloclab2 완료해줘", "p1"), ("2번이요", "p1"), ("멀록랩 2", "p1"), ("말록 랩 1", "p0")):
            with self.subTest(say):
                self.ask(say)
                self.assertEqual((self.acts, self.router.seen), ([("완료", want)], []))

    def test_stays_asking(self):
        for say in ("둘 다", "3번", "시프 과제"):
            with self.subTest(say):
                self.ask(say)
                self.assertEqual((self.acts, self.router.seen), ([], []))
                self.assertIsNotNone(ask.current())

    def test_cancel(self):
        for say in ("취소", "됐어"):
            with self.subTest(say):
                self.ask(say)
                self.assertEqual((self.acts, self.router.seen, ask.current()), ([], [], None))

    def test_other_words_are_new_commands(self):
        for say in ("1번 말고", "1번 아니고 2번", "내일 할 일 뭐 있어?", "malloclab 1 지워줘", "고마워", "시프 자료 받아줘", "응"):
            with self.subTest(say):
                self.ask(say)
                self.assertEqual((self.acts, self.router.seen, ask.current()), ([], [say], None))

    def test_single_candidate_yes(self):
        self.ask("응 맞아", q="우주여행 오늘까지인거")
        self.assertEqual(self.acts, [("완료", "p0")])

    def test_number_conflicts_with_title(self):
        self.tasks[0], self.tasks[1] = self.tasks[1], self.tasks[0]
        self.ask("1")
        self.assertEqual(self.acts, [])
        self.assertIsNotNone(ask.current())

    def test_delete_still_confirms(self):
        self.ask("1번", op="delete_todo")
        self.assertEqual((self.acts, len(self.confirms)), ([("지움", "p0")], 1))

    def test_two_questions_in_turn(self):
        main.run_calls([Call("complete_todo", {"task": "시프 과제"}), Call("complete_todo", {"task": "인문고전 과제"})])
        main.handle(self.router, "1번")
        main.handle(self.router, "2번")
        self.assertEqual(self.acts, [("완료", "p0"), ("완료", "p4")])

    def test_expires(self):
        self.run_tool("시프 과제")
        ask.current().until = 0
        main.handle(self.router, "1번")
        self.assertEqual(self.acts, [])
