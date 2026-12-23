"""클로드가 쓰는 MCP 서버, 대화 v3."""
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import bridge, chat_style, history, mcp_server as m, talklog
from karen.config import ROOT, Course
from karen.tools import lms_check


def req(method, server=None, **params):
    return (server or m.Server()).respond({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})


def text(name, server=None, **args):
    r = req("tools/call", server, name=name, arguments=args)["result"]
    return r["content"][0]["text"], r["isError"]


READS = {"get_todos", "get_events", "get_deadlines", "get_status", "get_history", "get_notices", "find_materials", "list_downloads", "get_talk"}


class Mcp(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        for p in (mock.patch.object(history, "LOG", self.d / "h.log"), mock.patch.object(talklog, "LOG", self.d / "t.jsonl"),
                  mock.patch.object(m, "NOTICES", self.d / "n.json"), mock.patch.object(bridge, "send", lambda *a: self.sent.append(a[0]) or self.reply),
                  mock.patch.object(bridge, "launch", lambda: self.launched.append(1) or self.start())):
            p.start()
            self.addCleanup(p.stop)
        self.sent, self.launched, self.reply, self.starts = [], [], None, True

    def start(self):
        if self.starts:
            self.reply = {"ok": True, "text": "했어"}
        return self.starts

    def test_protocol(self):
        self.assertEqual(req("initialize", protocolVersion="2025-03-26")["result"]["protocolVersion"], "2025-03-26")
        self.assertEqual(req("initialize", protocolVersion="x")["result"]["protocolVersion"], m.VERSIONS[0])
        self.assertIsNone(m.Server().respond({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(req("nope")["error"]["code"], -32601)
        self.assertEqual(m.Server().respond([1])["error"]["code"], -32600)

    def test_tools(self):
        names = lambda s: {t["name"] for t in req("tools/list", s)["result"]["tools"]}  # noqa: E731
        self.assertEqual(names(m.Server()), READS | bridge.DIRECT | bridge.CONFIRM)
        self.assertEqual(names(m.Server(read_only=True)), READS)
        self.assertFalse({"remember", "forget", "save_skill", "delete_skill"} & names(m.Server()))

    def test_read_only_cannot_run(self):
        for n in bridge.DIRECT | bridge.CONFIRM:
            self.assertTrue(text(n, m.Server(read_only=True), title="a")[1])
        self.assertEqual((self.sent, self.launched), ([], []))

    def test_max_calls(self):
        s = m.Server(read_only=True, max_calls=2)
        self.assertEqual([text("get_talk", s)[1] for _ in range(4)], [False, False, True, True])

    def test_bad_calls(self):
        for name, args in (("rm", {}), ("get_status", {"x": 1}), ("get_history", {"limit": "a"}), ("get_history", {"limit": True}),
                           ("get_todos", {"when": "어제"}), ("add_todo", {}), ("add_todo", {"title": "a", "x": 1})):
            with self.subTest(name, args=args):
                self.assertTrue(text(name, **args)[1])
        self.assertEqual((self.sent, self.launched), ([], []))  # 잘못된 요청으로는 캐런을 켜지 않음

    def test_status(self):
        self.assertIn("꺼져", text("get_status")[0])
        self.reply = {"ok": True, "text": ""}
        self.assertIn("켜져", text("get_status")[0])

    def test_reading_never_starts_karen(self):
        for n in READS - {"get_todos", "get_events"}:
            text(n)
        self.assertEqual(self.launched, [])

    def test_run(self):
        self.reply = {"ok": True, "text": "했어"}
        self.assertEqual(text("add_todo", title="장보기"), ("했어", False))
        self.assertEqual(self.sent, [{"op": "run", "tool": "add_todo", "args": {"title": "장보기"}}])
        self.reply = {"ok": False, "text": "거절"}
        self.assertEqual(text("delete_todo", task="장보기"), ("거절", True))
        self.assertEqual(self.launched, [])

    def test_run_starts_karen(self):
        self.assertEqual(text("lms_check"), ("했어", False))
        self.assertEqual(len(self.launched), 1)

    def test_cannot_start(self):
        self.starts = False
        self.assertTrue(text("lms_check")[1])

    def test_history(self):
        history.record("a", {}, True, "좋음", 1)
        history.record("b", {}, False, "나쁨", 1, by="claude")
        history.record("remember", {"fact": "내 생일"}, True, "생일 기억했어", 1)
        out = text("get_history")[0]
        self.assertIn("클로드가 시킴", out)
        self.assertNotIn("생일", out)
        self.assertEqual(text("get_history", failed_only=True)[0].count("\n"), 0)

    def test_talk(self):
        talklog.record(heard="컴구 자료 받아", run=[{"tool": "lms_download", "args": {}}])
        talklog.record(heard="내 생일은 3월이야 기억해", picked=[{"tool": "remember", "args": {"fact": "생일"}}])
        rows = talklog.rows()
        old = dict(rows[0], ts=time.time() - 8 * 86400, heard="옛날 말")
        talklog.LOG.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in [old, *rows]), encoding="utf-8")
        out = text("get_talk")[0]
        self.assertIn("컴구 자료 받아", out)
        self.assertNotIn("생일", out)
        self.assertNotIn("옛날", out)

    def test_notices(self):
        self.assertIn("없음", text("get_notices")[0])
        with mock.patch.object(lms_check, "NOTICES", m.NOTICES):
            for i in range(120):
                lms_check.save_notice("컴퓨터구조", {"title": f"공지{i}", "date": "12-01", "summary": "요약"})
        self.assertEqual(len(json.loads(m.NOTICES.read_text(encoding="utf-8"))), 100)
        self.assertIn("공지119", text("get_notices", limit=1)[0])

    def test_materials(self):
        c = Course(name="컴퓨터구조", folder="컴구폴더", aliases=("컴구",))
        cfg = mock.Mock(courses=[c], semester_dir=self.d / "m", lecture_suffixes=(".pdf",), downloads=self.d / "down")
        for rel in ("m/컴구폴더/13주차 캐시.pdf", "m/컴구폴더/비밀.txt", "m/기타/캐시.pdf", "down/받은 것.zip"):
            (self.d / rel).parent.mkdir(exist_ok=True, parents=True)
            (self.d / rel).write_text("내용")
        with mock.patch.object(m, "load_config", lambda: cfg):
            self.assertEqual(len(text("find_materials", query="캐시")[0].splitlines()), 2)
            self.assertIn("컴구폴더/13주차 캐시.pdf", text("find_materials", query="캐시", course="컴꾸")[0])
            self.assertIn("없음", text("find_materials", query="비밀")[0])
            self.assertTrue(text("find_materials", course="운영체제")[1])
            self.assertIn("받은 것.zip", text("list_downloads")[0])
            with mock.patch("os.path.getmtime", side_effect=OSError):
                self.assertIn("캐시.pdf", text("find_materials")[0])

    def test_real_process(self):
        lines = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                 {"jsonrpc": "2.0", "method": "notifications/initialized"}, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                 {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "get_deadlines", "arguments": {}}},
                 {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_status", "arguments": {}}}]
        p = subprocess.run([sys.executable, "-m", "karen.mcp_server", "--read-only", "--max-calls", "1"], cwd=ROOT, capture_output=True,
                           timeout=60, input=("\n".join(map(json.dumps, lines)) + "\n깨진 줄\n").encode())
        out = [json.loads(ln) for ln in p.stdout.decode("utf-8").splitlines()]
        self.assertEqual([o["id"] for o in out], [1, 2, 3, 4, None])
        self.assertEqual({t["name"] for t in out[1]["result"]["tools"]}, READS)
        self.assertEqual([o["result"]["isError"] for o in out[2:4]], [False, True])


class ChatV3(unittest.TestCase):
    def test_messages(self):
        msgs = chat_style.fewshot_messages("v3")
        self.assertIn("예시", msgs[-2]["content"])
        self.assertEqual([x["role"] for x in msgs], ["user", "assistant"] * (len(msgs) // 2))
        self.assertIn("목록에 없는 일", chat_style.PERSONA_V3)
        self.assertNotEqual(chat_style.fewshot_messages(), msgs)

    def test_offer(self):
        for t in ("알람 맞춰 줄까?", "노래 틀어 줄게.", "내가 검색해 볼게."):
            self.assertIn("못 하는 일 제안", chat_style.reply_problems(t, "v3"))
            self.assertNotIn("못 하는 일 제안", chat_style.reply_problems(t))
        for t in ("알람은 내가 못 맞춰.", "날씨는 못 봐. 얘기는 들어 줄게.", "자료 받아 줄까?", "노래라도 들어 봐."):
            self.assertNotIn("못 하는 일 제안", chat_style.reply_problems(t, "v3"))


if __name__ == "__main__":
    unittest.main()
