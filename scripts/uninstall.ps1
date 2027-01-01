<#
.SYNOPSIS
    pc-agent-host'u kaldırır: zamanlanmış görevi siler, çalışan süreçleri durdurur.

.DESCRIPTION
    Varsayılan olarak dosyaları SİLMEZ; -RemoveFiles ile kurulum dizinini de kaldırır.
    -KeepSandbox ile indirilen dosyaların bulunduğu sandbox dizinini korur.

.EXAMPLE
    .\uninstall.ps1
    .\uninstall.ps1 -RemoveFiles -KeepSandbox
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'pc-agent'),
    [switch]$RemoveFiles,
    [switch]$KeepSandbox
)

$ErrorActionPreference = 'Continue'
Write-Host "pc-agent-host kaldırma — $InstallDir" -ForegroundColor Cyan

$task = Get-ScheduledTask -TaskName 'PCAgentHost' -ErrorAction SilentlyContinue
if ($task) {
    Unregister-ScheduledTask -TaskName 'PCAgentHost' -Confirm:$false -ErrorAction SilentlyContinue
    Write-Host '  [ok] Zamanlanmış görev silindi.' -ForegroundColor Green
} else {
    Write-Host '  [--] Zamanlanmış görev yok.' -ForegroundColor DarkGray
}

# Süreçleri durdur (yalnızca bu kurulum dizininden çalışanlar)
$stopped = 0
Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.CommandLine -and $_.CommandLine -match 'agent_host' -and $_.CommandLine -like "*$InstallDir*") {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        $stopped++
    }
}
Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" -ErrorAction SilentlyContinue | ForEach-Object {
    if ($_.CommandLine -and $_.CommandLine -like "*$InstallDir*") {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        $stopped++
    }
}
if ($stopped) { Write-Host "  [ok] $stopped süreç durduruldu." -ForegroundColor Green } else { Write-Host '  [--] Durdurulacak süreç yok.' -ForegroundColor DarkGray }

if ($RemoveFiles) {
    $sandbox = Join-Path $InstallDir 'sandbox'
    if ($KeepSandbox -and (Test-Path $sandbox)) {
        $tmp = Join-Path $env:TEMP ("pc-agent-sandbox-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
        Move-Item -Path $sandbox -Destination $tmp -Force -ErrorAction SilentlyContinue
        Write-Host "  [ok] sandbox korundu: $tmp" -ForegroundColor Green
    }
    if (Test-Path $InstallDir) {
        Remove-Item -Path $InstallDir -Recurse -Force -ErrorAction SilentlyContinue
        if (Test-Path $InstallDir) { Write-Host "  [warn] Bazı dosyalar silinemedi (kilitli olabilir): $InstallDir" -ForegroundColor Yellow }
        else { Write-Host "  [ok] Kurulum dizini silindi: $InstallDir" -ForegroundColor Green }
    }
} else {
    Write-Host "  [--] Dosyalar korundu. Tamamen silmek için: .\uninstall.ps1 -RemoveFiles" -ForegroundColor DarkGray
}

Write-Host ''
Write-Host 'Cloudflare tarafı: Worker panelinden silin ya da yayını kaldırın:' -ForegroundColor White
Write-Host '  cd cloudflare\worker;  npx wrangler delete' -ForegroundColor DarkGray
Write-Host 'Tunnel paneli: Networking → Tunnels → tüneli silin (isteğe bağlı).' -ForegroundColor DarkGray
exit 0
