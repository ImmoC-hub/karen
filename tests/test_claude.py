"""캐런이 내 클로드 코드에게 물어보기: 허락한 질문만, 읽기 도구만."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import ask, claude_ask as c, convo, io, main, mcp_server, talklog
from karen.router import Call, RouteResult

CFG = mock.Mock(claude={"path": "claude-x"})


class Understand(unittest.TestCase):
    def setUp(self):
        self.st = c._State()
        p = mock.patch.object(c, "STATE", self.st)
        p.start()
        self.addCleanup(p.stop)

    def test_asked(self):
        for text, want in (("클로드한테 물어봐", ""), ("그거 클로드한테 물어봐줘", ""), ("클로드한테 그거 다시 물어봐", ""),
                           ("클로드한테도 물어봐", ""), ("클로드한테 물어봐, TCP가 뭐야?", "TCP가 뭐야?"),
                           ("클로드한테 TCP가 뭔지 물어봐", "TCP가 뭔지"), ("TCP가 뭔지 클로드한테 물어봐 줘.", "TCP가 뭔지"),
                           ("캐런, 클로드에게 캐시가 왜 빠른지 좀 물어봐줘", "캐시가 왜 빠른지"), ("크로드한테 물어봐 줘", ""),
                           ("클로드한테 TCP가 뭔지 물어", "TCP가 뭔지"), ("클로드한테 물어", "")):
            with self.subTest(text):
                self.assertEqual(c.question(text), want)

    def test_not_asked(self):
        for text in ("TCP가 뭐야?", "클로드한테 물어보지 마", "클로드한테 물어봤어", "클로드한테 물어봐도 돼?", "클로드 써 봤어?",
                     "친구한테 물어봐", "클로드한테 물어봐야 하나", ""):
            with self.subTest(text):
                self.assertIsNone(c.question(text))

    def test_offer(self):
        for text in ("TCP가 뭐야?", "다익스트라 알고리즘 설명해줘", "뮤텍스랑 세마포어 차이", "하늘은 왜 파래?"):
            self.assertEqual(c.offer(text, "그건 이런 거야."), "클로드한테도 물어볼까?", text)
        self.assertEqual(c.offer("비트코인 만든 사람", "글쎄, 난 모르겠어."), "클로드한테 물어볼까?")

    def test_no_offer(self):
        for text in ("오늘 너무 힘들어", "나 왜 이렇게 우울하지", "왜 나만 이렇게 외로워", "너는 뭐야?", "오늘 며칠이야", "심심해", "ㅋㅋㅋ",
                     "컴구 13주차에 캐시 뭐라고 했어?", "교수님이 설명한 거 뭐야", "볼륨 좀 키워줘", "날씨 알려줘"):
            with self.subTest(text):
                self.assertIsNone(c.offer(text, "나도 모르겠어."))
        self.st.can_offer = False  # 로그인이 안 돼 있음
        self.assertIsNone(c.offer("TCP가 뭐야?", "몰라."))

    def test_accept(self):
        for t in ("물어봐", "응 물어봐줘", "클로드한테 물어봐", "부탁해", "해줘"):
            self.assertEqual(c.accept(t), [0], t)
        for t in ("컴구 자료 받아줘", "물어보지 마", "고마워", "할 일에 추가해줘"):
            self.assertIsNone(c.accept(t), t)

    def test_follow(self):
        self.assertFalse(c.is_follow("더 자세히"))
        self.st.last = ("q", "a", time.time())
        for t in ("더 자세히", "좀 더 자세히 설명해줘", "왜?", "왜 그래", "예를 들어 줘", "더 쉽게 설명해줘", "그게 무슨 말이야"):
            self.assertTrue(c.is_follow(t), t)
        for t in ("컴구 강의 틀어줘", "왜 사캠 확인 안 했어?", "더 받아줘", "고마워", ""):
            self.assertFalse(c.is_follow(t), t)
        self.st.last = ("q", "a", time.time() - c.FOLLOW - 1)
        self.assertFalse(c.is_follow("더 자세히"))

    def test_short(self):
        self.assertEqual(c.short("하나야. 둘이야!\n셋이야."), "하나야. 둘이야!")
        self.assertEqual(c.short("버전 3.12가 나왔어. 좋아. 끝."), "버전 3.12가 나왔어. 좋아.")


class Flow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.st = c._State()
        for p in (mock.patch.object(c, "STATE", self.st), mock.patch.object(c, "COUNT", Path(tmp.name) / "n.json"),
                  mock.patch.object(main, "load_config", lambda: CFG)):
            p.start()
            self.addCleanup(p.stop)
        convo.clear()
        ask.clear()
        self.addCleanup(convo.clear)
        self.addCleanup(ask.clear)
        self.router = mock.Mock()
        self.router.route.return_value = RouteResult([])
        self.router.chat.return_value = "그건 연결을 맺는 방식이야."

    def talk(self, *texts, **kw):
        with mock.patch.object(c, "ask", **(kw or {"return_value": "하나야. 둘이야. 셋이야."})) as a, mock.patch.object(io, "say") as say, \
                mock.patch.object(io, "error") as err, mock.patch.object(io, "emit") as emit, mock.patch.object(main, "run_calls") as run:
            for t in texts:
                main.handle(self.router, t)
                if self.st.thread:
                    self.st.thread.join(5)
        run.assert_not_called()
        return a, [x[0][0] for x in say.call_args_list], err, emit

    def test_answer_first_then_offer_then_yes(self):
        a, said, _, emit = self.talk("TCP가 뭐야?")
        self.assertEqual(said[-1], "클로드한테도 물어볼까?")
        a.assert_not_called()  # 허락 전에는 안 나감
        a, said, _, emit = self.talk("응")
        self.assertEqual(a.call_args[0][0], "TCP가 뭐야?")
        self.assertEqual(said, ["클로드한테 물어볼게.", "클로드: 하나야. 둘이야."])
        docs = [x[0][1] for x in emit.call_args_list if x[0][0] == "doc"]
        self.assertIn("셋이야.", json.dumps(docs, ensure_ascii=False))

    def test_no(self):
        a, said, _, _ = self.talk("TCP가 뭐야?", "아니")
        a.assert_not_called()
        self.assertEqual(said[-1], "알았어.")

    def test_other_words_are_a_new_command(self):
        a, _, _, _ = self.talk("TCP가 뭐야?", "고마워")
        a.assert_not_called()
        self.assertIsNone(ask.current())

    def test_direct_and_previous(self):
        a, _, _, _ = self.talk("내 얘기 좀 들어 봐", "TCP가 뭐야?", "클로드한테 물어봐", "다시 클로드한테 물어봐")
        self.assertEqual([x[0][0] for x in a.call_args_list], ["TCP가 뭐야?"] * 2)

    def test_previous_skips_yes(self):
        a, _, _, _ = self.talk("TCP가 뭐야?", "응", "클로드한테 다시 물어봐")
        self.assertEqual([x[0][0] for x in a.call_args_list], ["TCP가 뭐야?"] * 2)

    def test_follow_up_carries_last_answer(self):
        a, _, _, _ = self.talk("클로드한테 TCP가 뭔지 물어봐", "더 자세히")
        q, _, msgs = a.call_args[0]
        self.assertEqual((q, msgs[1]["content"]), ("더 자세히", "하나야. 둘이야. 셋이야."))

    def test_never_by_itself(self):
        a, _, _, _ = self.talk("양자역학이 뭐야?", "오늘 힘들다", "TCP 설명해 줘")
        a.assert_not_called()

    def test_tool_call_gets_no_offer(self):
        self.router.route.return_value = RouteResult([Call("karen_status", {})])
        with mock.patch.object(main, "run_calls"), mock.patch.object(io, "say") as say:
            main.handle(self.router, "지금 뭐 하는지 알려 줘")
        say.assert_not_called()

    def test_limit_asks_again(self):
        with mock.patch.object(c, "over_limit", lambda cfg: True):
            a, said, _, _ = self.talk("클로드한테 TCP가 뭔지 물어봐")
            a.assert_not_called()
            self.assertIn("그래도 물어볼까", said[-1])
            a, _, _, _ = self.talk("응")
            self.assertEqual(a.call_args[0][0], "TCP가 뭔지")

    def test_count(self):
        self.talk("클로드한테 TCP가 뭔지 물어봐")
        self.assertEqual(sum(c._count().values()), 1)
        self.assertTrue(c.over_limit(mock.Mock(claude={"daily": 1})))

    def test_failure(self):
        _, _, err, _ = self.talk("클로드한테 TCP가 뭔지 물어봐", side_effect=c.AskError("로그인이 만료됐어."))
        self.assertEqual(err.call_args[0][0], "로그인이 만료됐어.")
        self.assertIn("error", talklog.rows()[-1] | talklog.rows()[-2])

    def test_command_looking_answer_is_only_spoken(self):
        _, said, _, _ = self.talk("클로드한테 뭐 하라는지 물어봐", return_value="다운로드 정리해줘")
        self.assertEqual(said[-1], "클로드: 다운로드 정리해줘")
        self.router.route.assert_not_called()

    def test_cancel(self):
        go = mock.Mock(side_effect=lambda *a: (self.st.cancelled.wait(5), "늦은 답")[1])
        with mock.patch.object(c, "ask", go), mock.patch.object(io, "say") as say:
            main.handle(self.router, "클로드한테 TCP가 뭔지 물어봐")
            self.assertTrue(c.active())
            main.handle(self.router, "클로드한테 UDP가 뭔지 물어봐")
            main.handle(self.router, "취소")
            self.st.thread.join(5)
        said = [x[0][0] for x in say.call_args_list]
        self.assertTrue(any("물어보는 중" in s for s in said))
        self.assertFalse(any("늦은 답" in s for s in said))
        self.assertEqual(go.call_count, 1)
        self.assertFalse(c.is_cancel("취소"))  # 묻는 중이 아니면 평소의 취소


class Cli(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(c, "STATE", c._State())
        p.start()
        self.addCleanup(p.stop)

    def fake(self, body, cfg=CFG):
        code = "import sys,json,os,time;sys.stdin.reconfigure(encoding='utf-8');sys.stdout.reconfigure(encoding='utf-8');p=sys.stdin.read();" + body
        with mock.patch.object(c, "command", lambda cfg, f: [sys.executable, "-c", code]):
            return c.ask("TCP가 뭐야?", cfg, [{"role": "user", "content": "앞말"}])

    def test_answer_gets_question_and_talk(self):
        got = self.fake("print(json.dumps({'result':p,'is_error':False}))")
        self.assertIn("질문: TCP가 뭐야?", got)
        self.assertIn("사용자: 앞말", got)

    def test_errors_say_why(self):
        for text, want in (("OAuth session expired", "claude auth login"), ("usage limit reached", "사용량"), ("ENOTFOUND", "인터넷"), ("?", "못 했어")):
            with self.subTest(text), self.assertRaisesRegex(c.AskError, want):
                self.fake(f"print(json.dumps({{'result':{text!r},'is_error':True}}));sys.exit(1)")
        self.assertFalse(c.STATE.can_offer)

    def test_broken_output_and_timeout(self):
        with self.assertRaises(c.AskError):
            self.fake("print('x')")
        with self.assertRaisesRegex(c.AskError, "답이 없어서"):
            self.fake("time.sleep(30)", mock.Mock(claude={"timeout": 0.5}))

    def test_locked_down(self):
        cmd = c.command(CFG, "m.json")
        self.assertEqual(cmd[cmd.index("--tools") + 1], "")
        for flag in ("--restricted", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--permission-mode") + 1], "dontAsk")
        allowed = set(cmd[cmd.index("--allowedTools") + 1].split(","))
        self.assertEqual(allowed, {f"mcp__karen__{t['spec']['name']}" for t in mcp_server.READS})
        self.assertIn("--read-only", c.mcp_config()["mcpServers"]["karen"]["args"])

    def test_env_has_no_keys(self):
        with mock.patch.dict(os.environ, ANTHROPIC_API_KEY="k", CLAUDE_CODE_X="1", BAZE_API_KEY="b"):
            self.assertFalse([k for k in c.env() if k.startswith(("ANTHROPIC", "CLAUDE", "BAZE"))])
        self.assertIn("PATH", {k.upper() for k in c.env()})
