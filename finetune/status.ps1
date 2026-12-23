# CK 서버 학습 현황 한 번 보기: powershell -File finetune\status.ps1
# 서버 주소는 finetune\data\server.txt 에 '포트 계정@주소' 한 줄로 (git에 안 올라감)
$port, $target = (Get-Content "$PSScriptRoot\data\server.txt" -TotalCount 1).Trim() -split '\s+'
$s = @'
:
cd /workspace/finetune_9b
date '+now %F %T UTC'
ps -eo pid,lstart,etime,args | grep '[t]rain_lora.py' | head -1 | cut -c1-120
nvidia-smi -i 6,7 --query-gpu=memory.used,utilization.gpu --format=csv,noheader
tr '\r' '\n' < train.log | grep -aE "s/it" | tail -1 | grep -aoE "[0-9]+/[0-9]+ \[[^]]*\]" | tail -1
tr '\r' '\n' < train.log | grep -aoE "\{'(loss|eval_loss|train_runtime)'.*\}" | tail -8 | cut -c1-200
grep -aE "^exit|Error" train.log | tail -3
[ -f after.log ] && tail -4 after.log | cut -c1-200
'@
$s | & "$env:WINDIR\System32\OpenSSH\ssh.exe" -o BatchMode=yes -o ConnectTimeout=15 -p $port $target "tr -d '\r' | bash -s"
