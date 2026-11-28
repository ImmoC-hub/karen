#!/usr/bin/env bash
# 9B 는 서버 GPU(P100+드라이버 535)로 못 돌려서 최신 Ollama 를 CPU 로 (포트 11501). 8B GPU 벤치와 동시에 돌아도 됨.
cd /workspace/karen-bench || exit 1
N=/workspace/karen-bench/ollama/bin/ollama
export OLLAMA_HOST=127.0.0.1:11501 OLLAMA_MODELS=$PWD/ollama-models OLLAMA_MAX_LOADED_MODELS=1 CUDA_VISIBLE_DEVICES=
sed 's#local_base_url = "http://localhost:11434"#local_base_url = "http://127.0.0.1:11501"#' config.example.toml > config.cpu.toml
export KAREN_CONFIG=$PWD/config.cpu.toml
grep -q 11501 config.cpu.toml || { echo "config.cpu.toml 포트 바꾸기 실패"; exit 1; }
$N list >/dev/null 2>&1 || { nohup $N serve > ollama-cpu.log 2>&1 & until $N list >/dev/null 2>&1; do sleep 1; done; }
m=qwen3.5:9b; n=qwen3.5-9b
for args in "" "--suite hard" "--suite hard2" "--only chat --chat-style v2" "--suite hard2 --only chat --chat-style v2"; do
  echo "== [$(date +%H:%M)] $m $args"
  # shellcheck disable=SC2086
  python3 -m karen.bench_big --model "$m" --name "$n" $args 2>&1 | tail -n 3
done
$N stop $m || true
echo "[$(date +%H:%M)] CPU9B-DONE"
