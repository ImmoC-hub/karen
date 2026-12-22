# Karen 라우터 파인튜닝 (Qwen3.5-4B LoRA, CK 서버)

목표: 내 PC에서 돌리는 로컬 라우터(qwen3.5:4b)가 Karen 도구를 더 정확하게 고르게 만들기.
학습 = CK 서버(P100), 사용 = 내 PC의 Ollama.

```
[PC] gen_data.py → data/*.jsonl ──scp──▶ [CK] train_lora.py → merge.py ──scp──▶ [PC] Ollama → karen.bench
```

## 0. PC: 데이터 만들기 (v3: train 2760 / val 240. v2는 `data/v2/`, v1은 `data/v1/`에 보관)
```powershell
python finetune/gen_data.py --n 3000
python finetune/check_data.py --show 50
```
- 문장 틀과 정답은 [cases.py](cases.py)에 있음 (클로드가 씀, **도구 고르기만**. 대화 대답은 클로드·제미나이 출력으로 학습하지 않음: 두 회사 약관)
- 실제 라우터처럼 두 단계: 1단계(전체 도구, 할 일은 `todo` 하나) / 2단계(할 일 도구 5개만)
- 약 1/3은 정답이 **빈 대답**: 하지 마·나중에 할래·지난 일·물어보는 말·못 하는 일·잡담
- 벤치와 뼈대가 같은 문장은 빼고, 검증은 학습에 없는 틀만 씀. 처음 보는 말 시험은 `python -m karen.bench_big --suite new`
- 토큰: 중간 약 2,580, 최대 약 2,760 → `--max-len`은 3072. **2048로 줄이면 1단계 예시가 거의 다 빠짐**

도구를 추가하거나 바꾸면 `cases.py`를 고치고 **반드시 다시 생성해서 재학습**하세요.

## 1. PC → CK 서버로 파일 올리기
```powershell
scp -P <포트> -r finetune root@<서버주소>:/workspace/
```

## 2. CK 서버: 환경 준비 (처음 한 번)
```bash
ssh root@<서버주소> -p <포트>
cd /workspace/finetune
python3 -m venv /workspace/venv && source /workspace/venv/bin/activate
pip install -U pip
# P100(sm_60)을 지원하는 CUDA 12.6 빌드. 최신 cu128+ 빌드는 Pascal 지원이 빠졌을 수 있음
pip install torch --index-url https://download.pytorch.org/whl/cu126
python -c "import torch;print(torch.__version__, torch.cuda.is_available(), torch.cuda.get_arch_list())"
#   → True 이고 목록에 sm_60 이 있어야 함
pip install -r requirements-server.txt
```
- `flash-attn`, `flash-linear-attention`은 설치하지 마세요. P100에서는 동작하지 않습니다. 설치하지 않으면 transformers가 기본 구현으로 대신 돌립니다(느리지만 동작).
- 모델은 첫 실행 때 HuggingFace에서 받습니다(약 9GB). 저장 위치를 `/workspace`로 하려면 `export HF_HOME=/workspace/hf`.

## 3. CK 서버: 점검 → 학습
```bash
nvidia-smi                       # 비어 있는 GPU 번호 확인 (공용 서버! 한 장만 쓰기)
export CUDA_VISIBLE_DEVICES=3    # 예: 3번이 비어 있으면
export HF_HOME=/workspace/hf

python train_lora.py --check     # 렌더링 확인 (프롬프트 약 1,700토큰, 정답은 <tool_call> 블록)
tmux new -s karen                # 접속이 끊겨도 학습이 계속되게
python train_lora.py 2>&1 | tee train.log
# tmux에서 빠져나오기: Ctrl+B, D   다시 붙기: tmux attach -t karen
```
- 기본값: LoRA r=16, lr 2e-4, 2 epoch, 유효 배치 16, fp16. 체크포인트는 `/workspace/karen-lora`에 저장됩니다.
- **소요 시간 (P100 실측, 2026-12-22)**: 4B·v3 데이터는 예시 하나에 약 14초, 최대 메모리 10.3GB → 2,760개 한 바퀴에 약 11시간. 시작 전에 `--smoke`로 2~3분 안에 다시 잴 수 있음. v1 학습은 50걸음(예시 800개)에서 이미 오차가 바닥이라 한 바퀴(`--epochs 1`)면 충분해 보임
- **9B는 두 장에 나눠서**: 가중치만 약 18GB라 P100 한 장에는 안 들어감. `python finetune/mix_chat.py`로 대화 데이터까지 섞은 `data/mix/`를 만들고, `CUDA_VISIBLE_DEVICES=6,7 python train_lora.py --model Qwen/Qwen3.5-9B --split --epochs 1`. 실측 예시당 약 22초(도구)·7초(대화), 메모리 11.3GB + 10.4GB. 층을 나눈 거라 두 장을 써도 빨라지지는 않음
- **첫 걸음들의 `grad_norm`이 nan**: fp16 손실 배율이 너무 커서 그 걸음이 버려지는 것. 시작 배율을 512로 낮춰 둠
- **메모리 부족(OOM)**: `--max-len 2048`, `--rank 8` 순서로 줄여 보세요.
- **Qwen3.5가 안 돌 때(로딩/커널 오류)**: `--model Qwen/Qwen3-4B`로 대체하세요. 이때 PC 쪽 베이스는 `qwen3:4b`로 바꿉니다.

## 4. CK 서버: 병합
```bash
python merge.py --adapter /workspace/karen-lora/final --out /workspace/karen-merged
```

## 5. PC로 가져와서 Ollama에 넣기
```powershell
scp -P <포트> -r root@<서버주소>:/workspace/karen-merged C:\models\
python finetune/make_modelfile.py C:\models\karen-merged     # qwen3.5:4b의 도구 호출 템플릿 복사
ollama create karen-router -q q4_K_M -f finetune\Modelfile
```
**Ollama가 이 구조의 safetensors를 못 읽는 경우**에는 서버에서 GGUF로 변환합니다.
```bash
git clone --depth 1 https://github.com/ggml-org/llama.cpp /workspace/llama.cpp
pip install -r /workspace/llama.cpp/requirements/requirements-convert_hf_to_gguf.txt
python /workspace/llama.cpp/convert_hf_to_gguf.py /workspace/karen-merged --outtype f16 --outfile /workspace/karen-f16.gguf
```
그다음 PC로 `karen-f16.gguf`를 가져와 `make_modelfile.py C:\models\karen-f16.gguf` → `ollama create ... -q q4_K_M` 순서로 진행합니다.

## 6. 평가 & 적용
```powershell
python -m karen.bench --backend local --model qwen3.5:4b      # 기존 (20/20, 평균 6.1초)
python -m karen.bench --backend local --model karen-router    # 파인튜닝
```
더 좋으면 `config.toml`의 `local_model = "karen-router"`로 바꿉니다.

### 기대치 (솔직하게)
- 기존 4B도 벤치마크 20문장은 다 맞힙니다. 파인튜닝의 이득은 **처음 보는 표현, 음성 인식 오타에 대한 강건함**입니다. 벤치마크에 새 문장을 추가해서 비교하세요.
- **속도는 그대로**입니다(같은 크기, 같은 프롬프트). 진짜 속도 이득을 얻으려면 다음 단계로, 학습된 모델에는 도구 설명을 짧게 줄인 프롬프트를 쓰도록 바꾸고 그 짧은 프롬프트로 재학습해야 합니다.

## 주의
- 공용 서버라 GPU를 오래 독점하면 사용이 제한될 수 있습니다(매뉴얼 3쪽). GPU는 한 장만 쓰고, 끝나면 프로세스를 정리하세요.
- 첫 접속 후 `passwd`로 비밀번호를 바꾸세요.
