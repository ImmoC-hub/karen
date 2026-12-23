"""실제 모델이 할 일 말을 알맞은 도구로 잇는지 (KAREN_LLM=1 일 때만. 도구는 실행하지 않음)."""
import os
import unittest


@unittest.skipUnless(os.environ.get("KAREN_LLM"), "KAREN_LLM=1 일 때만")
class Route(unittest.TestCase):
    def test_todo(self):
        from karen import tools  # noqa: F401
        from karen.config import load_config
        from karen.router import make_router

        r = make_router(load_config())
        for text, want in (("할 일에서 시프 과제 오늘까지인 거 완료했어", "complete_todo"),
                           ("할 일 중에 오늘까지인 시프 과제 지워줘", "delete_todo"),
                           ("할 일 고치기: 알고리즘 hw4 마감 토요일로 바꿔", "update_todo"),
                           ("내일까지 은행 가기 할 일에 추가해줘", "add_todo"), ("이번 주 할 일 뭐 있어?", "list_todos"),
                           ("할 일이 너무 많아서 힘들다", None),
                           ("금요일 저녁 7시에 미용실 일정 추가해줘", "add_event"), ("일정 추가: 28일부터 30일까지 부산 여행", "add_event"),
                           ("이번 주 일정 뭐 있어?", "list_events"), ("내 일정 알려줘", "list_events"),
                           ("랩미팅 일정 4시로 옮겨줘", "update_todo"), ("금요일 미용실 일정 취소해줘", "delete_todo"),
                           ("내일 3시에 교수님이랑 약속 잡아줘", "add_event"), ("어대회 회의를 일정으로 바꿔줘", "update_todo"),
                           ("내 생일은 3월 2일이야 기억해", "remember"), ("다운로드 정리해줘", "organize_files"), ("사캠 확인해줘", "lms_check")):
            with self.subTest(text):
                calls = r.route(text).calls
                self.assertEqual(calls[0].name if calls else None, want)
                if want in ("complete_todo", "delete_todo"):
                    self.assertIn("금요일" if "금요일" in text else "오늘", calls[0].args["task"])
                if want == "add_event":
                    self.assertTrue(calls[0].args.get("when"))
