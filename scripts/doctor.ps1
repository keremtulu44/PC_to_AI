<#
.SYNOPSIS
    pc-agent-host tanılama (doctor). Eksikleri tek tek raporlar, hiçbir adımı "geçti" diye uydurmaz.

.DESCRIPTION
    Kontroller:
      1. Python + venv + bağımlılıklar (Pillow, pywin32)
      2. config.json / .env tutarlılığı (token, port, sandbox)
      3. Yerel sağlık: GET /health (token ile)
      4. PowerShell oturum turu (ps_send ile)
      5. Masaüstü erişimi (kilitli ekran/UAC) + ekran listesi + örnek ekran görüntüsü
      6. cloudflared varlığı ve tünel durumu
      7. Zamanlanmış görev ve port dinleme durumu
      8. Dilerseniz uzaktan (Worker) sağlık: -PublicUrl -Token

.EXAMPLE
    .\doctor.ps1
    .\doctor.ps1 -InstallDir "C:\pc-agent"
    .\doctor.ps1 -PublicUrl "https://agent.ornek-alan.com" -Token "<AGENT_TOKEN>"
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'pc-agent'),
    [string]$Token,
    [string]$PublicUrl,
    [switch]$Json,
    [switch]$SkipServerCalls
)

$ErrorActionPreference = 'Continue'
$script:results = @()
function Add-Result([string]$name, [string]$status, [string]$detail) {
    $script:results += [pscustomobject]@{ kontrol = $name; durum = $status; ayrinti = $detail }
    if (-not $Json) {
        $color = switch ($status) { 'PASS' { 'Green' } 'WARN' { 'Yellow' } 'SKIP' { 'DarkGray' } default { 'Red' } }
        Write-Host ("  [{0,-4}] {1} — {2}" -f $status, $name, $detail) -ForegroundColor $color
    }
}

Write-Host "pc-agent-host doctor — $InstallDir" -ForegroundColor Cyan

# ---- 1) Python / venv / bağımlılıklar
$venvPy = Join-Path $InstallDir '.venv\Scripts\python.exe'
if (Test-Path $venvPy) {
    Add-Result 'venv' 'PASS' $venvPy
    $pyv = & $venvPy -c "import sys;print('.'.join(map(str,sys.version_info[:3])))" 2>$null
    Add-Result 'python sürümü' 'PASS' $pyv
    $pillow = & $venvPy -c "import PIL;print(PIL.__version__)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $pillow) { Add-Result 'Pillow' 'PASS' $pillow } else { Add-Result 'Pillow' 'FAIL' 'Kurulu değil: pip install pillow' }
    $win32 = & $venvPy -c "import win32api;print('ok')" 2>$null
    if ($LASTEXITCODE -eq 0) { Add-Result 'pywin32' 'PASS' 'kurulu' } else { Add-Result 'pywin32' 'WARN' 'opsiyonel (ctypes yedek yolu kullanılıyor)' }
} else {
    Add-Result 'venv' 'FAIL' "bulunamadı: $venvPy — install.ps1 çalıştırın"
}

# ---- 2) config / token
$cfgPath = Join-Path $InstallDir 'config.json'
$cfg = $null
if (Test-Path $cfgPath) {
    try { $cfg = Get-Content $cfgPath -Raw | ConvertFrom-Json; Add-Result 'config.json' 'PASS' $cfgPath } catch { Add-Result 'config.json' 'FAIL' "okunamadı: $($_.Exception.Message)" }
} else { Add-Result 'config.json' 'FAIL' "yok: $cfgPath" }
if (-not $Token -and $cfg) { $Token = $cfg.token }
if ($Token) {
    $len = $Token.ToString().Length
    if ($len -ge 32) { Add-Result 'token' 'PASS' "$len karakter" } else { Add-Result 'token' 'WARN' "$len karakter — en az 32 önerilir" }
} else { Add-Result 'token' 'FAIL' 'tanımlı değil' }
$port = if ($cfg) { [int]$cfg.port } else { 8765 }
$sandbox = if ($cfg -and $cfg.files) { [string]$cfg.files.sandbox_dir } else { Join-Path $InstallDir 'sandbox' }
if (Test-Path $sandbox) {
    try { $probe = Join-Path $sandbox '.doctor-probe'; Set-Content $probe 'x'; Remove-Item $probe -Force; Add-Result 'sandbox yazma' 'PASS' $sandbox }
    catch { Add-Result 'sandbox yazma' 'FAIL' "$sandbox yazılamıyor: $($_.Exception.Message)" }
} else { Add-Result 'sandbox' 'FAIL' "dizin yok: $sandbox" }

if ($SkipServerCalls) {
    Add-Result 'yerel sağlık' 'SKIP' '-SkipServerCalls'
} elseif ($Token) {
    $base = "http://127.0.0.1:$port"
    try {
        $h = Invoke-RestMethod -Uri "$base/health" -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 8
        Add-Result 'yerel sağlık' 'PASS' "v$($h.version) · $($h.tools) araç · $($h.platform) · auth=$($h.auth_required)"
        if ($h.desktop_status -and $h.desktop_status.locked) {
            Add-Result 'masaüstü oturumu' 'WARN' "KİLİTLİ: $($h.desktop_status.reason)"
        } elseif ($h.desktop_status -and $h.desktop_status.available) {
            Add-Result 'masaüstü oturumu' 'PASS' "ad: $($h.desktop_status.name)"
        } else {
            Add-Result 'masaüstü oturumu' 'WARN' "$($h.desktop_status.reason)"
        }
        # PowerShell turu
        try {
            $body = @{ tool = 'ps_send'; arguments = @{ script = '$PSVersionTable.PSVersion.ToString() + " | " + $env:COMPUTERNAME' } } | ConvertTo-Json -Depth 5
            $r = Invoke-RestMethod -Uri "$base/call" -Method Post -Headers @{ Authorization = "Bearer $Token" } -ContentType 'application/json' -Body $body -TimeoutSec 30
            if ($r.ok) { Add-Result 'PowerShell turu' 'PASS' ($r.result.output -replace "`r?`n", ' ').Trim() }
            else { Add-Result 'PowerShell turu' 'FAIL' ($r.result | ConvertTo-Json -Compress -Depth 4) }
        } catch { Add-Result 'PowerShell turu' 'FAIL' $_.Exception.Message }
        # ekran görüntüsü
        try {
            $body = @{ tool = 'screenshot_region'; arguments = @{ x = 0; y = 0; width = 64; height = 64 } } | ConvertTo-Json
            $r = Invoke-RestMethod -Uri "$base/call" -Method Post -Headers @{ Authorization = "Bearer $Token" } -ContentType 'application/json' -Body $body -TimeoutSec 20
            if ($r.ok) { Add-Result 'ekran görüntüsü' 'PASS' "$($r.result.width)x$($r.result.height), $($r.result.bytes) bayt" }
            else { Add-Result 'ekran görüntüsü' 'FAIL' ($r.result | ConvertTo-Json -Compress -Depth 4) }
        } catch { Add-Result 'ekran görüntüsü' 'FAIL' $_.Exception.Message }
        # ekran listesi
        try {
            $r = Invoke-RestMethod -Uri "$base/call" -Method Post -Headers @{ Authorization = "Bearer $Token" } -ContentType 'application/json' -Body (@{ tool = 'screen_list' } | ConvertTo-Json) -TimeoutSec 15
            if ($r.ok) { Add-Result 'ekranlar' 'PASS' (($r.result.screens | ForEach-Object { "$($_.width)x$($_.height)@$($_.scale)" }) -join ', ') }
        } catch { Add-Result 'ekranlar' 'WARN' $_.Exception.Message }
    } catch {
        Add-Result 'yerel sağlık' 'FAIL' "http://127.0.0.1:$port/health erişilemedi: $($_.Exception.Message) — sunucu çalışıyor mu? (run-server.ps1)"
    }
}

# ---- cloudflared
$cf = Get-Command cloudflared.exe -ErrorAction SilentlyContinue
if (-not $cf) { $cand = Join-Path $InstallDir 'cloudflared.exe'; if (Test-Path $cand) { $cf = $cand } }
if ($cf) {
    $cfPath = if ($cf -is [string]) { $cf } else { $cf.Source }
    try { $v = (& $cfPath --version 2>&1 | Select-Object -First 1); Add-Result 'cloudflared' 'PASS' "$cfPath — $v" } catch { Add-Result 'cloudflared' 'WARN' "$cfPath çalıştırılamadı" }
} else { Add-Result 'cloudflared' 'WARN' 'kurulu değil (winget install --id Cloudflare.cloudflared)' }
$tunnelToken = $false
$envPath = Join-Path $InstallDir '.env'
if (Test-Path $envPath) {
    $envText = Get-Content $envPath -Raw
    $tunnelToken = $envText -match '(?m)^TUNNEL_TOKEN=\S'
    if ($tunnelToken) { Add-Result '.env TUNNEL_TOKEN' 'PASS' 'named tunnel yapılandırılmış' }
    elseif ($envText -match 'QUICK_TUNNEL=1') { Add-Result 'tünel' 'WARN' 'QUICK_TUNNEL: hostname değişken, SSE yok — yalnızca deneme' }
    else { Add-Result 'tünel' 'WARN' 'TUNNEL_TOKEN tanımlı değil' }
} else { Add-Result '.env' 'WARN' "yok: $envPath" }

# ---- zamanlanmış görev + port
$task = Get-ScheduledTask -TaskName 'PCAgentHost' -ErrorAction SilentlyContinue
if ($task) { Add-Result 'zamanlanmış görev' 'PASS' "PCAgentHost — durum: $($task.State)" } else { Add-Result 'zamanlanmış görev' 'WARN' 'kurulu değil (install.ps1 -NoScheduledTask kullanılmış olabilir)' }
try {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction Stop
    $procId = ($conn | Select-Object -First 1).OwningProcess
    $pname = (Get-Process -Id $procId -ErrorAction SilentlyContinue).ProcessName
    Add-Result 'port dinleme' 'PASS' "$port dinleniyor (pid $procId, $pname)"
} catch { Add-Result 'port dinleme' 'WARN' "$port dinlenmiyor (sunucu kapalı olabilir)" }

# ---- uzaktan (Worker) sağlık
if ($PublicUrl -and $Token) {
    try {
        $r = Invoke-RestMethod -Uri ($PublicUrl.TrimEnd('/') + '/health') -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 15
        Add-Result 'köprü üzerinden sağlık' 'PASS' "v$($r.version) · $($r.tools) araç · ölçüm $((Get-Date).ToString('HH:mm:ss'))"
    } catch {
        Add-Result 'köprü üzerinden sağlık' 'FAIL' "$PublicUrl/health erişilemedi: $($_.Exception.Message) — Worker UPSTREAM/BRIDGE_TOKEN ve tünel durumunu kontrol edin"
    }
} elseif ($PublicUrl) {
    Add-Result 'köprü üzerinden sağlık' 'SKIP' '-Token verilmedi'
}

$fail = ($script:results | Where-Object { $_.durum -eq 'FAIL' }).Count
$warn = ($script:results | Where-Object { $_.durum -eq 'WARN' }).Count
$pass = ($script:results | Where-Object { $_.durum -eq 'PASS' }).Count
if ($Json) {
    $script:results | ConvertTo-Json -Depth 4
} else {
    Write-Host "`nÖzet: $pass PASS · $warn WARN · $fail FAIL" -ForegroundColor $(if ($fail) { 'Red' } elseif ($warn) { 'Yellow' } else { 'Green' })
}
if ($fail -gt 0) { exit 2 } else { exit 0 }
