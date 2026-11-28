# 캐런 sparse MSIX 만들기 → 서명 → 설치 (코파일럿 키 설정에서 'Karen'을 고를 수 있게).
#   powershell -ExecutionPolicy Bypass -File packaging\msix\build.ps1
# 처음 한 번은 자체 서명 인증서를 만들어 '신뢰할 수 있는 사람'(컴퓨터)에 넣느라 관리자 확인 창이 뜬다.
# 도구(makeappx·signtool)는 NuGet의 Microsoft.Windows.SDK.BuildTools 를 $Work\tools\pkg 에 풀어 둔 것.
param(
    [string]$Work = "C:\Users\aig03\VSCode\Karen_msix",
    [string]$Version = "1.0.0.0"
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
python -c @"
from PIL import Image
im = Image.open(r'$Root\data\karen.ico'); im.load()
im = im.convert('RGBA')
for name, s in [('StoreLogo', 50), ('Square150x150Logo', 150), ('Square44x44Logo', 44)]:
    im.resize((s, s), Image.LANCZOS).save(rf'$Layout\Assets\{name}.png')
"@
if ($LASTEXITCODE) { throw "아이콘 만들기 실패" }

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
