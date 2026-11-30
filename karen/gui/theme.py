"""캐런 창 색·글꼴·상태 문구."""
from collections import namedtuple

BG = "#060a07"
SCREEN = "#000000"
BORDER = "#1b5e2e"
GREEN = "#3dff6e"
GLOW1 = "#06240f"
GLOW2 = "#0f5a26"
SCAN = "#030803"
TEXT = "#c9f7d4"
USER = "#7fd8ff"
UTEXT = "#bfe9ff"  # 내 말풍선 글씨
UBORDER = "#3a9fd0"  # 내 말풍선 테두리
CASE = "#9aa1a8"  # 캐런 본체(회색 금속)
CASE_DARK = "#4a5057"
DIM = "#4f8a5e"
ERR = "#ff5c5c"  # 실패·오류 메시지
BTN = "#0f2a17"
BTN_HOT = "#1d4d2a"
FONT = "Malgun Gothic"

STATUS = {"loading": "준비 중…", "idle": "대기 중 · Ctrl+번호 빠른 실행 · Esc 끄기", "listening": "듣는 중… · Enter 입력 · Ctrl 딸깍 = 말 끝",
          "thinking": "생각 중…"}

KEY = "#010203"  # 투명으로 빠지는 색 (위쪽 말풍선 영역)
DIM_ON_DESKTOP = "#7fbf8f"  # 바탕화면 위에 얹히는 작은 글씨 (잘 보이게 조금 밝게)

# 상태(mood)별 색: 줄·말풍선, 줄 바로 바깥 빛, 더 바깥 빛, 테두리, 작은 글씨, 버튼 바탕, 본문 글씨
Mood = namedtuple("Mood", "line inner outer border dim btn text")
MOODS = {"normal": Mood(GREEN, GLOW2, GLOW1, BORDER, DIM_ON_DESKTOP, BTN, TEXT),
         "working": Mood("#ff9f1c", "#6b3d08", "#2b1803", "#7a4a10", "#d9a866", "#2e1d08", "#ffe3bd"),
         "error": Mood("#ff3b3b", "#6b1414", "#2b0606", "#7a1c1c", "#d98a8a", "#330d0d", "#ffd6d6")}
