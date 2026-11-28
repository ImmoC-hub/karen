"""사이버캠퍼스 '강의수강'의 미완료 동영상을 차례로 끝까지 재생한다. 규칙 기반(Playwright).

- 대상: [동영상] 항목 중 아직 '완료'가 아니고, 오늘이 학습 기간 안에 있는 것만. 기간 전·후 영상은 건너뛴다.
- 영상은 Panopto 임베드다. Panopto가 사캠 SSO 로그인 팝업을 띄우면 저장된 계정으로 처리한다.
- 정상 속도(1배속)로 재생한다. 진도 인정은 실제 시청 시간 기준이므로 빨리 감지 않는다.
- 백그라운드 스레드에서 돌고, 화면에 보이는 크롬 창으로 재생한다(헤드리스는 재생·진도 기록이 불안정).
  [watch] new_desktop(기본 true)이면 새 가상 데스크톱을 만들어 그 위에서 크롬을 켜고, 사용자는 원래 데스크톱에 남긴다.
- 과목을 안 말하면 등록된 모든 과목의 미완료 영상을 차례로 본다.
- capture=True면 영상마다 슬라이드 PDF를 만든다. 모니터를 찍지 않고 크롬에게 Panopto 영역 그림을 받으므로
  창이 다른 가상 데스크톱에 있거나 가려져 있어도 된다.
- 같은 크롬 프로필을 쓰므로 시청 중에는 lms_download 를 할 수 없다.

구성: videos(영상 목록) · panopto(플레이어/SSO 헬퍼) · watcher(Watcher 본체) · commands(음성 도구)
      · week_capture(주차 영상을 10초 간격으로 캡처해 PDF)
"""
from .commands import is_watching, shutdown, start_watch_lecture, stop_watch_lecture, watch_lecture_status  # noqa: F401
from .videos import Video, list_videos  # noqa: F401
from .watcher import Watcher, test_playback  # noqa: F401
from . import week_capture  # noqa: F401,E402  (capture_lecture_week 도구 등록)
