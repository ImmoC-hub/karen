# 캐런 sparse MSIX 만들기 → 서명 → 설치 (코파일럿 키 설정에서 'Karen'을 고를 수 있게).
#   powershell -ExecutionPolicy Bypass -File packaging\msix\build.ps1
# 처음 한 번은 자체 서명 인증서를 만들어 '신뢰할 수 있는 사람'(컴퓨터)에 넣느라 관리자 확인 창이 뜬다.
# 도구(makeappx·signtool)는 NuGet의 Microsoft.Windows.SDK.BuildTools 를 $Work\tools\pkg 에 풀어 둔 것.
param(
    [string]$Work = "C:\Users\aig03\VSCode\Karen_msix",
    [string]$Version = "1.0.4.0"  # 아이콘을 바꾸면 올려야 Windows 아이콘 캐시가 새로 읽음
)
$ErrorActionPreference = "Stop"
$Root = Resolve-Path (Join-Path $PSScriptRoot "..\..")
$Python = "C:\Users\aig03\AppData\Local\Programs\Python\Python312"  # 시작프로그램 Karen.lnk 와 같은 파이썬
$Publisher = "CN=Karen Local Dev"
$Bin = Get-ChildItem "$Work\tools\pkg\bin" -Directory | Sort-Object Name | Select-Object -Last 1
$MakeAppx = Join-Path $Bin.FullName "x64\makeappx.exe"
$SignTool = Join-Path $Bin.FullName "x64\signtool.exe"

# 1) 패키지 내용: 매니페스트 + 아이콘
$Layout = "$Work\layout"
if (Test-Path $Layout) { Remove-Item -Recurse -Force $Layout }
New-Item -ItemType Directory -Force "$Layout\Assets", "$Layout\Public" | Out-Null
Set-Content -Encoding UTF8 "$Layout\Public\readme.txt" "Copilot key provider public folder (empty)."  # 빈 폴더는 안 묶여서
(Get-Content -Raw -Encoding UTF8 "$PSScriptRoot\AppxManifest.xml").
    Replace("{{PUBLISHER}}", $Publisher).Replace("{{VERSION}}", $Version).
    Replace("{{SCRIPT}}", (Join-Path $Root "Karen.pyw")) |
    Set-Content -Encoding UTF8 "$Layout\AppxManifest.xml"
# 아이콘은 트레이와 같은 그림(karen.tray.draw)을 크기마다 새로 그림.
# 시작 메뉴·검색·작업 관리자·코파일럿 키 설정은 targetsize-*(_altform-unplated) 판을 쓰는데,
# 없으면 44px 그림을 늘리거나 색 판 위에 얹어서 트레이와 달라 보인다.
Push-Location $Root
python -c @"
from karen.tray import draw
A = r'$Layout\Assets'
def save(name, size):
    draw(size).save(rf'{A}\{name}.png')
for base, s in [('StoreLogo', 50), ('Square150x150Logo', 150), ('Square44x44Logo', 44)]:
    save(base, s)
    for scale in (100, 125, 150, 200, 400):
        save(f'{base}.scale-{scale}', round(s * scale / 100))
for t in (16, 20, 24, 30, 32, 36, 40, 48, 60, 64, 72, 80, 96, 256):
    save(f'Square44x44Logo.targetsize-{t}', t)
    save(f'Square44x44Logo.targetsize-{t}_altform-unplated', t)
    save(f'Square44x44Logo.targetsize-{t}_altform-lightunplated', t)
"@
$code = $LASTEXITCODE; Pop-Location
if ($code) { throw "아이콘 만들기 실패" }

# 외부 위치 패키지(AllowExternalContent)는 로고를 패키지가 아니라 ExternalLocation(=파이썬 폴더)에서 찾는다.
# 없으면 시작 메뉴·검색에 빈 기본 아이콘이 뜸 → 파이썬 폴더의 Assets 에도 같은 그림을 둠.
$ExtAssets = Join-Path $Python "Assets"
if (Test-Path $ExtAssets) { Remove-Item -Recurse -Force $ExtAssets }
Copy-Item -Recurse "$Layout\Assets" $ExtAssets

# 크기별 아이콘을 고를 수 있게 resources.pri 만들기
$MakePri = Join-Path $Bin.FullName "x64\makepri.exe"
$PriCfg = "$Work\priconfig.xml"
& $MakePri createconfig /cf $PriCfg /dq ko-KR /pv 10.0.0 /o | Out-Null
if ($LASTEXITCODE) { throw "makepri createconfig 실패" }
# 기본 설정은 배율별 리소스 팩(resources.scale-*.pri)으로 쪼개는데, 패키지 하나뿐이라 다 한 파일에 넣음
$x = [xml](Get-Content -Raw $PriCfg)
$x.resources.SelectNodes("packaging") | ForEach-Object { [void]$x.resources.RemoveChild($_) }
$x.Save($PriCfg)
& $MakePri new /pr $Layout /cf $PriCfg /mn "$Layout\AppxManifest.xml" /of "$Layout\resources.pri" /o | Out-Null
if ($LASTEXITCODE) { throw "makepri new 실패" }

# 2) 묶기
$Msix = "$Work\Karen.msix"
& $MakeAppx pack /o /d $Layout /p $Msix /nv | Out-Host
if ($LASTEXITCODE) { throw "makeappx 실패" }

# 3) 인증서 (없으면 만들고 신뢰 등록)
$Cert = Get-ChildItem Cert:\CurrentUser\My | Where-Object { $_.Subject -eq $Publisher -and $_.NotAfter -gt (Get-Date) } | Select-Object -First 1
if (-not $Cert) {
    $Cert = New-SelfSignedCertificate -Type Custom -Subject $Publisher -KeyUsage DigitalSignature -FriendlyName "Karen MSIX" `
        -CertStoreLocation Cert:\CurrentUser\My -NotAfter (Get-Date).AddYears(5) `
        -TextExtension @("2.5.29.37={text}1.3.6.1.5.5.7.3.3", "2.5.29.19={text}")
}
$Cer = "$Work\Karen.cer"
Export-Certificate -Cert $Cert -FilePath $Cer | Out-Null
$trusted = Get-ChildItem Cert:\LocalMachine\TrustedPeople | Where-Object Thumbprint -eq $Cert.Thumbprint
if (-not $trusted) {
    Write-Host "관리자 확인 창에서 '예'를 눌러 주세요 (인증서를 신뢰할 수 있는 사람에 등록)."
    Start-Process powershell -Verb RunAs -Wait -ArgumentList "-NoProfile -Command Import-Certificate -FilePath '$Cer' -CertStoreLocation Cert:\LocalMachine\TrustedPeople"
    if (-not (Get-ChildItem Cert:\LocalMachine\TrustedPeople | Where-Object Thumbprint -eq $Cert.Thumbprint)) { throw "인증서 신뢰 등록 실패" }
}

# 4) 서명
& $SignTool sign /fd SHA256 /sha1 $Cert.Thumbprint /s My $Msix | Out-Host
if ($LASTEXITCODE) { throw "signtool 실패" }

# 5) 설치 (이미 있으면 바꿔 끼움)
Get-AppxPackage KarenAssistant | Remove-AppxPackage
Add-AppxPackage -Path $Msix -ExternalLocation $Python
Get-AppxPackage KarenAssistant | Select-Object Name, Version, PackageFamilyName, SignatureKind, InstallLocation
