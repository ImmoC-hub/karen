"""파일 정리·되돌리기 (임시 폴더만 씀)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from karen.config import Config, Course
from karen.tools import organize_files as of


class Organize(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        r = Path(tmp.name)
        self.down, self.lec = r / "down", r / "lec"
        self.down.mkdir()
        blank = {f: "" for f in Config.__dataclass_fields__ if f not in ("notion", "remind")}
        cfg = Config(**{**blank, "downloads": self.down, "lectures_root": self.lec, "semester": "S",
                        "min_age_seconds": 60, "skip_suffixes": (".crdownload",), "lecture_suffixes": (".pdf",),
                        "default_subdir": "Theory", "subdir_keywords": {"Homework": ("hw",)},
                        "courses": (Course("알고리즘", "알고리즘", ("algo",)), Course("컴퓨터구조", "컴구", ("컴구",)))})
        for p in (mock.patch.object(of, "load_config", lambda: cfg), mock.patch.object(of, "LOG", r / "moves.jsonl")):
            p.start()
            self.addCleanup(p.stop)

    def put(self, name, age=600):
        f = self.down / name
        f.write_text(name, encoding="utf-8")
        os.utime(f, (time.time() - age,) * 2)

    def names(self, d):
        return sorted(f.relative_to(d).as_posix() for f in d.rglob("*") if f.is_file())

    def test_move_and_undo(self):
        for n in ("알고리즘 chap1.pdf", "algo_hw2.pdf", "컴구 3장.pdf", "영수증.pdf", "컴구.crdownload"):
            self.put(n)
        before = self.names(self.down)
        self.assertTrue(of.organize_files(dry_run=True).changed)
        self.assertEqual(self.names(self.down), before)  # 미리보기는 안 옮김
        of.organize_files()
        self.assertEqual(self.names(self.lec / "S"), ["알고리즘/Homework/algo_hw2.pdf",
                                                      "알고리즘/Theory/알고리즘 chap1.pdf", "컴구/Theory/컴구 3장.pdf"])
        self.assertEqual(self.names(self.down), ["영수증.pdf", "컴구.crdownload"])
        of.undo_organize()
        self.assertEqual(self.names(self.down), before)
        self.assertEqual(self.names(self.lec), [])

    def test_fresh_file_left(self):
        self.put("컴구 새것.pdf", age=1)
        self.assertFalse(of.organize_files().changed)

    def test_same_name_not_overwritten(self):
        for _ in range(2):
            self.put("컴구 1.pdf")
            of.organize_files()
        self.assertEqual(len(self.names(self.lec)), 2)

    def test_undo_keeps_new_file(self):
        self.put("컴구 1.pdf")
        of.organize_files()
        (self.down / "컴구 1.pdf").write_text("새 파일", encoding="utf-8")
        of.undo_organize()
        self.assertEqual((self.down / "컴구 1.pdf").read_text(encoding="utf-8"), "새 파일")
