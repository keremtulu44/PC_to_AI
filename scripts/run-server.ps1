<#
.SYNOPSIS
    pc-agent-host'u (ve isteğe bağlı cloudflared tünelini) çalıştırır. Loglar logs/ altına yazılır.

.DESCRIPTION
    Bu betik zamanlanmış görev tarafından da çağrılır. İki çocuk süreç yönetir:
      - agent_host  (python -m agent_host --config config.json)
      - cloudflared (TUNNEL_TOKEN varsa "tunnel run --token", QUICK_TUNNEL=1 ise --url)
    Biri çıkarsa diğerini de kapatır. Ctrl+C ile temiz kapanır.

.EXAMPLE
    .\run-server.ps1
    .\run-server.ps1 -NoTunnel
    .\run-server.ps1 -InstallDir "C:\pc-agent"
#>
[CmdletBinding()]
param(
    [string]$InstallDir = (Join-Path $env:LOCALAPPDATA 'pc-agent'),
    [switch]$NoTunnel,
    [switch]$QuickTunnel,
    [int]$RestartDelaySeconds = 5
)

$ErrorActionPreference = 'Stop'
$logDir = Join-Path $InstallDir 'logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$venvPy = Join-Path $InstallDir '.venv\Scripts\python.exe'
$cfgPath = Join-Path $InstallDir 'config.json'
if (-not (Test-Path $venvPy)) { Write-Host "venv yok: $venvPy — install.ps1 çalıştırın" -ForegroundColor Red; exit 1 }
if (-not (Test-Path $cfgPath)) { Write-Host "config.json yok: $cfgPath" -ForegroundColor Red; exit 1 }

# .env yükle (basit KEY=VALUE)
$envPath = Join-Path $InstallDir '.env'
$envMap = @{}
if (Test-Path $envPath) {
    Get-Content $envPath | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
            $k, $v = $line.Split('=', 2)
            $envMap[$k.Trim()] = $v.Trim()
        }
    }
}
foreach ($k in $envMap.Keys) { Set-Item -Path "Env:$k" -Value $envMap[$k] }

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$hostLog = Join-Path $logDir "agent-host-$stamp.log"
$hostErr = Join-Path $logDir "agent-host-$stamp.err.log"
$tunnelLog = Join-Path $logDir "cloudflared-$stamp.log"

Write-Host "[$(Get-Date -Format 'HH:mm:ss')] agent_host başlatılıyor (log: $hostLog)" -ForegroundColor Cyan
$hostProc = Start-Process -FilePath $venvPy -ArgumentList @('-m', 'agent_host', '--config', $cfgPath) `
    -WorkingDirectory $InstallDir -RedirectStandardOutput $hostLog -RedirectStandardError $hostErr `
    -PassThru -WindowStyle Hidden

# eski logları temizle (son 20 dosya kalsın)
Get-ChildItem $logDir -Filter 'agent-host-*.log' | Sort-Object LastWriteTime -Descending |
    Select-Object -Skip 20 | Remove-Item -Force -ErrorAction SilentlyContinue

Start-Sleep -Seconds 3
if ($hostProc.HasExited) {
    Write-Host "agent_host hemen çıktı (kod $($hostProc.ExitCode)). Hata logu:" -ForegroundColor Red
    Get-Content $hostErr -Tail 30 -ErrorAction SilentlyContinue | ForEach-Object { Write-Host "  $_" }
    exit 1
}
Write-Host "[$(Get-Date -Format 'HH:mm:ss')] agent_host çalışıyor (pid $($hostProc.Id))" -ForegroundColor Green

# ---- tünel -------------------------------------------------------------------
$tunnelProc = $null
$tunnelToken = $env:TUNNEL_TOKEN
$quick = $QuickTunnel -or ($env:QUICK_TUNNEL -eq '1')
if (-not $NoTunnel) {
    $cfCmd = Get-Command cloudflared.exe -ErrorAction SilentlyContinue
    $cfPath = if ($cfCmd) { $cfCmd.Source } else { Join-Path $InstallDir 'cloudflared.exe' }
    if (Test-Path $cfPath) {
        $port = 8765
        try { $port = (Get-Content $cfgPath -Raw | ConvertFrom-Json).port } catch { }
        if ($tunnelToken) {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] cloudflared başlatılıyor (named tunnel)" -ForegroundColor Cyan
            $tunnelArgs = @('tunnel', '--no-autoupdate', 'run', '--token', $tunnelToken)
            if ($env:PUBLIC_HOSTNAME) {
                # Yönlendirme kuralı token'lı tünellerde dashboard'dan yönetilir; bilgi amaçlı yazılır.
                Write-Host "  yayın adresi (dashboard): https://$($env:PUBLIC_HOSTNAME)" -ForegroundColor DarkGray
            }
            $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList $tunnelArgs -WorkingDirectory $InstallDir `
                -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] cloudflared çalışıyor (pid $($tunnelProc.Id))" -ForegroundColor Green
        } elseif ($quick) {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] cloudflared QUICK TUNNEL (deneme amaçlı; hostname değişken, SSE yok)" -ForegroundColor Yellow
            $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$port") `
                -WorkingDirectory $InstallDir -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
        } else {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] TUNNEL_TOKEN yok — tünel başlatılmadı (yerel erişim: http://127.0.0.1:$port)" -ForegroundColor Yellow
        }
    } else {
        Write-Host "[$(Get-Date -Format 'HH:mm:ss')] cloudflared bulunamadı — tünel atlandı" -ForegroundColor Yellow
    }
}

# ---- bekleme döngüsü (biri çıkarsa diğerini kapat) ---------------------------
try {
    while ($true) {
        Start-Sleep -Seconds 2
        if ($hostProc.HasExited) {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] agent_host sonlandı (kod $($hostProc.ExitCode)); $RestartDelaySeconds sn sonra yeniden başlatılacak" -ForegroundColor Yellow
            if ($tunnelProc -and -not $tunnelProc.HasExited) { try { $tunnelProc.Kill() } catch { } }
            Start-Sleep -Seconds $RestartDelaySeconds
            $stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
            $hostLog = Join-Path $logDir "agent-host-$stamp.log"
            $hostErr = Join-Path $logDir "agent-host-$stamp.err.log"
            $hostProc = Start-Process -FilePath $venvPy -ArgumentList @('-m', 'agent_host', '--config', $cfgPath) `
                -WorkingDirectory $InstallDir -RedirectStandardOutput $hostLog -RedirectStandardError $hostErr -PassThru -WindowStyle Hidden
            Start-Sleep -Seconds 3
            if ($tunnelToken) {
                $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList @('tunnel', '--no-autoupdate', 'run', '--token', $tunnelToken) `
                    -WorkingDirectory $InstallDir -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
            } elseif ($quick) {
                $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$port") `
                    -WorkingDirectory $InstallDir -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
            }
            continue
        }
        if ($tunnelProc -and $tunnelProc.HasExited) {
            Write-Host "[$(Get-Date -Format 'HH:mm:ss')] cloudflared sonlandı (kod $($tunnelProc.ExitCode)); 10 sn sonra yeniden başlatılacak" -ForegroundColor Yellow
            Start-Sleep -Seconds 10
            if ($tunnelToken) {
                $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList @('tunnel', '--no-autoupdate', 'run', '--token', $tunnelToken) `
                    -WorkingDirectory $InstallDir -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
            } elseif ($quick) {
                $tunnelProc = Start-Process -FilePath $cfPath -ArgumentList @('tunnel', '--no-autoupdate', '--url', "http://127.0.0.1:$port") `
                    -WorkingDirectory $InstallDir -RedirectStandardOutput $tunnelLog -RedirectStandardError "$tunnelLog.err" -PassThru -WindowStyle Hidden
            }
        }
    }
} finally {
    Write-Host "[$(Get-Date -Format 'HH:mm:ss')] kapanıyor..." -ForegroundColor Yellow
    if ($tunnelProc -and -not $tunnelProc.HasExited) { try { $tunnelProc.Kill() } catch { } }
    if ($hostProc -and -not $hostProc.HasExited) { try { $hostProc.Kill() } catch { } }
}
