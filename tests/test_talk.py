"""대화 기록·점검 시기, 받아쓰기 오타, 과목명 오타, 퀴즈 마감, 시청 중지 없음."""
import datetime as dt
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import ask, convo, guard, io, main, registry, remind, talklog
from karen.config import Course
from karen.router import Call, RouteResult
from karen.tools import lms_check
from karen.tools.organize_files import resolve_course, resolve_course_fuzzy


def course(name, *aliases):
    return Course(name=name, folder=name, aliases=aliases, default_subdir=None)


CFG = mock.Mock(courses=[course("컴퓨터구조", "컴구"), course("블록체인개론", "블개론"), course("블록체인프로그래밍", "블체프"),
                         course("시스템프로그래밍", "시프"), course("알고리즘"), course("인문고전의철학적이해", "인고"),
                         course("객체지향설계", "객지설", "OOD")])


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        d = Path(tmp.name)
        for p in (mock.patch.object(talklog, "LOG", d / "t.jsonl"), mock.patch.object(talklog, "STATE", d / "s.json"),
                  mock.patch.object(remind, "QUIZZES", d / "q.json")):
            p.start()
            self.addCleanup(p.stop)


class Talk(Base):
    def say(self, text, calls=(), **kw):
        convo.clear()
        ask.clear()
        router = mock.Mock()
        router.route.return_value = RouteResult([Call(*c) for c in calls])
        router.chat.return_value = "그래."
        with mock.patch.object(main, "run_calls", **kw) as run, mock.patch.object(io, "say") as said:
            try:
                main.handle(router, text)
            except RuntimeError:
                pass
        return run, said, talklog.rows()[-1]

    def test_router_row(self):
        _, _, r = self.say("컴구 자료 바다줘", [("lms_download", {"course": "컴구", "all_weeks": True})])
        self.assertEqual((r["heard"], r["text"], r["via"]), ("컴구 자료 바다줘", "컴구 자료 받아줘", "router"))
        self.assertEqual(r["picked"][0]["args"], {"course": "컴구", "all_weeks": True})
        self.assertEqual(r["run"], [{"tool": "lms_download", "args": {"course": "컴구"}}])

    def test_chat_and_declined(self):
        self.assertEqual(self.say("안녕")[2]["reply"], "그래.")
        run, _, r = self.say("다운로드 정리하지 마", [("organize_files", {})])
        run.assert_not_called()
        self.assertIn("picked", r)
        self.assertNotIn("run", r)

    def test_failure_is_recorded(self):
        self.assertIn("RuntimeError", self.say("컴구 자료 받아", [("lms_download", {})], side_effect=RuntimeError("x"))[2]["error"])

    def test_quick_row(self):
        self.assertEqual(self.say("컴구 13주차 영상 캡처")[2]["via"], "quick")

    def test_due(self):
        self.assertEqual(talklog.due(), [])
        for i in range(9):
            talklog.record(heard=str(i))
        now = talklog.rows()[0]["ts"]
        self.assertEqual(talklog.due(now + 6 * 86400), [])
        self.assertEqual(len(talklog.due(now + 7 * 86400)), 9)
        talklog.record(heard="9")
        self.assertEqual(len(talklog.show()), 10)
        talklog.record(heard="점검하는 사이에 한 말")
        talklog.done()
        self.assertEqual(talklog.due(), [])
        self.assertEqual([r["heard"] for r in talklog.due(now + 8 * 86400)], ["점검하는 사이에 한 말"])


class Concurrent(Base):
    def test_threads_do_not_break_lines(self):
        import threading

        def put(n):
            for i in range(60):
                talklog.record(heard=f"스레드{n} 블록체인 {i}" * 5, via="test")

        ts = [threading.Thread(target=put, args=(n,)) for n in range(4)]
        for t in ts:
            t.start()
        for t in ts:
            t.join()
        talklog.LOG.read_bytes().decode("utf-8")  # 줄이 서로 덮이면 여기서 깨짐
        self.assertEqual(len(talklog.rows()), 240)

    def test_broken_bytes_are_skipped(self):
        talklog.LOG.write_bytes(b'{"ts": 1, "heard": "a"}\n\xbc\xeb\x8a\x94"}\n')
        self.assertEqual([r["heard"] for r in talklog.rows()], ["a"])


class NoStop(Base):
    def test_tool_is_gone(self):
        self.assertFalse(registry.has("stop_watch_lecture"))

    def test_stop_never_starts(self):
        for text in ("시청 그만", "강의 영상 멈춰", "강의 시청 꺼줘", "강의 그만 틀어", "시청 중지", "영상 그만 봐도 돼",
                     "그 틀어놓은 강의 이제 그만 봐도 될 것 같아"):
            for tool in ("start_watch_lecture", "watch_lecture_status"):
                with self.subTest(text, tool=tool):
                    self.assertEqual(guard.check_calls([Call(tool, {})], text)[0], [])
        st = Call("watch_lecture_status", {})
        for text in ("시청 상태", "강의 다 봤어?", "영상 멈췄어?", "강의 꺼졌어?"):
            self.assertEqual(guard.check_calls([st], text)[0], [st])
        c = Call("start_watch_lecture", {"course": "컴구"})
        for text in ("컴구 강의 틀어줘", "영상 그만 미루고 컴구 강의 틀어줘"):
            self.assertEqual(guard.check_calls([c], text)[0], [c])

    def test_says_how(self):
        from karen import tools
        router = mock.Mock()
        router.route.return_value = RouteResult([])
        convo.clear()
        ask.clear()
        with mock.patch.object(tools.lecture_watch, "is_watching", lambda: True), mock.patch.object(io, "say") as said:
            main.handle(router, "시청 그만")
        self.assertIn("닫으면", said.call_args[0][0])


class Typos(unittest.TestCase):
    def test_fix(self):
        for a, b in (("싸캠 확인", "사캠 확인"), ("사켐 자료 바다줘", "사캠 자료 받아줘"), ("시프 열세 쭈차", "시프 열세 주차"),
                     ("컴구 자로 바다와", "컴구 자료 받아와"), ("컴구 캡쳐해줘", "컴구 캡처해줘")):
            with self.subTest(a):
                self.assertEqual(guard.fix_typos(a), b)
        for t in ("바다와 산 중에 어디 갈까", "바다 보고 싶다", "자로 재 봐", "사캠 확인", "캠핑 가자"):
            with self.subTest(t):
                self.assertEqual(guard.fix_typos(t), t)

    def test_course(self):
        for said, want in (("컴꾸", "컴퓨터구조"), ("껌구", "컴퓨터구조"), ("블채프", "블록체인프로그래밍"), ("블게론", "블록체인개론"),
                           ("씨프", "시스템프로그래밍"), ("시푸", "시스템프로그래밍"), ("인꼬", "인문고전의철학적이해"),
                           ("알고리즌", "알고리즘"), ("알거리즘", "알고리즘"), ("컴퓨터 구죠", "컴퓨터구조")):
            with self.subTest(said):
                self.assertIsNone(resolve_course(CFG, said))
                got = resolve_course_fuzzy(CFG, said)
                self.assertEqual(got and got.name, want)
        for said in ("운영체제", "인공", "미적분", "영어", "시", "구조", "컴파일러", "데이터베이스", "프로그래밍", ""):
            with self.subTest(said):
                self.assertIsNone(resolve_course_fuzzy(CFG, said))


class Quiz(Base):
    def test_rows(self):
        now = dt.datetime(2026, 12, 1, 10)
        row = lambda i, badge="퀴즈", state="N", end="26-12-02 23:59": dict(  # noqa: E731
            id=i, week="14", badge=badge, state=state, title="T", text=f"26-11-30 00:00 ~ {end}")
        got = lms_check.quiz_rows([row("a"), row("b", state="F"), row("c", badge="동영상"), row("d", end="26-11-30 23:59"),
                                   row("e", badge="시험"), dict(row("f"), text="기간 없음")], now)
        self.assertEqual([g["id"] for g in got], ["a", "e"])
        remind.save_quizzes("시프", got)
        t = remind.quiz_tasks()
        self.assertEqual(t[0]["id"], "quiz|시프|a")
        self.assertEqual(len(remind.due_soon(t, {}, now)), 2)
        remind.save_quizzes("시프", [])
        self.assertEqual(remind.quiz_tasks(), [])
