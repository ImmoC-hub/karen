# Karen 라우터 파인튜닝 (Qwen3.5-4B LoRA, CK 서버)

목표: 내 PC에서 돌리는 로컬 라우터(qwen3.5:4b)가 Karen 도구를 더 정확하게 고르게 만들기.
학습 = CK 서버(P100), 사용 = 내 PC의 Ollama.

```
[PC] gen_data.py → data/*.jsonl ──scp──▶ [CK] train_lora.py → merge.py ──scp──▶ [PC] Ollama → karen.bench
```

## 0. PC: 데이터 만들기 (이미 생성됨 v2: train 2760 / val 240. v1(현재 karen-router 학습분)은 `data/v1/`에 보관)
```powershell
python finetune/gen_data.py --n 3000
```
- v2 구성: 도구 호출 65% / 도구 없음 23% (잡담·감정·일반 질문·헷갈리는 말) / 이전 대화 참고 12%
- 도구가 필요 없을 때 정답은 **빈 대답** (대답은 대화 모델이 따로 함 → 라우터는 아무것도 안 만들어서 빠름)
- 이전 대화: 실사용과 같은 '최근 대화' 형식으로 "그거 다시 해줘"(같은 호출), "컴구도 받아줘"(과목만 바꿈), "고마워"(호출 안 함)를 학습
도구를 추가하거나 바꾸면 **반드시 다시 생성해서 재학습**하세요. 스키마와 시스템 프롬프트를 실제 코드에서 가져오기 때문입니다.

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
- **소요 시간 추정**: 4B 모델과 예시 2,300개(평균 약 1,700토큰) 기준으로 대략 1~3시간입니다. Qwen3.5의 특수 레이어가 P100에서 기본 구현으로 돌아서 느릴 수 있습니다. 실제 속도는 `train.log`의 처음 몇 step을 보고 판단하세요.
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
