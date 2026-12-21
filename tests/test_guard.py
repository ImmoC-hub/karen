"""라우터가 고른 호출 거르기."""
import unittest
from unittest import mock

import tests  # noqa: F401  (`-t .` 없이 돌려도 대화 기록을 임시 폴더로)
from karen import ask, convo, guard, io, main
from karen.router import Call, RouteResult


class Guard(unittest.TestCase):
    def names(self, text, *calls, context=""):
        run, asks = guard.check_calls([Call(*c) for c in calls], text, context)
        return [(c.name, c.args) for c in run], len(asks)

    def test_week_said_is_kept(self):
        for text, w in (("컴구 13주차 자료 받아", 13), ("컴구 십삼 주차 받아", 13), ("컴구 삼주차 받아", 3), ("컴구 이십일 주차", 21), ("컴구 13주 차", 13), ("블체프 십 쭈차 영상", 10),
                        ("시프 열 세 쭈차 자로", 13), ("컴구 열세 번째 주 자료", 13), ("알고리즘 셋째 주 3주차", 3), ("컴구 두 번째 주", 2)):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_download", {"week": w})), ([("lms_download", {"week": w})], 0))

    def test_week_from_context_is_kept(self):
        self.assertEqual(self.names("그거 다시", ("lms_download", {"week": 13}), context="사용자: 컴구 13주차 받아줘")[0],
                         [("lms_download", {"week": 13})])

    def test_made_up_week_is_dropped(self):
        for text in ("컴구 자료 받아", "컴구 12주차 자료 받아", "컴구 자료 받아주라", "컴구 열두 번째 주"):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_download", {"course": "컴구", "week": 13}))[0],
                                 [("lms_download", {"course": "컴구"})])

    def test_made_up_capture(self):
        start, cap = ("start_watch_lecture", {"course": "컴구"}), ("capture_lecture_week", {"course": "컴구", "week": 13})
        self.assertEqual(self.names("컴구 강의 캡처하면서 틀어줘", start, cap)[0], [start])
        self.assertEqual(self.names("컴구 강의 캡처하면서 틀어줘", cap, start)[0], [start])
        self.assertEqual(self.names("컴구 캡처해줘", cap)[0], [("capture_lecture_week", {"course": "컴구", "week": None})])
        self.assertEqual(self.names("컴구 13주차 캡처해줘", cap)[0], [cap])

    def test_check_asked_for_runs(self):
        for text in ("사캠 확인", "사캠 새 거 있어?", "싸캠 확인해줘", "사켐 봐줘", "사이버캠퍼스 확인해줘", "새 과제 있는지 확인해줘"):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_check", {})), ([("lms_check", {})], 0))
        self.assertEqual(self.names("다시 해줘", ("lms_check", {}), context="캐런: [lms_check 완료]")[1], 0)

    def test_check_not_asked_is_a_question(self):
        for text in ("강의 언제 올라와?", "시프 과제 어떻게 해야 할지 모르겠어", "과제 또 나왔대", "새 공지 있으려나",
                     "사캠 확인하지 마", "사캠 확인은 나중에", "사캠 아까 확인했어"):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_check", {})), ([], 1))

    def test_question_flow(self):
        for reply, runs in (("응", 1), ("해줘", 1), ("응 확인해줘", 1), ("아니", 0), ("고마워", 0)):
            with self.subTest(reply):
                ask.clear()
                convo.clear()
                self.addCleanup(ask.clear)
                ran, said, errors = [], [], []
                router = mock.Mock()
                router.route.side_effect = lambda t, c: RouteResult([Call("lms_check", {})] if "공지" in t else [])
                real = main.run_calls
                with mock.patch.object(main, "run_calls", lambda cs: ran.extend(cs)), mock.patch.object(io, "say", said.append), \
                        mock.patch.object(io, "error", errors.append), mock.patch.object(main, "chat", lambda *a: None):
                    main.handle(router, "새 공지 있으려나")
                    self.assertEqual((ran, len(said), errors), ([], 1, []))
                    main.handle(router, reply)
                self.assertEqual(len(ran), runs)
                self.assertIs(real, main.run_calls)

    def test_declined_does_nothing(self):
        for text in ("다운로드 정리하지 마", "컴구 자료 받아야 하는데 내일 할래", "객설 강의 틀어달라고 할까 말까",
                     "컴구 자료는 나중에 받을게", "강의 틀지 마.", "정리 안 해도 돼"):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_download", {"course": "컴구"})), ([], 0))

    def test_not_declined_runs(self):
        for text in ("컴구 말고 시프 자료 받아줘", "컴구 자료는 받아줘, 정리는 하지 마", "내일 시험이니까 시프 자료 받아줘",
                     "나중에 볼 거니까 컴구 자료 받아 놔", "까먹지 말고 컴구 자료 받아", "컴구 자료 받아"):
            with self.subTest(text):
                self.assertEqual(self.names(text, ("lms_download", {"course": "컴구"}))[0], [("lms_download", {"course": "컴구"})])

    def test_declined_goes_to_chat(self):
        router = mock.Mock()
        router.route.return_value = RouteResult([Call("organize_files", {})])
        convo.clear()
        with mock.patch.object(main, "run_calls") as run, mock.patch.object(main, "chat") as chat:
            main.handle(router, "다운로드 정리하지 마")
        run.assert_not_called()
        chat.assert_called_once()

    def test_tidy_is_not_download(self):
        dl = ("lms_download", {"course": "알고리즘", "all_weeks": True})
        for text in ("알고리즘 자료 다운로드에서 정리해줘", "알고리즘 다운받은 거 정리", "알고리즘 자료 폴더로 옮겨"):
            with self.subTest(text):
                self.assertEqual(self.names(text, dl)[0], [("organize_files", {"course": "알고리즘"})])
        both = [("lms_download", {"course": "알고리즘"}), ("organize_files", {"course": "알고리즘"})]  # 실제 모델은 둘 다 부름
        self.assertEqual(self.names("알고리즘 자료 다운로드에서 정리해줘", *both)[0], both[1:])
        self.assertEqual(self.names("알고리즘 자료 받아서 정리해줘", *both)[0], both)
        for text in ("알고리즘 자료 받아서 정리해줘", "사캠 자료 정리해서 다 내려줘"):
            with self.subTest(text):
                self.assertEqual(self.names(text, dl)[0][0][0], "lms_download")

    def test_made_up_all_weeks(self):
        dl = ("lms_download", {"course": "시프", "all_weeks": True})
        for text in ("시프 자료 아직 없지? 있으면 가져와", "모든 과목 새 자료 받아줘", "시프 자료 다시 받아", "시프 자료 다운 받아", "시프 자료 바다와"):
            with self.subTest(text):
                self.assertEqual(self.names(text, dl)[0], [("lms_download", {"course": "시프"})])
        for text in ("시프 자료 전부 받아", "시프 자료 다 바다와", "시프 자료 전 주차 받아", "시프 자료 다받아줘", "모든 과목 자료 전부 받아"):
            with self.subTest(text):
                self.assertEqual(self.names(text, dl)[0], [dl])
        self.assertEqual(self.names("블개론 칠 쭈차 자료 다운 바다", dl)[0], [("lms_download", {"course": "시프", "week": 7})])
        self.assertEqual(self.names("그거 다시 받아줘", dl, context="사용자: 시프 자료 전부 받아줘")[0], [dl])

    def test_skill_name(self):
        from karen import skills

        with mock.patch.object(skills, "load_all", lambda: [skills.Skill("수업준비", "", ["수업 준비"]), skills.Skill("저녁정리", "")]):
            run = ("run_skill", {"name": "수업준비"})
            for text, call, want in (
                    ("수업 준비 루틴 돌려줘", run, "수업준비"), ("수업쭌비 스킬 실행해", run, "수업준비"),
                    ("수업준비 말고 저녁정리 스킬 실행해", run, "저녁정리"), ("저녁정리 스킬 실행해줘", ("list_skills", {}), "저녁정리"),
                    ("시험준비 스킬 돌려", run, "시험준비"), ("내 스킬 실행해줘", run, "수업준비"), ("그 루틴 다시 돌려", run, "수업준비")):
                with self.subTest(text):
                    self.assertEqual(self.names(text, call)[0], [("run_skill", {"name": want})])
            for text in ("내 스킬 뭐 있어", "스킬 목록 보여줘", "실행할 수 있는 스킬 뭐야"):
                with self.subTest(text):
                    self.assertEqual(self.names(text, ("list_skills", {}))[0], [("list_skills", {})])
