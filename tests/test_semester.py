import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import semester
from karen.config import ROOT, Course, _live_courses, load_config


def st(sem, *names, year="2026", cd="20", nm="2학기"):
    return {"term_year": year, "term_cd": cd, "term_nm": nm, "semester": sem,
            "courses": [{"name": n, "id": str(i)} for i, n in enumerate(names)]}


class FolderName(unittest.TestCase):
    def test_regular_and_seasonal(self):
        self.assertEqual(semester.folder_name("2027", "10", "1학기"), "2027-1")
        self.assertEqual(semester.folder_name("2026", "20", "2학기"), "2026-2")
        self.assertEqual(semester.folder_name("2026", "21", "겨울학기"), "2026-겨울학기")
        self.assertEqual(semester.folder_name("2026", "31", "하기방학 특별학기"), "2026-하기방학특별학기")


class Diff(unittest.TestCase):
    def test_same(self):
        self.assertIsNone(semester.diff(st("2026-2", "알고리즘"), st("2026-2", "알고 리즘")))

    def test_new_term(self):
        msg = semester.diff(st("2026-2", "알고리즘"), st("2026-겨울학기", "블록체인 응용", cd="21", nm="겨울학기"))
        self.assertIn("2026년 겨울학기", msg)
        self.assertIn("블록체인 응용", msg)

    def test_first_time(self):
        self.assertIn("1개", semester.diff(None, st("2026-2", "알고리즘")))

    def test_empty_term(self):
        self.assertIn("내 과목이 없어", semester.diff(st("2026-2", "알고리즘"), st("2026-겨울학기", cd="21", nm="겨울학기")))

    def test_add_drop(self):
        msg = semester.diff(st("2026-2", "알고리즘", "컴퓨터구조"), st("2026-2", "알고리즘", "운영체제"))
        self.assertIn("추가 운영체제", msg)
        self.assertIn("빠짐 컴퓨터구조", msg)


class LiveCourses(unittest.TestCase):
    known = (
        Course("블록체인개론", "블록체인개론", ("블개론",), default_subdir=""),
        Course("객체지향설계", "객체지향설계", ("객지설", "OOD"), short="객지설"),
    )

    def test_keeps_config_and_adds_new(self):
        cs = _live_courses(self.known, [{"name": "블록체인 개론"}, {"name": "블록체인 응용"}])
        self.assertIs(cs[0], self.known[0])  # 띄어쓰기만 다르면 config.toml 설정 그대로
        self.assertEqual((cs[1].name, cs[1].folder), ("블록체인응용", "블록체인응용"))
        self.assertIn("블록체인 응용", cs[1].aliases)

    def test_alias_match_renames(self):
        cs = _live_courses(self.known, [{"name": "객지설"}])
        self.assertEqual(cs[0].name, "객지설")
        self.assertEqual(cs[0].folder, "객체지향설계")
        self.assertIn("객체지향설계", cs[0].aliases)


class LoadConfig(unittest.TestCase):
    def test_state_overrides(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "semester.json"
            p.write_text(json.dumps(st("2026-겨울학기", "블록체인 응용", cd="21", nm="겨울학기")), encoding="utf-8")
            with mock.patch.object(semester, "STATE", p):
                cfg = load_config(ROOT / "config.example.toml")
                fixed = load_config(ROOT / "config.example.toml", live=False)
        self.assertEqual(cfg.semester, "2026-겨울학기")
        self.assertEqual([c.name for c in cfg.courses], ["블록체인응용"])
        self.assertEqual(fixed.semester, "2026-2")
        self.assertGreater(len(fixed.courses), 1)

    def test_no_state(self):
        with mock.patch.object(semester, "STATE", Path(tempfile.gettempdir()) / "없는파일_karen.json"):
            self.assertEqual(load_config(ROOT / "config.example.toml").semester, "2026-2")


class Sync(unittest.TestCase):
    def test_writes_once(self):
        new = st("2026-겨울학기", "블록체인 응용", cd="21", nm="겨울학기")
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "semester.json"
            with mock.patch.object(semester, "STATE", p), mock.patch.object(semester, "fetch", lambda page: dict(new)), \
                    mock.patch("karen.config.load_config", side_effect=RuntimeError):  # 폴더 만들기는 건너뜀
                self.assertIsNotNone(semester.sync(None))
                self.assertEqual(json.loads(p.read_text(encoding="utf-8"))["semester"], "2026-겨울학기")
                self.assertIsNone(semester.sync(None))


if __name__ == "__main__":
    unittest.main()
