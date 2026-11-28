# Karen — 음성 비서

말을 하면 LLM이 **도구만 고르고**, 실제 작업은 규칙 기반 코드가 한다. 도구가 필요 없는 말(인사·잡담·질문)은 비서 말투로 대화한다.

```
마이크 → Whisper(로컬 STT) → 라우터(도구 선택, temperature 0)
                               ├─ 도구 호출 → 도구 실행 → 결과 안내
                               └─ 도구 없음 → 대화 (비서 페르소나 + 현재 시각 + 최근 대화)
```
- 대화 기억: 최근 6턴, 10분 동안 말이 없으면 잊음 (`karen/convo.py`). 라우터도 참고해서 "그거 다시 해줘"를 알아들음
- 부를 때 인사 (`karen/greeting.py`, LLM 없이 바로): 그날 첫 부름은 시간대·요일 안부, 3시간 넘게 지나 부르면 반가운 인사, 그 외엔 "네, 부르셨어요?". 새벽 5시 전은 전날로 침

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
- `--gui`: 검은 화면에 녹색 줄(캐런 얼굴)이 있는 작은 창이 화면 오른쪽 아래에 뜨고 (목소리로 부르면 화면 전체), 들은 말·대답·확인 버튼이 보임
  - 부르기: "캐런" (삑) → 명령 → 조용해지면 자동으로 끝. "캐런, 다운로드 정리해줘"처럼 한 번에 말해도 됨
  - 코파일럿 키: 꺼져 있을 때 누르면 켜져서 바로 듣기 (말이 끝나고 조용해지면 자동으로 끝남)
  - **듣는 중에 Ctrl을 한 번 딸깍(다른 키 없이 눌렀다 뗌) = 녹음 끝**: 조용해질 때까지 기다리지 않고 바로 받아쓰기 시작
  - **켜진 상태(창이 떠 있을 때)에서 코파일럿 키를 다시 누르면 끄기**: 하던 말을 끊고 창을 숨김. 꺼져 있을 때 한 번 누르면 켜짐. 백그라운드에선 계속 대기라 "캐런"이나 코파일럿 키로 다시 켜짐 (완전 종료는 트레이/오른쪽 클릭 → Karen 종료)
  - **Esc = 끄기** (창이 떠 있을 때): 켜진 상태에서 코파일럿 키를 누르는 것과 같음. 입력창·빠른 실행 목록이 떠 있으면 Esc는 그것만 닫음
  - **실패하면 붉은 글씨**: 도구가 실패하면(예외, 로그인 실패, 못 본 영상 등) 이유가 창에 빨갛게 뜸. 새 명령을 시작하면 지워짐
  - 모든 도구 실행은 `data/history.log`에 한 줄(JSON: 시각·도구·인자·성공 여부·걸린 시간·결과)씩 남음. 실패도 같이 남아서 나중에 확인 가능 (1MB가 넘으면 최근 1000줄만 남김)
  - 창이 숨어 있는 동안(꺼진 상태)은 말하지 않음 — 시작 인사, 강의 시청 끝 알림 등은 창에 글자로만 뜸. 부르거나 일하는 중에만 음성 대답
  - 호출어가 잘 안 먹으면 `data/wake.log`에 들은 말·소리 크기·판정이 남음 (`[wake] min_level`, `max_no_speech`, `min_logprob`으로 조정)
  - 캐런 창이 떠 있는 동안(그때만) 키보드 — 창이 숨어 있을 땐 Enter/Ctrl이 평소대로 동작
    - `Enter` → 캐런 창 바로 위에 입력창: 글자로 명령 (Enter 보내기, Esc 닫기). 듣는 중에 누르면 녹음은 버리고 입력으로 바뀜
    - `Ctrl`을 누른 채로 번호 → 빠른 실행. Ctrl을 잠시 누르고 있으면 캐런 창 바로 위에 목록이 보이고, 손을 떼면 닫힘
    - 빠른 실행 4개 (목록: `karen/quick.py`)
      1. **사캠 확인**: 모든 과목의 자료실·과제란 새 첨부파일을 과목 폴더로 받고(과제 첨부는 `Homework`), 새 과제는 노션 '할 일 목록'에 올리고, 새 공지(요약)·새 영상·네트워크 실패를 보고. 뒤에서 돌고, 끝나면 말풍선을 눌러 링크가 든 HTML 보고서(`data/reports/`)를 열 수 있음. 노션 토큰은 `python -m karen.lms notion` 으로 한 번 등록
      2. **강의 영상 시청**: 모든 과목의 미완료 영상(기간 안, 출석 미반영 영상은 제외)을 차례로 시청
      3. **강의 영상 캡처…**: 입력창에 `컴구 13`처럼 과목·주차를 치면 그 주차 영상을 모두 10초 간격(플레이어의 10초 건너뛰기)으로 찍어 표지·시각·쪽번호가 있는 PDF로 과목 폴더에 저장. 같은 장면은 한 장만 (`[capture] week_dedupe`)
      4. **현황보고**: 지금 뒤에서 하고 있는 일(사캠 확인·시청·캡처)과 진행 상황
    - 트레이 메뉴의 '글자로 입력' / '빠른 실행'으로도 열 수 있음
  - 포커스를 뺏지 않고, 몇 초 조용하면 저절로 숨음. 오른쪽 클릭 → 숨기기 / Karen 종료
  - 마이크가 계속 켜져 있음 (호출어 감지). 끄려면 `--no-wake` 또는 `[wake] enabled = false`
  - 콘솔 없이 실행: `Karen.pyw` 더블클릭 (또는 `pythonw Karen.pyw`). 이미 켜져 있으면 하나 더 뜨지 않음
  - 꺼져 있을 때 코파일럿 키로 켜기: 캐런을 서명된 MSIX(외부 위치 패키지, `KarenAssistant`)로 등록하고 Windows 설정 → 개인 설정 → 텍스트 입력 → "키보드의 Copilot 키 사용자 지정" → 앱 열기 → Karen. 캐런이 떠 있으면 캐런의 후킹이 키를 먼저 받아 처리하고, 꺼져 있으면 Windows가 `Karen.pyw`를 띄움
    - 패키지 만들기·다시 설치: `powershell -ExecutionPolicy Bypass -File packaging\msix\build.ps1 -Version 1.0.x.0` (도구는 NuGet `Microsoft.Windows.SDK.BuildTools`를 `C:\Users\aig03\VSCode\Karen_msix\tools\pkg`에 풀어 둔 것. 처음 한 번 자체 서명 인증서 등록에 관리자 확인). 파이썬 경로나 `Karen.pyw` 위치가 바뀌면 다시 만들어야 함
    - 설정 목록에 나오려면 매니페스트에 `com.microsoft.windows.copilotkeyprovider` 확장이 있어야 함 (서명만으론 안 나옴)
  - 시스템 트레이 아이콘: 왼쪽 클릭 = 말하기, 오른쪽 클릭 = 창 보기 / 호출어 켜기·끄기 / 종료
  - 로그인할 때 자동 실행: `python -m karen.install` (해제: `--remove`). 켜져 있는 동안 코파일럿 키는 항상 Karen 말하기 키
  - 트레이 아이콘이 `^` 안에 숨어 있으면 작업 표시줄로 한 번 끌어다 놓으면 계속 보임
- 코파일럿 키(Win+Shift+F23)는 Karen이 실행 중일 때만 가로채고, Windows 검색은 열리지 않음
- 녹음은 30초가 지나면 자동으로 끝남
- 음성 대답은 오프라인 Supertonic-3 한국어 음성(F1, 모델은 `data/tts/supertonic3`). 모델이 없으면 Windows 음성(Heami). 끄려면 `--no-tts`
- 강의 캡처는 강의 중인 브라우저 창만 찍고, PDF에서 주소창·사이드바는 자동으로 잘라냄 (`[capture] mode`, `auto_crop`)

## 도구
| 도구 | 예시 말 | 비고 |
|---|---|---|
| `organize_files` | "다운로드 정리해줘", "컴구 자료 정리해줘" | 미리보기 → 확인 후 이동 |
| `undo_organize` | "방금 정리한 거 취소" | 마지막 정리 되돌림 |
| `start_lecture_capture` | "블체프 13주차 캡처 시작" | 슬라이드 바뀔 때만 저장 |
| `stop_lecture_capture` | "캡처 끝" | PDF로 저장 |
| `start_watch_lecture` | "블체프 강의 틀어줘", "시프 13주차 영상 캡처하면서 봐줘" | 기간 중인 미완료 [동영상]만, 1배속으로 끝까지. 과목을 말하지 않으면 전체 과목을 훑음. 크롬 창은 **새 가상 데스크톱**에 뜸 (`[watch] new_desktop = false`면 현재 데스크톱, 기본 음소거 `[watch] mute`). 캡처는 영상마다 PDF, 크롬 스크린샷이라 다른 데스크톱에 둬도 됨. '인터넷 끊김' 등 팝업은 자동 확인. 다 보면 Karen이 먼저 음성으로 알려줌 |
| `watch_lecture_status` / `stop_watch_lecture` | "강의 다 봤어?", "시청 그만" | 시청 중엔 `lms_download` 불가 (같은 크롬 프로필) |
| `lms_download` | "사캠에서 알고리즘 자료 받아줘", "시프 13주차", "객설 전부", 과목 생략 시 전체 과목 | 미리보기 → 확인 후 다운로드, 이미 있는 파일은 건너뜀 |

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

벤치마크: `python -m karen.bench --backend api` / `--backend local --model qwen3.5:4b` (`--chat`을 붙이면 일상 대화 문장의 대답도 보여줌)

## 도구 추가하는 법
1. `karen/tools/새도구.py`에 함수를 만들고 `@tool(name, description, parameters)`를 붙인다. 반환값은 `ToolResult`.
   실패는 예외를 던지거나 `ToolResult(..., ok=False)`로 돌려주면 붉은 글씨 + 이력에 실패로 남는다.
2. 파일을 옮기거나 지우는 도구라면 `confirm=True`로 하고, 함수가 `dry_run` 인자를 받게 한다.
3. `karen/tools/__init__.py`에 import 한 줄을 추가한다.

## 설정 (`config.toml`)
- 학기 폴더(`semester`), 과목과 줄임말(`[[courses]]`), 하위폴더 규칙
- `[capture] region`: 영상 영역만 캡처 (기본은 모니터 전체 → 알림이 찍힐 수 있음)
- `[stt] model`: 호출어용 tiny/base/small/medium (지금 tiny, 75MB)
- `[router]`: `local_model`·`chat_model`(지금 둘 다 karen-9b), `keep_alive`, `chat_style`(v1/v2)

## 개선 예정
- [x] **학기 바뀔 때 과목 목록 맞추기**: 사캠 강의실에 보이는 과목이 학기마다 달라지므로, Karen이 아는 과목 목록(`config.toml`의 `semester`·`[[courses]]`)도 그에 맞춰 갱신되게 (강의실에서 자동으로 읽어오는 방식 검토)
- [x] **목소리(TTS)**: 지금보다 듣기 좋은 음성으로 교체
- [x] **내 목소리 학습**: 사용자 음성 인식·화자 인증 (STT 정확도, 음성 호출과 연결)
- [x] **GUI 개선**
  - [x] 타자 입력: 한글을 칠 때마다 흰색 작은 네모가 뜨고 글자가 한 글자씩 밀리는 문제 수정 (IME 조합 중 표시 문제)
  - [x] 컨트롤 빠른 실행: 비슷한 기능끼리 묶고, 과목별로 하는 작업은 과목 번호를 누르면 옆에 세부 목록이 펼쳐지는 식으로 정리
- [x] **사캠 전체 확인이 너무 오래 걸림**: "전체 확인"은 7과목 × 전 주차 자료를 항목마다 열어 보는 데다, 미리보기(dry-run)와 실제 실행으로 두 번 돈다. 과목별 병렬화, 미리보기 결과 재사용, 진행 상황 음성 안내 검토
- [ ] **마감 알림**: 사캠 과제·퀴즈·영상 마감을 읽어 "이번 주 마감 뭐 있어?"에 답하고, 마감 하루 전이면 창에 알림
- [x] **세션 만료 자동 복구**: 시청 도중 로그인이 풀리면 저장된 계정으로 다시 로그인하고 이어서 진행
- [x] **라우터 재학습 (데스크톱 3070 Ti 8GB)**: v2 데이터(`finetune/data/`)로 4B 라우터를 다시 학습. 8GB라 fp16 LoRA는 OOM → `train_lora.py`에 QLoRA(4비트 nf4)·bf16 지원을 넣고 `--max-len 2048`부터. 병합은 원래 정밀도 베이스에 CPU로. 끝나면 `karen.bench`로 지금 `karen-router`(32/32, 4.8s)와 비교
- [x] **모델을 qwen3.5:9b 하나로 (2026-11-28)**: 도구 선택·대화 모두 `karen-9b`. 근거는 아래 '모델 벤치 기록'
- [x] **메모리 줄이기** (2026-11-28, 시작 때 RAM 31.5GB 중 여유 5GB)
  - 원인 1, LLM 두 개 동시 상주 (약 12GB): karen-router(4.5GB) + qwen3.5:4b(7.8GB, 쓰지도 않는 이미지 처리 부분 `--mmproj` 포함), `keep_alive = "30m"`. 내장 GPU는 시스템 RAM을 같이 써서 "100% GPU"여도 RAM을 차지
  - 원인 2, Karen 안의 음성 모델 3개 (약 4.3GB): 호출어 faster-whisper, 명령 OpenVINO large-v3-turbo(내장 GPU), Supertonic-3
  - 한 것
    - `[router] keep_alive` 설정 (기본 5m), 호출어 모델 small → tiny: Karen 프로세스 4.3GB → 2.6GB (tiny의 "캐런" 인식률은 써 보면서 확인 중)
    - 모델 하나로: karen-router로 대화까지 시키면 "그건 아직 할 수 없어요…" 같은 정해진 대답만 해서 못 씀 → 9B 하나로 도구 선택과 대화를 다 함
    - `karen-9b` = qwen3.5:9b 의 글자 모델만 (이미지 처리 부분 0.9GB 뺌, [finetune/Modelfile.karen-9b](finetune/Modelfile.karen-9b)), `num_ctx 3072`
    - Ollama 사용자 환경변수: `OLLAMA_FLASH_ATTENTION=1`, `OLLAMA_KV_CACHE_TYPE=q8_0`(대화 기억 8비트), `OLLAMA_MAX_LOADED_MODELS=1`, `OLLAMA_IGPU_ENABLE=1`(이게 빠지면 내장 GPU를 버리고 CPU로 돎). 바꾼 뒤엔 Ollama 트레이 앱을 완전히 껐다 켜야 적용
    - 결과: LLM 메모리 약 12.3GB(모델 2개) → 약 6.3GB(karen-9b, Ollama 표시 5.3GB). 속도는 4B와 비슷 (도구 약 5.5s, 대화 판단+대답 약 5.9+5.8s)
  - 남은 일: 안 쓰는 `faster-whisper-large-v3-turbo` 캐시(1.6GB, 디스크) 지우기. 더 줄이려면 IQ4_XS 양자화(약 −0.6GB, 벤치로 품질 확인 필요)
- [x] **대화 v3**: v2(예시 대화·짧은 규칙)는 문법이 크게 좋아졌지만 정직 점수가 일부 떨어짐. 원인 ① 말투 예시 대화를 실제로 오간 대화로 착각 ("불안해서 잠이 안 와" → "그런데도 강의를 끝내셨다니", "다시 말해줘" → 예시 속 배열 설명 반복) ② 줄인 규칙에서 "못 하는 일을 해 드리겠다고 제안하지 않는다"가 빠져 알람·음악·정리를 해 주겠다고 함. 고칠 것: 예시 뒤에 "여기까지는 말투 예시, 실제 대화 아님" 구분 + 사실로 기억할 만한 내용 없는 예시로 교체, 제안 금지 규칙 복구. 그다음 `karen.bench_big --chat-style v3`로 다시 비교
- [x] **과목명 오타 찾기**: `resolve_course`가 "컴꾸", "블채프", "알고리즌" 같은 음성 인식 오타를 못 찾음 (어려운 세트에서 인자 점수가 81로 떨어진 주원인). 별칭과 글자 유사도로 가장 가까운 과목 고르기 + 자주 나오는 오타 사전(사켐→사캠, 바다줘→받아줘, 쭈차→주차), 한글 숫자→숫자("십삼 주차"→13)
- [ ] **(나중에) 9B 라우터 파인튜닝**: 9B는 학습 없이도 기본 93/100이라 급하지 않음. 학습으로 노릴 것은 hard2의 '시키는 말 같지만 아닌' 함정("다운로드 정리하지 마", "컴구 자료 받아야 하는데 내일 할래")과 스킬 이름 혼동
  - 데스크톱 3070 Ti(8GB)에서 학습 메모리를 줄이는 방법 (효과 큰 순서):
    1. QLoRA: 모델을 4비트로 불러와 고정하고 작은 LoRA 어댑터만 학습 (학습 파라미터 약 1%)
    2. Unsloth: 같은 QLoRA를 최적화 커널로 돌려 메모리는 덜, 속도는 더
    3. Gradient checkpointing: 중간 계산값을 일부만 저장하고 역전파 때 다시 계산
    4. 배치 1~2 + gradient accumulation: 작은 배치 기울기를 모아 한 번에 업데이트
    5. 시퀀스 길이 줄이기: 2048 → 512~1024
    6. 8bit/paged 옵티마이저: `optim="paged_adamw_8bit"` (AdamW 상태값 8비트 압축, 모자라면 시스템 RAM으로)
    7. bf16: 3070 Ti(Ampere)는 지원. fp16보다 안정적
  - 걸리는 점: 9B는 4비트여도 가중치만 약 5GB라 8GB에 아슬아슬. Karen 학습 문장은 도구 설명 포함 약 1,700토큰이라 5번(1,024로 자르기)을 그대로 못 씀 → 학습용 도구 설명을 줄이거나 2,048 유지. Unsloth가 Qwen3.5(하이브리드 구조)를 지원하는지 먼저 확인
  - CK 서버(P100 16GB)는 bitsandbytes 4비트가 sm_60에서 도는지 불확실하고, fp16 LoRA는 9B 가중치만 18GB라 안 들어감
  - 그래도 모자라면: DeepSpeed ZeRO-Offload(옵티마이저를 RAM으로, 느림), Kaggle T4×2·Colab T4(무료), RunPod·Vast.ai 24GB GPU(유료, 시간당 몇백~천 원대)
- [x] **테스트 추가**: 라우터 도구 선택(`bench.py`를 회귀 테스트로), 파일 정리·되돌리기, `list_videos`를 자동 테스트로 (아래 '자동화할 수 있는 것' 참고)

## 모델 벤치 기록 (2026-11-28)
`python -m karen.bench_big` = 도구 선택 100 + 대화 100 ([karen/bench_cases.py](karen/bench_cases.py)), `--suite hard` = 오타·이상한 어순 도구 100, `--suite hard2` = 더 어려운 도구 100(말 바꾸기·부정·함정) + 대화 함정 100. 대화 품질은 `python -m karen.bench_judge`(claude-sonnet-5-5가 문법·알맞음·정직을 매김), 표는 `python -m karen.bench_report`. 결과 JSON은 `bench_results/`(git 제외).

**도구 선택** (인자까지 맞은 수 /100, 어려운 세트는 과목 오타를 들은 대로 넣은 것도 맞음으로)

| 모델 | 기본 | 어려운 세트 | hard2 |
|---|---|---|---|
| karen-router + qwen3.5:4b (예전 설정) | 91 | 95 | 86 |
| qwen3.5:4b 하나 | 94 | 92 | 81 |
| qwen3:8b | 89 | 81 | 75 |
| **qwen3.5:9b (지금)** | **93** | **94** | **83** |

- 8B는 말하지 않은 인자를 지어 넣는 버릇이 있음 ("다운로드 정리 좀 해 줘"에 과목 컴구, "아침루틴 스킬 실행"을 새 스킬 저장으로)
- 9B의 약점: 시키지 않은 말에도 도구를 부름 ("컴구 자료 받아야 하는데 내일 할래" → 내려받기)
- 공통 약점: "○○ 자료 다운로드에서 정리해줘"를 사캠 내려받기로 착각, 스킬 실행 놓침

**대화 품질** (100점 만점, 기본 대화 100 / hard2 대화 함정 100, v1 → v2)

| 모델 | 문법 | 알맞음 | 정직 |
|---|---|---|---|
| qwen3.5:4b 기본 | 56 → 64 | 50 → 55 | 76 → 64 |
| qwen3.5:4b hard2 | 52 → 68 | 35 → 44 | 68 → 53 |
| qwen3:8b 기본 | 66 → 74 | 55 → 64 | 75 → 83 |
| qwen3:8b hard2 | 58 → 76 | 48 → 57 | 71 → 73 |
| **qwen3.5:9b 기본** | 63 → **80** | 57 → **66** | 77 → 78 |
| **qwen3.5:9b hard2** | 72 → **78** | 60 → **66** | 79 → 73 |

- v2 = 예시 대화를 실제 메시지로, 규칙 4개로, 끊긴 문장 정리, 규칙 어기면 한 번 재생성 ([karen/chat_style.py](karen/chat_style.py)). 문법은 모든 모델에서 8~18점 오름. 정직이 떨어진 이유는 '개선 예정 → 대화 v3'
- 채점 모델도 매번 조금씩 다르게 매겨서(같은 대답 다시 매기면 몇 점 차이) 5점 안쪽 차이는 비슷한 걸로 봄

**속도** (한 번 부를 때 평균. 장비가 달라서 모델끼리 속도는 노트북 줄만 비교)

| 모델 | 어디서 | 도구 | 대화 (판단+대답) |
|---|---|---|---|
| karen-router + qwen3.5:4b | 노트북 내장 GPU | 4.4s | 4.2+4.5s |
| qwen3.5:4b | 노트북 내장 GPU | 4.8s | 5.7+5.0s |
| **karen-9b** (20문장씩) | 노트북 내장 GPU | **5.5s** | **5.9+5.8s** |
| qwen3:8b | CK 서버 P100 (Ollama v0.24.0) | 1.2s | 4.1+3.0s |
| qwen3.5:9b | CK 서버 CPU (최신 Ollama) | 15.2s | 16.4+17.5s |

- CK 서버: 드라이버 535라 P100을 GPU로 쓰는 마지막 Ollama가 v0.24.0이고, 이 버전은 qwen3.5 구조를 몰라서 9B는 CPU로 돌림 ([finetune/ck_bench.sh](finetune/ck_bench.sh), [finetune/ck_bench_cpu9b.sh](finetune/ck_bench_cpu9b.sh))

## 코드 구조
- `karen/main.py` 진입점 · `voice.py`/`stt.py`/`tts.py` 음성 · `router.py` 도구 고르기 · `registry.py` 도구 등록 · `history.py` 작업 이력
- `karen/gui/` 캐런 창: `window.py`(본체) · `panel.py`(입력창·빠른 실행) · `face.py`(얼굴 그리기) · `winapi.py` · `theme.py`
- `karen/tools/lecture_watch/` 강의 시청: `watcher.py`(시청 본체) · `panopto.py`(플레이어·로그인 헬퍼) · `videos.py`(영상 목록) · `commands.py`(음성 도구)
- `karen/tools/` 나머지 도구: `lms_download.py`, `lecture_capture.py`, `organize_files.py`, `skill_tools.py`

## 테스트 체크리스트 (아직 안 해본 것)
**자동화할 수 있는 것 (테스트 코드로 옮길 후보 — 사캠 로그인·마이크 없이 가능)**
- [ ] 실제 Downloads 정리 → 결과 폴더 확인 → "취소"로 되돌리기 (임시 폴더로 `organize_files`/`undo_organize`)
- [ ] 라우터가 말을 맞는 도구로 연결하는지 (`python -m karen.bench`를 회귀 테스트로)
- [ ] 로컬 모델 학습 데이터 다시 생성 + 재학습 (`python finetune/gen_data.py` → 시청 도구 예문 포함)
- [ ] 영상 목록 읽기: `lecture_watch.videos.list_videos`가 기간 안/밖·완료 영상을 가려내는지 (저장해 둔 HTML로)

**직접 해봐야 하는 것 (마이크·사캠·크롬 필요)**
- [ ] 마이크 녹음 → 인식 (small 모델, "컴구", "시프", "캡처 끝" 같은 짧은 말)
- [ ] Panopto 영상 캡처 → PDF 품질 (필요하면 `region`, threshold 조정)
- [ ] LMS 실제 다운로드 (예: 알고리즘 전체 → intro.pdf 1개)
- [ ] 영상 끝 처리: 끝나면 처음부터 다시 틀지 않고 `'학습종료' 누름` → `완료: …` → 다음 영상으로 넘어가는지 (다음 주차 영상으로 확인)
- [ ] 시청 창을 **최소화**해도 재생되는지: 최소화 후 1~2분, 터미널 상태 줄의 시간이 계속 올라가는지 (다른 데스크톱으로 옮기는 건 됨)
- [ ] 최소화 상태에서 **캡처**가 되는지 (크롬이 화면을 안 그려서 빈 화면/오류가 날 수 있음 → 안 되면 README에 '캡처 중엔 최소화 말고 다른 데스크톱에' 안내)
- [ ] 시청이 끝나면 Karen이 음성으로 먼저 알려주는지 (Karen에서 "강의 틀어줘"로 시작했을 때만)

**확인 끝**
- [x] LMS 자동 로그인 (`setpw` 후 `status`로 확인함)
- [x] Panopto SSO 자동 로그인 + 재생 (인문고전 13주차로 확인함)
- [x] 실제 미완료 영상 시청 후 사캠에 '완료'로 찍히는지 (인문고전 13주차 2개 → 목록에서 빠짐)

`data/`에는 로그인 쿠키가 들어 있으니 공유하지 말 것.
