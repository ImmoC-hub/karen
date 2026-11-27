# Karen — 음성 비서

말을 하면 LLM이 **도구만 고르고**, 실제 작업은 규칙 기반 코드가 한다.

```
마이크 → Whisper(로컬 STT) → 라우터(Claude, 학교 BAZE 게이트웨이) → 도구 실행
```

## 준비 (한 번만)
```powershell
pip install anthropic faster-whisper sounddevice numpy mss playwright keyring
setx BAZE_API_KEY "학교에서_받은_키"      # 설정 후 터미널/앱 재시작
python -m karen.lms setpw                 # 사이버캠퍼스 계정 저장 → 세션이 만료돼도 자동 로그인
```
- 계정은 Windows 자격 증명 관리자에 `karen-cnu-lms`로 저장됨 (지우기: `python -m karen.lms forget`)
- 로그인 쿠키(사캠 + Panopto)는 작업할 때마다 `data/lms_cookies.json`에 갱신 저장 → 다음 실행에서 Panopto 로그인 팝업이 안 뜸 (서버 세션이 살아 있는 동안)
- 계정 저장 없이 쓰려면 `python -m karen.lms login` (창에서 직접 로그인, 만료되면 다시)

## 설정 파일
`config.example.toml`을 `config.toml`로 복사하고 경로와 과목을 본인 것으로 고친다. (`config.toml`은 git에 올라가지 않음)

## 실행
```powershell
python -m karen.main --gui     # 캐런 창: "캐런"이라고 부르거나 코파일럿 키 → 오른쪽 아래에 창이 뜸
python -m karen.main --hotkey  # 코파일럿 키: 누르고(삑) 말하고 다시 누르기(삑삑). 음성 대답 + 확인 창
python -m karen.main --voice   # 터미널에서 Enter로 말하기 (글자 입력도 가능)
python -m karen.main           # 텍스트만
```
- `--gui`: 검은 화면에 녹색 줄(캐런 얼굴)이 있는 작은 창이 화면 오른쪽 아래에 뜨고, 들은 말·대답·확인 버튼이 보임
  - 부르기: "캐런" (삑) → 명령 → 조용해지면 자동으로 끝. "캐런, 다운로드 정리해줘"처럼 한 번에 말해도 됨
  - 코파일럿 키: 누르면 바로 듣기, 다시 누르면 끝 (조용해져도 끝남)
  - **코파일럿 키 빠르게 두 번 = 끄기**: 하던 말을 끊고 창을 숨김. 백그라운드에선 계속 대기라 "캐런"이나 코파일럿 키로 다시 켜짐 (완전 종료는 트레이/오른쪽 클릭 → Karen 종료)
  - 창이 숨어 있는 동안(꺼진 상태)은 말하지 않음 — 시작 인사, 강의 시청 끝 알림 등은 창에 글자로만 뜸. 부르거나 일하는 중에만 음성 대답
  - 호출어가 잘 안 먹으면 `data/wake.log`에 들은 말·소리 크기·판정이 남음 (`[wake] min_level`, `max_no_speech`, `min_logprob`으로 조정)
  - 캐런 창이 떠 있는 동안(그때만) 키보드 — 창이 숨어 있을 땐 Enter/Ctrl이 평소대로 동작
    - `Enter` → 캐런 창 바로 위에 입력창: 글자로 명령 (Enter 보내기, Esc 닫기). 듣는 중에 누르면 녹음은 버리고 입력으로 바뀜
    - `Ctrl` (톡 누르거나 꾹) → 캐런 창 바로 위에 빠른 실행 목록 → 번호. `Ctrl+번호`로 목록 없이 바로 실행도 됨
    - 빠른 실행 = 다운로드 정리 / 정리 취소 / 시청 상태·그만 / 캡처 끝 + 저장된 스킬 (LLM 안 거침). `…`가 붙은 항목은 입력창에 문장을 채워 주니 과목명만 치면 됨 (목록: `karen/quick.py`)
    - 트레이 메뉴의 '글자로 입력' / '빠른 실행'으로도 열 수 있음
  - 포커스를 뺏지 않고, 몇 초 조용하면 저절로 숨음. 오른쪽 클릭 → 숨기기 / Karen 종료
  - 마이크가 계속 켜져 있음 (호출어 감지). 끄려면 `--no-wake` 또는 `[wake] enabled = false`
  - 콘솔 없이 실행: `Karen.pyw` 더블클릭 (또는 `pythonw Karen.pyw`). 이미 켜져 있으면 하나 더 뜨지 않음
  - 시스템 트레이 아이콘: 왼쪽 클릭 = 말하기, 오른쪽 클릭 = 창 보기 / 호출어 켜기·끄기 / 종료
  - 로그인할 때 자동 실행: `python -m karen.install` (해제: `--remove`). 켜져 있는 동안 코파일럿 키는 항상 Karen 말하기 키
  - 트레이 아이콘이 `^` 안에 숨어 있으면 작업 표시줄로 한 번 끌어다 놓으면 계속 보임
- 코파일럿 키(Win+Shift+F23)는 Karen이 실행 중일 때만 가로채고, Windows 검색은 열리지 않음
- 녹음은 30초가 지나면 자동으로 끝남
- 음성 대답은 Windows 한국어 음성(Heami). 끄려면 `--no-tts`
- 강의 캡처는 강의 중인 브라우저 창만 찍고, PDF에서 주소창·사이드바는 자동으로 잘라냄 (`[capture] mode`, `auto_crop`)

## 도구
| 도구 | 예시 말 | 비고 |
|---|---|---|
| `organize_files` | "다운로드 정리해줘", "컴구 자료 정리해줘" | 미리보기 → 확인 후 이동 |
| `undo_organize` | "방금 정리한 거 취소" | 마지막 정리 되돌림 |
| `start_lecture_capture` | "블체프 13주차 캡처 시작" | 슬라이드 바뀔 때만 저장 |
| `stop_lecture_capture` | "캡처 끝" | PDF로 저장 |
| `start_watch_lecture` | "블체프 강의 틀어줘", "시프 13주차 영상 캡처하면서 봐줘" | 기간 중인 미완료 [동영상]만, 1배속으로 끝까지. 크롬 창이 뜸 (기본 음소거, `[watch] mute`). 캡처는 영상마다 PDF, 크롬 스크린샷이라 다른 데스크톱에 둬도 됨. '인터넷 끊김' 등 팝업은 자동 확인. 다 보면 Karen이 먼저 음성으로 알려줌 |
| `watch_lecture_status` / `stop_watch_lecture` | "강의 다 봤어?", "시청 그만" | 시청 중엔 `lms_download` 불가 (같은 크롬 프로필) |
| `lms_download` | "사캠에서 알고리즘 자료 받아줘", "시프 13주차", "객설 전부" | 미리보기 → 확인 후 다운로드, 이미 있는 파일은 건너뜀 |

## 스킬 (자주 쓰는 작업 묶음)
- 말로 저장: "앞으로 '수업 준비'라고 하면 알고리즘 자료 받고 다운로드 정리해줘" → 내용 확인 후 `skills/수업준비.toml` 저장
- 실행: 트리거 문구("수업 준비 해줘")와 일치하면 **LLM 없이 바로** 실행. 애매하면 LLM이 `run_skill`로 고름
- 관리: "내 스킬 뭐 있어", "수업준비 스킬 지워줘" (지운 건 `skills/_deleted`에 보관)
- 파일을 직접 써도 됨 (`skills/수업준비.toml` 참고). 파일 이동·다운로드 단계는 스킬 안에서도 확인을 받음

## 라우터 백엔드 (`config.toml` → `[router] backend`)
| 값 | 동작 |
|---|---|
| `api` | 학교 게이트웨이 Claude (빠름, 인터넷 필요) |
| `local` | Ollama `qwen3.5:4b` (오프라인, 무료, 느림) |
| `auto` (기본) | API 먼저, 실패하면 로컬로 |

로컬 모델을 내장 GPU로 돌리려면 `setx OLLAMA_IGPU_ENABLE 1` 후 Ollama를 재시작 (CPU 대비 약 2.5배 빠름).

벤치마크: `python -m karen.bench --backend api` / `--backend local --model qwen3.5:4b`

## 도구 추가하는 법
1. `karen/tools/새도구.py`에 함수를 만들고 `@tool(name, description, parameters)`를 붙인다. 반환값은 `ToolResult`.
2. 파일을 옮기거나 지우는 도구라면 `confirm=True`로 하고, 함수가 `dry_run` 인자를 받게 한다.
3. `karen/tools/__init__.py`에 import 한 줄을 추가한다.

## 설정 (`config.toml`)
- 학기 폴더(`semester`), 과목과 줄임말(`[[courses]]`), 하위폴더 규칙
- `[capture] region`: 영상 영역만 캡처 (기본은 모니터 전체 → 알림이 찍힐 수 있음)
- `[stt] model`: tiny/base/small/medium (기본 small, 첫 실행 때 약 460MB 다운로드)

## 한꺼번에 테스트할 체크리스트 (아직 안 해본 것)
- [ ] 마이크 녹음 → 인식 (small 모델, "컴구", "시프", "캡처 끝" 같은 짧은 말)
- [ ] 실제 Downloads 정리 → 결과 폴더 확인 → "취소"로 되돌리기
- [ ] Panopto 영상 캡처 → PDF 품질 (필요하면 `region`, threshold 조정)
- [ ] LMS 실제 다운로드 (예: 알고리즘 전체 → intro.pdf 1개)
- [x] LMS 자동 로그인 (`setpw` 후 `status`로 확인함)
- [x] Panopto SSO 자동 로그인 + 재생 (인문고전 13주차로 확인함)
- [x] 실제 미완료 영상 시청 후 사캠에 '완료'로 찍히는지 (인문고전 13주차 2개 → 목록에서 빠짐)
- [ ] 영상 끝 처리: 끝나면 처음부터 다시 틀지 않고 `'학습종료' 누름` → `완료: …` → 다음 영상으로 넘어가는지 (다음 주차 영상으로 확인)
- [ ] 시청 창을 **최소화**해도 재생되는지: 최소화 후 1~2분, 터미널 상태 줄의 시간이 계속 올라가는지 (다른 데스크톱으로 옮기는 건 됨)
- [ ] 최소화 상태에서 **캡처**가 되는지 (크롬이 화면을 안 그려서 빈 화면/오류가 날 수 있음 → 안 되면 README에 '캡처 중엔 최소화 말고 다른 데스크톱에' 안내)
- [ ] 시청이 끝나면 Karen이 음성으로 먼저 알려주는지 (Karen에서 "강의 틀어줘"로 시작했을 때만)
- [ ] 로컬 모델 학습 데이터 다시 생성 + 재학습 (`python finetune/gen_data.py` → 시청 도구 예문 포함)

`data/`에는 로그인 쿠키가 들어 있으니 공유하지 말 것.
