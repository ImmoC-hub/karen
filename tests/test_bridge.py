"""클로드가 캐런에게 일을 시키는 통로: 확인, 차례, 실제 파이프."""
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

from karen import bridge as b, history, registry, skills, tools  # noqa: F401  (tools = 도구 등록)
from karen.registry import ToolResult
from karen.router import Call


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ran, self.shown, self.asked = [], [], []
        self.answer = True
        for p in (mock.patch.object(history, "LOG", Path(tmp.name) / "h.log"),):
            p.start()
            self.addCleanup(p.stop)
        self.ex = b.Executor(self.confirm, self.shown.append, lambda: True)
        for name in b.DIRECT | b.CONFIRM:  # 진짜 노션·사캠·파일을 건드리지 않게 모두 가짜로
            p = mock.patch.object(registry.get(name), "fn", self.fake(name))
            p.start()
            self.addCleanup(p.stop)

    def confirm(self, q, timeout, cancel):
        self.asked.append(q)
        return self.answer

    def fake(self, name):
        def fn(**kw):
            if kw.get("dry_run"):
                return ToolResult("미리보기", changed=True)
            self.ran.append((name, kw))
            return ToolResult("했어")
        return fn


class Run(Base):
    ARGS = {"add_event": {"title": "a", "when": "내일"}, "add_todo": {"title": "장보기"}, "complete_todo": {"task": "장보기"}, "update_todo": {"task": "장보기"},
            "delete_todo": {"task": "장보기"}, "capture_lecture_week": {"course": "컴구", "week": 13}}

    def test_direct(self):
        for n in b.DIRECT:
            with self.subTest(n):
                self.assertTrue(self.ex.run(n, self.ARGS.get(n, {}))["ok"])
        self.assertEqual((self.asked, len(self.ran)), ([], len(b.DIRECT)))
        self.assertIn('"by": "claude"', history.LOG.read_text(encoding="utf-8"))
        self.assertIn("클로드가 시킨 일", self.shown[0])

    def test_confirm(self):
        for answer, runs in ((True, True), (False, False), (None, False)):
            for n in b.CONFIRM - {"run_skill"}:
                with self.subTest(n, answer=answer):
                    self.ran.clear()
                    self.answer = answer
                    r = self.ex.run(n, self.ARGS.get(n, {}))
                    self.assertEqual((r["ok"], bool(self.ran)), (runs, runs))
        self.assertEqual(len(self.asked), 3 * (len(b.CONFIRM) - 1))

    def test_preview_is_shown(self):
        self.ex.run("delete_todo", {"task": "장보기"})
        self.assertIn("미리보기", self.asked[0])

    def test_nothing_to_do_does_not_ask(self):
        with mock.patch.object(registry.get("organize_files"), "fn", lambda **k: ToolResult("옮길 게 없어.")):
            self.assertEqual(self.ex.run("organize_files", {})["text"], "옮길 게 없어.")
        self.assertEqual(self.asked, [])

    def test_exception(self):
        def boom(**k):
            raise ValueError("x")
        with mock.patch.object(registry.get("add_todo"), "fn", boom):
            self.assertFalse(self.ex.run("add_todo", {"title": "a"})["ok"])
        self.assertTrue(b.lock.acquire(timeout=1))
        b.lock.release()

    def test_bad_requests(self):
        for n, a in (("remember", {"fact": "x"}), ("save_skill", {}), ("rm", {}), ("add_todo", {}), ("add_todo", {"title": "a", "x": 1}),
                     ("add_todo", {"title": 3}), ("lms_download", {"week": True}), ("add_todo", []), ("update_todo", {"task": "a", "status": "??"}),
                     ("delete_todo", {"task": "a", "dry_run": False})):
            with self.subTest(n, a=a):
                self.assertFalse(self.ex.run(n, a)["ok"])
        self.assertEqual((self.ran, self.asked), ([], []))
        for m in (None, [], {}, {"op": "eval"}, {"op": "run"}):
            self.assertFalse(self.ex.handle(m)["ok"])

    def test_skill(self):
        sk = skills.Skill("수업준비", "", [], [Call("lms_download", {"course": "알고리즘"}), Call("organize_files", {})])
        with mock.patch.object(skills, "find", lambda n: sk):
            self.assertTrue(self.ex.run("run_skill", {"name": "수업준비"})["ok"])
            self.assertEqual(len(self.asked), 2)  # 시작할 때 한 번 + 파일 옮기기 미리보기
            self.assertIn("사캠 자료 받기", self.asked[0])
            self.ran.clear()
            self.answer = False
            self.assertFalse(self.ex.run("run_skill", {"name": "수업준비"})["ok"])
            self.assertEqual(self.ran, [])


class Turns(Base):
    def test_waits_for_me(self):
        done = []
        with b.user_turn():
            t = threading.Thread(target=lambda: done.append(self.ex.run("add_todo", {"title": "a"})))
            t.start()
            time.sleep(0.4)
            self.assertEqual(self.ran, [])
        t.join(5)
        self.assertTrue(done[0]["ok"])

    def test_busy(self):
        ex = b.Executor(self.confirm, self.shown.append, lambda: False)
        with mock.patch.object(b, "QUEUE_WAIT", 0.3):
            self.assertIn("다른 일", ex.run("add_todo", {"title": "a"})["text"])
        self.assertEqual(self.ran, [])

    def test_my_words_close_the_confirm(self):
        opened, out = threading.Event(), []

        def confirm(q, timeout, cancel):
            opened.set()
            return None if cancel.wait(5) else True

        ex = b.Executor(confirm, self.shown.append, lambda: True)
        t = threading.Thread(target=lambda: out.append(ex.run("delete_todo", {"task": "a"})))
        t.start()
        self.assertTrue(opened.wait(5))
        t0 = time.time()
        with b.user_turn():
            self.assertLess(time.time() - t0, 2)
        t.join(5)
        self.assertFalse(out[0]["ok"])
        self.assertIn("다른 말", out[0]["text"])
        self.assertEqual(self.ran, [])

    def test_slow_work_answers_first(self):
        def slow(**k):
            time.sleep(0.6)
            self.ran.append(1)
            return ToolResult("끝")
        with mock.patch.object(b, "REPLY_WAIT", 0.2), mock.patch.object(registry.get("add_todo"), "fn", slow):
            self.assertIn("아직 하는 중", self.ex.handle({"op": "run", "tool": "add_todo", "args": {"title": "a"}})["text"])
            time.sleep(0.8)
        self.assertEqual(self.ran, [1])


class Pipe(Base):
    def setUp(self):
        super().setUp()
        self.name = rf"\\.\pipe\karen-test-{uuid.uuid4().hex}"

    def test_off(self):
        self.assertIsNone(b.send({"op": "ping"}, self.name))

    def test_round_trip(self):
        b.serve(self.ex.handle, self.name)
        self.assertTrue(b.send({"op": "ping"}, self.name)["ok"])
        r = b.send({"op": "run", "tool": "add_todo", "args": {"title": "가" * 900}}, self.name)
        self.assertEqual((r["ok"], self.ran[0][1]["title"]), (True, "가" * 900))
        self.assertFalse(b.send({"op": "run", "tool": "rm"}, self.name)["ok"])
        self.assertTrue(b.send({"op": "ping"}, self.name)["ok"])  # 잘못된 요청 뒤에도 살아 있음

    def test_many_at_once(self):
        b.serve(self.ex.handle, self.name)
        out = []
        ts = [threading.Thread(target=lambda: out.append(b.send({"op": "ping"}, self.name))) for _ in range(20)]
        [t.start() for t in ts]
        [t.join(10) for t in ts]
        self.assertEqual([r and r["ok"] for r in out], [True] * 20)

    def test_only_me(self):
        import win32file
        import win32security

        b.serve(self.ex.handle, self.name)
        h = win32file.CreateFile(self.name, win32file.GENERIC_READ | win32file.GENERIC_WRITE, 0, None, win32file.OPEN_EXISTING, 0, None)
        acl = win32security.GetSecurityInfo(h, win32security.SE_KERNEL_OBJECT, win32security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
        sids = [win32security.ConvertSidToStringSid(acl.GetAce(i)[2]) for i in range(acl.GetAceCount())]
        win32file.CloseHandle(h)
        self.assertEqual(sids, [b._sid()])

    def test_name_taken(self):
        b.serve(self.ex.handle, self.name)
        with self.assertRaises(Exception):  # 같은 이름의 통로를 하나 더 만들 수 없음
            b.serve(self.ex.handle, self.name)


class GuiConfirm(unittest.TestCase):
    def test_timeout_yes_and_cancel(self):
        from karen.gui.window import KarenGUI

        posts = []
        g = mock.Mock(post=lambda k, v=None: posts.append((k, v)))
        self.assertIsNone(KarenGUI.confirm_remote(g, "?", 0.2, threading.Event()))
        self.assertEqual([k for k, _ in posts], ["confirm", "confirm_end"])
        self.assertTrue(posts[0][1][2]["closed"])
        go = threading.Event()
        go.set()
        self.assertIsNone(KarenGUI.confirm_remote(g, "?", 5, go))

        def yes(k, v=None):
            if k == "confirm":
                v[2]["ok"] = True
                v[1].set()
        self.assertTrue(KarenGUI.confirm_remote(mock.Mock(post=yes), "?", 5, threading.Event()))
