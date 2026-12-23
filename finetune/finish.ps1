# 학습이 끝난 9B를 받아서 Ollama에 넣고 채점: powershell -File finetune\finish.ps1 [-Name lora]
# 서버에서 after.sh(병합·변환)가 끝나 있어야 함. 이름은 karen-9b-<Name>, 지금 쓰는 karen-9b와 config.toml은 안 건드림
param([string]$Name = 'lora', [int]$Limit = 0)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$port, $target = (Get-Content "$PSScriptRoot\data\server.txt" -TotalCount 1).Trim() -split '\s+'
$ssh = "$env:WINDIR\System32\OpenSSH"
$remote = "/workspace/karen-9b-out/$Name"
$gguf = "$env:USERPROFILE\models\karen-9b-$Name-q4_K_M.gguf"
$want = (& "$ssh\ssh.exe" -o BatchMode=yes -o ConnectTimeout=15 -p $port $target "cat $remote.sha256") -split '\s+' | Select-Object -First 1
if (-not $want) { throw '서버에 변환된 파일이 아직 없어요' }
if (-not (Test-Path $gguf) -or (Get-FileHash $gguf).Hash -ne $want) {
    & "$ssh\scp.exe" -q -P $port "${target}:$remote-q4_k_m.gguf" $gguf
    if ((Get-FileHash $gguf).Hash -ne $want) { throw '받은 파일이 서버 것과 달라요 (다시 실행하세요)' }
}
Write-Output "받음: $gguf"
$mf = "$PSScriptRoot\data\Modelfile.$Name"
$text = (Get-Content "$PSScriptRoot\Modelfile.karen-9b" -Encoding utf8) | ForEach-Object { if ($_ -match '^FROM ') { "FROM $gguf" } else { $_ } }
[IO.File]::WriteAllLines($mf, $text)
$model = "karen-9b-$Name"
$ErrorActionPreference = 'Continue'
ollama create $model -f $mf
if ($LASTEXITCODE) { throw 'ollama create 실패' }
ollama stop karen-9b  # 메모리에 9B 두 개가 같이 올라가지 않게
Set-Location $root
$more = if ($Limit) { @('--limit', $Limit) } else { @() }
python -X utf8 -m karen.bench_big --model $model --suite new @more
python -X utf8 -m karen.bench_big --model $model --chat-style v2 @more
ollama stop $model
