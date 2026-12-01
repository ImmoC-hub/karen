"""호출어 판정: 힌트를 베낀 환각을 거르는지 (받아쓰기는 가짜. 글과 ns는 실제 wake.log·녹음에서)."""
import re
import unittest

import numpy as np

from karen import voice


class Fake:
    def __init__(self, first, ns, again):
        self.first, self.ns, self.again = first, ns, again

    def transcribe(self, clip, prompt, beam_size, strict, info=None, steady=False):
        if prompt in (voice.VERIFY_PROMPT, voice.VERIFY_PROMPT2):
            return self.again
        info.append((self.first, self.ns, -0.5, True))
        return self.first


class Wake(unittest.TestCase):
    def judge(self, first, ns, again):
        v = voice.VoiceInput.__new__(voice.VoiceInput)
        v.name_re = re.compile(r"(" + "|".join(voice.DEFAULT_NAMES) + r")(?!이|가|을|를|은|는|의|도|랑|한테|에게|처럼)"
                               r"\s*(아|야|씨|님)?[\s,.!?~]*", re.I)
        v.sure_ns, v.tr, v._log = 0.2, Fake(first, ns, again), lambda *a: None
        return bool(v._judge(np.zeros(16000, "float32"))[0])

    def test_echo_rejected(self):
        for text, ns, again in (("캐런아, 강의 틀어줘. 캐런아, 강의 틀어줘.", 0.03, ""),
                                ("다운로드 정리해줘. 캐런아, 강의 틀어줘.", 0.06, ""),
                                ("다운로드 정리해줘. 캐런아.", 0.12, ""),
                                ("캐런아, 강의 틀어줘.", 0.13, "시청해 주셔서 감사합니다."),
                                ("캐런아를 클릭하듯이.", 0.08, "캐런을 클릭하듯이.")):
            with self.subTest(text):
                self.assertFalse(self.judge(text, ns, again))

    def test_name_only_passes(self):
        for text in ("캐런?", "캐런아.", "야, 캐런."):
            with self.subTest(text):
                self.assertTrue(self.judge(text, 0.1, ""))

    def test_real_command_passes(self):
        self.assertTrue(self.judge("캐런, 강의 틀어줘.", 0.02, "캐런 강의 틀어줘."))
