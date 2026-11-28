#!/usr/bin/env bash
# CK 서버(P100)에서 8B·9B 대용량 벤치 돌리기. 결과(bench_results/*.json)를 PC로 가져와 채점(karen.bench_judge)은 PC에서.
#
# PC에서 올리기 (Karen 폴더에서):
#   scp -P <포트> -r karen config.example.toml finetune/ck_bench.sh root@<서버주소>:/workspace/karen-bench/
# 서버에서:
#   cd /workspace/karen-bench && GPU=<비어 있는 번호> bash ck_bench.sh
# 끝나면 PC로 가져오기:
#   scp -P <포트> -r root@<서버주소>:/workspace/karen-bench/bench_results/* bench_results/
#
# 주의: 공용 서버라 GPU는 한 장만 (nvidia-smi 로 빈 번호 확인). 속도(초)는 P100 기준이라 노트북과 다름.
#       정확도·대답 품질 비교용이고, 노트북 속도는 PC에서 짧게 따로 잰다.
set -euo pipefail
cd "$(dirname "$0")"
export CUDA_VISIBLE_DEVICES="${GPU:-0}"
export KAREN_CONFIG="$PWD/config.example.toml"   # 과목 목록만 쓰면 되므로 예시 설정으로 충분
export OLLAMA_MODELS="${OLLAMA_MODELS:-$PWD/ollama-models}"
export OLLAMA_MAX_LOADED_MODELS=1
# CK 서버 드라이버(535)로 P100을 GPU로 쓰는 마지막 Ollama 는 v0.24.0 (v0.30.0부터 "driver too old" 로 CPU만,
# 최신 llama-server 는 sm_60 커널이 빠짐). 그래서 qwen3.5:9b 같은 새 구조 모델은 서버 GPU에서 못 돌림.
export PATH="${OLLAMA_DIR:-$PWD/ollama-v0.24.0}/bin:$PATH"

python3 -m pip install -q numpy pillow tomli   # Python 3.10 이면 tomli 로 설정을 읽음

if ! command -v ollama >/dev/null; then
  echo "ollama 가 없어요. CK 서버엔 curl·zstd 가 없으니 github 릴리스의 ollama-linux-amd64.tar.zst 를 받아"
  echo "python 의 zstandard 로 풀고 bin/ 을 PATH 에 넣으세요 (finetune/README 참고)"; exit 1
fi
if ! ollama list >/dev/null 2>&1; then   # CK 서버엔 curl 이 없어서 ollama 자체로 확인
  nohup ollama serve > ollama.log 2>&1 &
  until ollama list >/dev/null 2>&1; do sleep 1; done
fi

MODELS="${MODELS:-qwen3:8b}"
for m in $MODELS; do ollama pull "$m"; done

for m in $MODELS; do
  n=$(echo "$m" | tr ':' '-')
  for args in "" "--suite hard" "--suite hard2" "--only chat --chat-style v2" "--suite hard2 --only chat --chat-style v2"; do
    echo "== $m $args"
    # shellcheck disable=SC2086
    python3 -m karen.bench_big --model "$m" --name "$n" $args 2>&1 | tail -n 3
  done
  ollama stop "$m" || true
done
echo "끝. bench_results/ 를 PC로 가져가서: python -m karen.bench_judge"
