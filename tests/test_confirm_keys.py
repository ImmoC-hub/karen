"""확인 창을 키보드로 고르기: 후킹(KeyGate)이 무엇을 받고 무엇을 그대로 두는지, 창이 어떻게 답하는지."""
import threading
import time
import unittest
from unittest import mock

import karen.gui.window as W
from karen import hotkey as H

ESC, ENTER, LEFT, RIGHT, ONE, TWO, CTRL = 0x1B, 0x0D, 0x25, 0x27, 0x31, 0x32, 0xA2
KEYDOWN = 0x100


class Gate(unittest.TestCase):
    def setUp(self):
        self.got = []
        self.g = H.KeyGate(lambda k, v: self.got.append((k, v)))
        self.g.confirm, self.g.confirm_esc, self.g.confirm_nav = "Q", True, True
        self.held = False
        self.g._held = lambda *a: self.held

    def press(self, vk, w=KEYDOWN):
        eaten = self.g._key(vk, True, w)
        self.assertEqual(self.g._key(vk, False, 0x101), eaten)  # 누름을 삼켰으면 뗌도
        return eaten

    def answers(self):
        out = [v[1] for k, v in self.got if k == "confirm"]
        self.got.clear()
        return out

    def test_keys(self):
        for vk, want in ((ESC, "no"), (ENTER, "enter"), (LEFT, "left"), (RIGHT, "right")):
            self.assertTrue(self.press(vk))
            self.assertEqual(self.answers(), [want])
        self.assertFalse(self.press(ONE))  # 번호만으로는 안 됨
        self.assertFalse(self.press(0x41))
        self.g._key(CTRL, True, KEYDOWN)
        self.assertEqual([self.press(k) for k in (ONE, TWO, 0x33, 0x43, ENTER)], [True, True, False, False, False])
        self.assertEqual(self.answers(), ["yes", "no"])

    def test_remote_leaves_enter_and_arrows(self):
        self.g.confirm_nav = False
        self.assertEqual([self.press(k) for k in (ENTER, LEFT, RIGHT, ESC)], [False, False, False, True])
        self.assertEqual(self.answers(), ["no"])

    def test_typing_keeps_esc(self):
        self.g.confirm_nav = self.g.confirm_esc = False
        self.assertFalse(self.press(ESC))

    def test_with_modifiers(self):
        self.assertFalse(self.press(ENTER, H.WM_SYSKEYDOWN))
        self.held = True  # Win+←, Shift+←
        self.assertFalse(self.press(LEFT))
        self.assertEqual(self.answers(), [])

    def test_too_early(self):
        self.g.confirm_from = time.monotonic() + 60
        self.assertFalse(self.press(ENTER))
        self.assertFalse(self.g._key(ENTER, True, KEYDOWN))
        self.g.confirm_from = 0
        self.assertFalse(self.g._key(ENTER, True, KEYDOWN))  # 전부터 누르고 있던 키
        self.g._key(ENTER, False, 0x101)
        self.assertTrue(self.press(ENTER))
        self.assertEqual(self.answers(), ["enter"])

    def test_held_key_does_not_leak(self):
        self.assertTrue(self.g._key(ENTER, True, KEYDOWN))
        self.g.confirm = None  # 답해서 창이 닫힘
        self.assertTrue(self.g._key(ENTER, True, KEYDOWN))
        self.assertTrue(self.g._key(ENTER, False, 0x101))
        self.assertFalse(self.press(ENTER))
        self.assertEqual(self.answers(), ["enter"])


class Window(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with mock.patch.object(W, "KeyGate", mock.MagicMock()):
            cls.g = W.KarenGUI()
        cls.g._fade = cls.g._place = lambda *a, **k: None
        cls.g.show = cls.g.touch

    @classmethod
    def tearDownClass(cls):
        cls.g.root.destroy()

    def ask(self, *keys, remote=False):
        ev, box = threading.Event(), {"remote": True} if remote else {}
        self.g._on("confirm", ("지울까?", ev, box))
        self.assertIs(self.g.gate.confirm, ev)
        self.assertEqual(self.g.gate.confirm_nav, not remote)
        for k in keys:
            self.g._on("key", ("confirm", (ev, k)))
        self.assertEqual(ev.is_set(), self.g.pending is None)
        return box.get("ok")

    def test_answers(self):
        for keys, want in ((["yes"], True), (["no"], False), (["enter"], False), (["left", "enter"], True),
                           (["left", "right", "enter"], False), (["right", "right", "enter"], False)):
            with self.subTest(keys):
                self.assertIs(self.ask(*keys), want)
                self.assertIsNone(self.g.gate.confirm)

    def test_choice_resets(self):
        self.ask("left", "enter")
        self.assertIs(self.ask("enter"), False)

    def test_old_key_is_not_for_the_new_question(self):
        self.g._on("key", ("confirm", (threading.Event(), "yes")))
        self.assertIsNone(self.ask())
        self.g._on("key", ("confirm", (threading.Event(), "yes")))
        self.assertIsNotNone(self.g.pending)
        self.g._answer(False)

    def test_highlight_only_when_mine(self):
        fills = lambda: {self.g.face.itemcget(i, "fill") for t in ("btn_yes", "btn_no")  # noqa: E731
                         for i in self.g.face.find_withtag(t) if self.g.face.type(i) == "rectangle"}
        self.ask()
        self.assertEqual(len(fills()), 2)
        self.g._answer(False)
        self.ask(remote=True)
        self.assertEqual(len(fills()), 1)
        self.g._answer(False)


if __name__ == "__main__":
    unittest.main()
