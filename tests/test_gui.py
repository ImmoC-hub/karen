"""캐런 창: 긴 대답의 자세히 보기, 마감 알림 (창은 화면에 띄우지 않음)."""
import unittest
from unittest import mock

import karen.gui.window as W
from karen import ask


class Gui(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(W, "KeyGate", mock.MagicMock()):
            cls.g = W.KarenGUI()
        cls.g._sync_gate = cls.g._fade = cls.g._place = lambda *a, **k: None
        cls.g.show = cls.g.touch

    @classmethod
    def tearDownClass(cls):
        cls.g.root.destroy()

    def setUp(self):
        self.g._new_command()
        self.g.full, self.g.visible = False, False

    def test_button_exactly_when_cut(self):
        for full in (False, True):
            for n in range(1, 24):
                with self.subTest(full=full, n=n):
                    self.g._new_command()
                    self.g.full = full
                    self.g._on("say", "\n".join(["줄"] * n))
                    c = self.g.face if full else self.g.top
                    cut = any("줄" in c.itemcget(i, "text") and c.itemcget(i, "text").endswith("…")
                              for i in c.find_withtag("ui") if c.type(i) == "text")
                    self.assertEqual(bool(c.find_withtag("btn_detail")), cut)

    def test_full_text_kept(self):
        self.g._on("say", "가" * 1500 + "끝")
        self.assertTrue(self.g.current_doc()["rows"][-1][1].endswith("끝"))

    def test_notice_stays_until_seen(self):
        seen = []
        self.g.on_notice_seen = lambda: seen.append(1)
        self.g._on("notice", "⏰ 마감")
        self.g.state, self.g.hide_at = "listening", 0
        self.g._on("state", "listening")  # 부르기만 해선 안 사라짐
        self.assertEqual((self.g.notice, seen), (["⏰ 마감"], []))
        self.g._new_command()
        self.assertEqual((self.g.notice, seen), ([], [1]))

    def test_question_stays_while_listening(self):
        ask.push(ask.Question("어느 거?\n1. 가", [{}]), None)
        self.addCleanup(ask.clear)
        self.g._on("say", "듣고 있어.")
        self.g._on("state", "listening")
        self.assertEqual(self.g.lines, ["어느 거?\n1. 가"])
        ask.clear()
        self.g._on("state", "listening")
        self.assertEqual(self.g.lines, [])

    def test_background_message_replaces_old_chat(self):
        self.g.state = "thinking"
        self.g._on("heard", "시청 상태")
        self.g._on("say", "첫 대답")
        self.g._on("say", "둘째 대답")
        self.assertEqual(self.g.lines, ["첫 대답", "둘째 대답"])  # 한 명령의 대답은 같이 보임
        self.g.state = "idle"
        self.g._on("say", "강의 다 봤어.")  # 뒤에서 따로 온 말: 지난 대화는 지움
        self.assertEqual((self.g.lines, self.g.heard_text), (["강의 다 봤어."], ""))

    def test_short_has_no_button(self):
        self.g._on("say", "듣고 있어.")
        self.assertIsNone(self.g.current_doc())

    def test_notice_small_and_silent(self):
        self.g.full, self.g.lines = True, ["지난 대답"]
        with mock.patch.object(W.tts, "speak") as speak:
            self.g._on("notice", "⏰ 마감")
        self.assertEqual((self.g.full, self.g.lines, self.g.notice, self.g.resting), (False, [], ["⏰ 마감"], True))
        speak.assert_not_called()
