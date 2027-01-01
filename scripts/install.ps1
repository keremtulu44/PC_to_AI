<#
.SYNOPSIS
    pc-agent-host kurulumu (Windows). Idempotent: ikinci koşu mevcut kurulumu bozmaz.

.DESCRIPTION
    1. Python 3.10+ ve PowerShell'i kontrol eder.
    2. Sanal ortam oluşturur (.venv) ve bağımlılıkları kurar.
    3. Token yoksa üretir; config.json yazar (token'ı yalnızca dosyaya koyar, ekrana YAZMAZ).
    4. Sandbox dizinini hazırlar.
    5. cloudflared varsa tünel bilgilerini .env'e yazar (TUNNEL_TOKEN verilmişse).
    6. Oturum açılışında otomatik başlatma için zamanlanmış görev kurar (opsiyonel).
    7. --StartDays ile sunucuyu hemen başlatabilir.

.EXAMPLE
    .\install.ps1
    .\install.ps1 -InstallDir "C:\pc-agent" -Port 8765 -TunnelToken "<cloudflare tunnel token>" -QuickTunnel
    .\install.ps1 -NoScheduledTask

.NOTES
    Admin yetkisi gerekmez (zamanlanmış görev kullanıcı düzeyinde kurulur).
    Kaldırma: .\uninstall.ps1
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'pc-agent'),
    [int]$Port = 8765,
    [string]$Host_ = '127.0.0.1',
    [string]$Token,
    [string]$TunnelToken,
    [string]$PublicHostname,
    [switch]$QuickTunnel,
    [switch]$NoScheduledTask,
    [switch]$InstallCloudflared,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'

function Write-Step([string]$text) { Write-Host "`n== $text" -ForegroundColor Cyan }
function Write-Ok([string]$text)   { Write-Host "  [ok]   $text" -ForegroundColor Green }
function Write-Warn2([string]$text){ Write-Host "  [warn] $text" -ForegroundColor Yellow }
function Write-Err2([string]$text) { Write-Host "  [HATA] $text" -ForegroundColor Red }

Write-Host "pc-agent-host kurulumu — hedef: $InstallDir" -ForegroundColor White

# ---------------------------------------------------------------- 1) Python ---
Write-Step '1/7 Python ve PowerShell kontrolü'
$python = $null
$pythonPrefix = @()
$probeCode = "import sys;print('%d.%d' % sys.version_info[:2])"
foreach ($cand in @(@('py', '-3'), @('python'), @('python3'))) {
    try {
        $exe = $cand[0]
        $exeArgs = @()
        if ($cand.Length -gt 1) { $exeArgs += $cand[1] }
        $exeArgs += @('-c', $probeCode)
        $ver = & $exe @exeArgs 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver) {
            $parts = "$ver".Trim().Split('.')
            if ([int]$parts[0] -ge 3 -and [int]$parts[1] -ge 10) {
                $python = $exe
                $pythonPrefix = @($cand | Select-Object -Skip 1)
                break
            }
        }
    } catch { }
}
if (-not $python) {
    # son çare: bilinen kurulum yolları
    foreach ($candPath in @("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe",
                            "$env:LOCALAPPDATA\Programs\Python\Python311\python.exe",
                            'C:\Python312\python.exe', 'C:\Python311\python.exe')) {
        if (Test-Path $candPath) { $python = $candPath; $pythonPrefix = @(); break }
    }
}
if (-not $python) {
    Write-Err2 'Python 3.10+ bulunamadı. https://www.python.org/downloads/windows/ adresinden kurup "Add python.exe to PATH" seçeneğini işaretleyin.'
    exit 1
}
Write-Ok ("Python: {0} {1} ({2})" -f $python, ($pythonPrefix -join ' '), "$ver")
$psVer = $PSVersionTable.PSVersion.ToString()
Write-Ok "PowerShell: $psVer ($($PSVersionTable.PSEdition))"
if ($PSVersionTable.PSEdition -ne 'Core' -and $PSVersionTable.PSVersion.Major -lt 5) {
    Write-Warn2 'Windows PowerShell 5.1 veya PowerShell 7 önerilir.'
}

# ---------------------------------------------------------------- 2) kopyala --
Write-Step '2/7 Dosyaların yerleştirilmesi'
$sourceDir = Split-Path -Parent $PSScriptRoot   # .../pc-agent (agent_host burada)
if (-not (Test-Path (Join-Path $sourceDir 'agent_host'))) {
    # Betik kurulum dizininden (InstallDir\scripts) çalıştırılmış olabilir: kendi kökünü kullan.
    if (Test-Path (Join-Path $InstallDir 'agent_host')) { $sourceDir = $InstallDir }
    else {
        Write-Err2 "'agent_host' klasörü bulunamadı: $sourceDir — paketi klasöre çıkarıp scripts\install.ps1 dosyasını çalıştırın."
        exit 1
    }
}
$srcFull = [IO.Path]::GetFullPath($sourceDir).TrimEnd('\')
$dstFull = [IO.Path]::GetFullPath($InstallDir).TrimEnd('\')
if ($srcFull -ieq $dstFull) {
    Write-Warn2 'Kaynak ve hedef aynı dizin; dosya kopyalama atlanıyor (yerinde kurulum).'
    $inPlace = $true
} else { $inPlace = $false }
New-Item -ItemType Directory -Force -Path $InstallDir | Out-Null
$targets = @('agent_host', 'cloudflare', 'docs', 'README.md', 'requirements.txt', '.env.example', 'config.example.json', 'VERSION')
if (-not $inPlace) {
foreach ($t in $targets) {
    $src = Join-Path $sourceDir $t
    if (-not (Test-Path $src)) { continue }
    $dst = Join-Path $InstallDir $t
    if (Test-Path $src -PathType Container) {
        New-Item -ItemType Directory -Force -Path $dst | Out-Null
        Copy-Item -Path (Join-Path $src '*') -Destination $dst -Recurse -Force
    } else {
        Copy-Item -Path $src -Destination $dst -Force
    }
}
New-Item -ItemType Directory -Force -Path (Join-Path $InstallDir 'scripts') | Out-Null
Get-ChildItem -Path $PSScriptRoot -Filter '*.ps1' | ForEach-Object {
    Copy-Item $_.FullName (Join-Path $InstallDir 'scripts') -Force
}
}  # inPlace değilse
Write-Ok "Dosyalar kopyalandı: $InstallDir"

# ---------------------------------------------------------------- 3) venv -----
Write-Step '3/7 Sanal ortam ve bağımlılıklar'
$venv = Join-Path $InstallDir '.venv'
$venvPy = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path $venvPy)) {
    & $python @($pythonPrefix + @('-m', 'venv', $venv)) 2>&1 | ForEach-Object { Write-Host "    $_" }
    if (-not (Test-Path $venvPy)) { Write-Err2 "venv oluşturulamadı: $venv"; exit 1 }
    Write-Ok 'venv oluşturuldu.'
} else {
    Write-Ok 'venv zaten var (korunuyor).'
}
$reqFile = Join-Path $InstallDir 'requirements.txt'
if (Test-Path $reqFile) {
    & $venvPy -m pip install --disable-pip-version-check -q --upgrade pip 2>&1 | Out-Null
    & $venvPy -m pip install --disable-pip-version-check -q -r $reqFile 2>&1 | ForEach-Object { Write-Host "    $_" }
    if ($LASTEXITCODE -ne 0) { Write-Err2 'Bağımlılıklar kurulamadı.'; exit 1 }
    Write-Ok 'Bağımlılıklar kuruldu (requirements.txt).'
} else {
    Write-Warn2 'requirements.txt bulunamadı; Pillow ve pywin32 elle kurulmalı.'
}

# ---------------------------------------------------------------- 4) token ----
Write-Step '4/7 Token ve yapılandırma'
$cfgPath = Join-Path $InstallDir 'config.json'
if (-not $Token) {
    if ((Test-Path $cfgPath) -and -not $Force) {
        try { $existing = Get-Content $cfgPath -Raw | ConvertFrom-Json; if ($existing.token) { $Token = $existing.token } } catch { }
    }
    if (-not $Token) {
        $bytes = New-Object byte[] 32
        [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
        $Token = ($bytes | ForEach-Object { $_.ToString('x2') }) -join ''
        Write-Ok 'Yeni 64 karakterlik token üretildi (config.json içine yazılacak).'
    } else {
        Write-Ok 'Mevcut token config.json içinden okundu.'
    }
} else {
    Write-Ok 'Token parametre olarak verildi.'
}
$sandbox = Join-Path $InstallDir 'sandbox'
New-Item -ItemType Directory -Force -Path $sandbox | Out-Null
$cfg = [ordered]@{
    host             = $Host_
    port             = $Port
    token            = $Token
    max_body_mb      = 700
    log_level        = 'INFO'
    log_file         = (Join-Path $InstallDir 'logs\agent-host.log')
    files            = [ordered]@{ sandbox_dir = $sandbox; allow_outside_sandbox = $false; max_download_mb = 512 }
    ps               = [ordered]@{ startup_timeout_s = 20; default_timeout_s = 30; max_timeout_s = 600; no_profile = $true }
    desktop          = [ordered]@{ enabled = $true; fail_on_mock = $true }
}
if (Test-Path $cfgPath) {
    $backup = "$cfgPath.bak"
    Copy-Item $cfgPath $backup -Force
    Write-Warn2 "Eski config yedeklendi: $backup"
}
# BOM'suz UTF-8: Python json.loads utf-8 ile okur, BOM baslangicta hata verir.
[System.IO.File]::WriteAllText($cfgPath, ($cfg | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
Write-Ok "config.json yazıldı: $cfgPath"
Write-Host "  Token'ı görmek için:  (Get-Content `"$cfgPath`" | ConvertFrom-Json).token" -ForegroundColor DarkGray

# ---------------------------------------------------------------- 5) env ------
Write-Step '5/7 Cloudflare ayarları (.env)'
$envPath = Join-Path $InstallDir '.env'
$envLines = @(
    "# pc-agent-host ortam değişkenleri — BU DOSYAYI KİMSEYLE PAYLAŞMAYIN"
    "AGENT_TOKEN=$Token"
    "AGENT_PORT=$Port"
    "AGENT_HOST=$Host_"
    "AGENT_SANDBOX=$sandbox"
)
if ($TunnelToken) {
    $envLines += "TUNNEL_TOKEN=$TunnelToken"
    Write-Ok 'TUNNEL_TOKEN .env dosyasına yazıldı (named tunnel).'
} elseif ($QuickTunnel) {
    $envLines += 'QUICK_TUNNEL=1'
    Write-Warn2 'QUICK TUNNEL seçildi: hostname her açılışta değişir ve SSE desteklenmez. Yalnızca deneme için.'
} else {
    $envLines += '# TUNNEL_TOKEN='
    Write-Warn2 'Tünel tokenı verilmedi. Cloudflare Dashboard → Networking → Tunnels → token alıp .env dosyasına ekleyin.'
}
if ($PublicHostname) { $envLines += "PUBLIC_HOSTNAME=$PublicHostname" }
Set-Content -Path $envPath -Value $envLines -Encoding UTF8
# .env'yi sadece kullanıcı okuyabilsin
try {
    $acl = Get-Acl $envPath
    $acl.SetAccessRuleProtection($true, $false)
    $rule = New-Object System.Security.AccessControl.FileSystemAccessRule($env:USERNAME, 'FullControl', 'Allow')
    $acl.SetAccessRule($rule)
    Set-Acl -Path $envPath -AclObject $acl
    Write-Ok '.env yazıldı ve izinleri kısıtlandı.'
} catch {
    Write-Warn2 ".env yazıldı ancak izinler kısıtlanamadı: $($_.Exception.Message)"
}

# ---------------------------------------------------------------- 6) cloudflared
Write-Step '6/7 cloudflared'
$cf = Get-Command cloudflared.exe -ErrorAction SilentlyContinue
if (-not $cf -and (Test-Path (Join-Path $InstallDir 'cloudflared.exe'))) { $cf = Join-Path $InstallDir 'cloudflared.exe' }
if (-not $cf -and $InstallCloudflared) {
    try {
        Write-Host '  cloudflared indiriliyor...' -ForegroundColor DarkGray
        $url = 'https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe'
        $dest = Join-Path $InstallDir 'cloudflared.exe'
        Invoke-WebRequest -Uri $url -OutFile $dest -UseBasicParsing
        $cf = $dest
        Write-Ok "cloudflared indirildi: $dest"
    } catch { Write-Warn2 "cloudflared indirilemedi: $($_.Exception.Message)" }
}
if ($cf) {
    $cfPath = if ($cf -is [string]) { $cf } else { $cf.Source }
    Write-Ok "cloudflared bulundu: $cfPath"
    try { $cfVer = (& $cfPath --version 2>&1 | Select-Object -First 1); Write-Ok "sürüm: $cfVer" } catch { }
} else {
    Write-Warn2 'cloudflared yok. Kurmak için: winget install --id Cloudflare.cloudflared   (ya da -InstallCloudflared ile tekrar çalıştırın)'
}

# ---------------------------------------------------------------- 7) görev ----
Write-Step '7/7 Otomatik başlatma'
if ($NoScheduledTask) {
    Write-Warn2 'Zamanlanmış görev atlandı (-NoScheduledTask).'
} else {
    $runner = Join-Path $InstallDir 'scripts\run-server.ps1'
    if (-not (Test-Path $runner)) {
        Copy-Item (Join-Path $PSScriptRoot 'run-server.ps1') $runner -Force -ErrorAction SilentlyContinue
    }
    $taskName = 'PCAgentHost'
    $existing = Get-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
    if ($existing) {
        Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
        Write-Ok 'Eski görev kaldırıldı (yeniden kuruluyor).'
    }
    try {
        $action = New-ScheduledTaskAction -Execute 'powershell.exe' `
            -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$runner`""
        $trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
        $trigger.Delay = 'PT20S'
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -StartWhenAvailable -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) `
            -ExecutionTimeLimit (New-TimeSpan -Days 0) -MultipleInstances IgnoreNew
        $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Description 'pc-agent-host (MCP sunucusu + cloudflared)' | Out-Null
        Write-Ok "Zamanlanmış görev kuruldu: $taskName (oturum açılışında, 20 sn gecikmeyle)"
    } catch {
        Write-Warn2 "Zamanlanmış görev kurulamadı: $($_.Exception.Message)"
        Write-Warn2 "Elle başlatmak için: powershell -ExecutionPolicy Bypass -File `"$runner`""
    }
}

Write-Host "`nKurulum tamam." -ForegroundColor Green
Write-Host "Sonraki adımlar:" -ForegroundColor White
Write-Host "  1) Sağlık kontrolü:  powershell -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'scripts\doctor.ps1')`""
Write-Host "  2) Sunucuyu başlat:  powershell -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'scripts\run-server.ps1')`""
Write-Host "  3) Token'ı al:       (Get-Content `"$cfgPath`" | ConvertFrom-Json).token"
Write-Host "  4) Cloudflare Worker'a BRIDGE_TOKEN ve UPSTREAM sırlarını girin (bkz. docs/KURULUM.md)."
Write-Host "  Kaldırma:            powershell -ExecutionPolicy Bypass -File `"$(Join-Path $InstallDir 'scripts\uninstall.ps1')`""
exit 0
