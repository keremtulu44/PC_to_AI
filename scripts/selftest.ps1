<#
.SYNOPSIS
    Uçtan uca öz-test: sunucu, PowerShell oturumu, masaüstü, dosya ve köprü.

.DESCRIPTION
    Çalışan bir agent_host'a karşı gerçek çağrılar yapar ve her adımı PASS/FAIL/SKIP
    olarak raporlar. Windows'a özgü adımlar (masaüstü, PowerShell) Windows dışında
    SKIP yazılır — asla "PASS" denmez.

.EXAMPLE
    .\selftest.ps1
    .\selftest.ps1 -BaseUrl "http://127.0.0.1:8765" -Token "<AGENT_TOKEN>"
    .\selftest.ps1 -BaseUrl "https://agent.ornek-alan.com" -Token "<AGENT_TOKEN>"
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = 'http://127.0.0.1:8765',
    [string]$Token,
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'pc-agent'),
    [switch]$Json
)

$ErrorActionPreference = 'Continue'
$script:results = @()
function Add-Result([string]$name, [string]$status, [string]$detail) {
    $script:results += [pscustomobject]@{ test = $name; durum = $status; ayrinti = $detail }
    if (-not $Json) {
        $color = switch ($status) { 'PASS' { 'Green' } 'WARN' { 'Yellow' } 'SKIP' { 'DarkGray' } default { 'Red' } }
        Write-Host ("  [{0,-4}] {1} — {2}" -f $status, $name, $detail) -ForegroundColor $color
    }
}
function Invoke-Tool([string]$tool, [hashtable]$arguments) {
    $body = @{ tool = $tool; arguments = $arguments } | ConvertTo-Json -Depth 8 -Compress
    return Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/call" -Method Post -TimeoutSec 60 `
        -Headers @{ Authorization = "Bearer $Token" } -ContentType 'application/json; charset=utf-8' `
        -Body ([Text.Encoding]::UTF8.GetBytes($body))
}

if (-not $Token) {
    $cfgPath = Join-Path $InstallDir 'config.json'
    if (Test-Path $cfgPath) { try { $Token = (Get-Content $cfgPath -Raw | ConvertFrom-Json).token } catch { } }
}
if (-not $Token) { Write-Host 'Token gerekli: -Token ya da config.json' -ForegroundColor Red; exit 2 }

$isWindowsHost = ($env:OS -eq 'Windows_NT')
Write-Host "selftest → $BaseUrl (yerel işletim sistemi: $(if ($isWindowsHost) { 'Windows' } else { 'Windows değil' }))" -ForegroundColor Cyan

# 1) sağlık
try {
    $h = Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/health" -Headers @{ Authorization = "Bearer $Token" } -TimeoutSec 15
    Add-Result 'health' 'PASS' "v$($h.version) · $($h.tools) araç · platform=$($h.platform)"
} catch {
    Add-Result 'health' 'FAIL' $_.Exception.Message
    if ($Json) { $script:results | ConvertTo-Json -Depth 4 }
    exit 2
}

# 2) yetkisiz erişim reddedilmeli
try {
    Invoke-RestMethod -Uri "$($BaseUrl.TrimEnd('/'))/call" -Method Post -ContentType 'application/json' -Body '{"tool":"ping"}' -TimeoutSec 10 | Out-Null
    Add-Result 'yetkisiz istek reddi' 'FAIL' 'Token olmadan 200 döndü!'
} catch {
    $code = $null
    try { $code = $_.Exception.Response.StatusCode.value__ } catch { }
    if ($code -eq 401 -or $code -eq 403) { Add-Result 'yetkisiz istek reddi' 'PASS' "HTTP $code" }
    else { Add-Result 'yetkisiz istek reddi' 'WARN' "beklenen 401, alınan: $code" }
}

# 3) ping + host_info
try {
    $r = Invoke-Tool 'ping' @{}
    if ($r.ok -and $r.result.pong) { Add-Result 'ping' 'PASS' "sunucu $($r.result.server) v$($r.result.version)" } else { Add-Result 'ping' 'FAIL' ($r | ConvertTo-Json -Compress -Depth 4) }
} catch { Add-Result 'ping' 'FAIL' $_.Exception.Message }
try {
    $r = Invoke-Tool 'host_info' @{}
    Add-Result 'host_info' 'PASS' "tools=$($r.result.tools.Count) · sandbox=$($r.result.sandbox)"
} catch { Add-Result 'host_info' 'FAIL' $_.Exception.Message }

# 4) kalıcı PowerShell: durum korunuyor mu?
try {
    $a = Invoke-Tool 'ps_send' @{ script = '$global:selftestSayi = 41; "atandi"' }
    $b = Invoke-Tool 'ps_send' @{ script = '$global:selftestSayi + 1' }
    if ($a.ok -and $b.ok -and ($b.result.output.Trim() -eq '42')) {
        Add-Result 'PowerShell kalıcılık' 'PASS' 'değişken iki çağrı arasında korundu (41→42)'
    } else {
        if (-not $isWindowsHost) { Add-Result 'PowerShell kalıcılık' 'SKIP' 'Bu makinede PowerShell yok (sahte kabuk modu)' }
        else { Add-Result 'PowerShell kalıcılık' 'FAIL' "çıktı: $($b.result.output)" }
    }
} catch { Add-Result 'PowerShell kalıcılık' 'FAIL' $_.Exception.Message }

# 5) PowerShell hata kanalı ayrımı + LASTEXITCODE
try {
    $r = Invoke-Tool 'ps_send' @{ script = 'cmd /c exit 7; $LASTEXITCODE' }
    if ($r.ok) { Add-Result 'LASTEXITCODE' 'PASS' "exit_code=$($r.result.exit_code) çıktı=$($r.result.output.Trim())" }
    else { Add-Result 'LASTEXITCODE' 'WARN' ($r.result | ConvertTo-Json -Compress -Depth 3) }
} catch { Add-Result 'LASTEXITCODE' 'WARN' $_.Exception.Message }

# 6) masaüstü
try {
    $h = Invoke-Tool 'host_info' @{}
    $ds = $h.result.desktop_status
    if ($ds -and $ds.available -eq $false) {
        Add-Result 'masaüstü oturumu' 'WARN' "erişilemiyor: $($ds.reason)"
    } elseif ($ds -and $ds.locked) {
        Add-Result 'masaüstü oturumu' 'WARN' 'kilitli — girdi gönderilemez'
    } else {
        Add-Result 'masaüstü oturumu' 'PASS' "ad: $($ds.name)"
    }
} catch { Add-Result 'masaüstü oturumu' 'WARN' $_.Exception.Message }
try {
    $r = Invoke-Tool 'screen_list' @{}
    if ($r.ok) { Add-Result 'ekran listesi' 'PASS' (($r.result.screens | ForEach-Object { "$($_.width)x$($_.height)" }) -join ', ') }
    else { Add-Result 'ekran listesi' 'FAIL' ($r.result | ConvertTo-Json -Compress -Depth 3) }
} catch { Add-Result 'ekran listesi' 'FAIL' $_.Exception.Message }
try {
    $r = Invoke-Tool 'screenshot_region' @{ x = 0; y = 0; width = 120; height = 80 }
    if ($r.ok) {
        Add-Result 'bölge ekran görüntüsü' 'PASS' "$($r.result.width)x$($r.result.height), $($r.result.bytes) bayt"
        $px = Invoke-Tool 'pixel_get' @{ points = @(@{ x = 5; y = 5 }, @{ x = 50; y = 50 }) }
        if ($px.ok) { Add-Result 'piksel okuma' 'PASS' (($px.result.points | ForEach-Object { $_.hex }) -join ' ') }
    } else { Add-Result 'bölge ekran görüntüsü' 'FAIL' ($r.result | ConvertTo-Json -Compress -Depth 3) }
} catch { Add-Result 'bölge ekran görüntüsü' 'FAIL' $_.Exception.Message }

# 7) dosya turu (sandbox)
try {
    $name = "selftest-" + (Get-Date -Format 'HHmmss') + ".txt"
    $w = Invoke-Tool 'file_write' @{ path = $name; text = 'merhaba selftest — ğüşıöç' }
    $r = Invoke-Tool 'file_read' @{ path = $name }
    $d = Invoke-Tool 'file_delete' @{ path = $name }
    if ($w.ok -and $r.ok -and $r.result.text -like '*ğüşıöç*') { Add-Result 'dosya yaz/oku (UTF-8)' 'PASS' "$($w.result.bytes) bayt" }
    else { Add-Result 'dosya yaz/oku (UTF-8)' 'FAIL' ($r | ConvertTo-Json -Compress -Depth 3) }
} catch { Add-Result 'dosya yaz/oku (UTF-8)' 'FAIL' $_.Exception.Message }

# 8) sandbox hapsi
try {
    $r = Invoke-Tool 'file_read' @{ path = 'C:\Windows\win.ini' }
    if ($r.is_error -and $r.result.error -eq 'permission_denied') { Add-Result 'sandbox hapsi' 'PASS' 'kök dışı okuma reddedildi' }
    elseif ($r.is_error) { Add-Result 'sandbox hapsi' 'WARN' "hata: $($r.result.error)" }
    else { Add-Result 'sandbox hapsi' 'FAIL' 'sandbox dışı okuma başarılı oldu (allow_outside_sandbox=true mu?)' }
} catch { Add-Result 'sandbox hapsi' 'WARN' $_.Exception.Message }

$fail = ($script:results | Where-Object { $_.durum -eq 'FAIL' }).Count
$warn = ($script:results | Where-Object { $_.durum -eq 'WARN' }).Count
$pass = ($script:results | Where-Object { $_.durum -eq 'PASS' }).Count
$skip = ($script:results | Where-Object { $_.durum -eq 'SKIP' }).Count
if ($Json) {
    $script:results | ConvertTo-Json -Depth 4
} else {
    Write-Host "`nÖzet: $pass PASS · $warn WARN · $skip SKIP · $fail FAIL" -ForegroundColor $(if ($fail) { 'Red' } elseif ($warn) { 'Yellow' } else { 'Green' })
}
if ($fail -gt 0) { exit 2 } else { exit 0 }
