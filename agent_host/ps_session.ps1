# pc-agent-host persistent PowerShell session loop.
# The Python host writes one protocol line per command to stdin:
#   PCHOST|CMD|<callId>|<base64(utf8 script)>
# and reads tagged lines back from stdout:
#   PCHOST|READY|<pid>
#   PCHOST|OUT|<callId>|<base64(utf8 stdout line)>
#   PCHOST|ERR|<callId>|<base64(utf8 error line)>
#   PCHOST|DONE|<callId>|<ok 0|1>|<LASTEXITCODE>
# Anything else on stdout (Write-Host, native programs) is forwarded raw and attributed
# to the running call by the Python side.
# Scripts run with Invoke-Expression in the session scope, so variables, functions,
# aliases, modules and the current directory persist between calls.
# The separator is '|' because it never appears in tags, call ids or base64 payloads,
# and String.Split([char]'|') behaves identically in Windows PowerShell 5.1 and PowerShell 7.

$ErrorActionPreference = 'Continue'
try { [Console]::InputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { $OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { $ProgressPreference = 'SilentlyContinue' } catch {}

$SEP = [char]'|'

function Write-ProtoLine([string]$line) {
    [Console]::Out.WriteLine($line)
    [Console]::Out.Flush()
}

function Write-OutLine([string]$callId, [string]$text) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
    Write-ProtoLine ('PCHOST|OUT|' + $callId + '|' + [Convert]::ToBase64String($bytes))
}

function Write-ErrLine([string]$callId, [string]$text) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($text)
    Write-ProtoLine ('PCHOST|ERR|' + $callId + '|' + [Convert]::ToBase64String($bytes))
}

Write-ProtoLine ('PCHOST|READY|' + $PID)

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if (-not $line.StartsWith('PCHOST|CMD|')) { continue }
    $parts = $line.Split($SEP)
    if ($parts.Length -lt 4) { continue }
    $callId = $parts[2]
    $b64 = $parts[3]
    $ok = 1
    $exit = ''
    try {
        $script = [System.Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64))
    } catch {
        Write-ErrLine $callId ('Protokol hatasi: komut cozulemedi: ' + $_.Exception.Message)
        Write-ProtoLine ('PCHOST|DONE|' + $callId + '|0|')
        continue
    }
    $errCountBefore = 0
    try { $errCountBefore = $Error.Count } catch {}
    try {
        Invoke-Expression $script 2>&1 | ForEach-Object {
            if ($null -eq $_) { return }
            if ($_ -is [System.Management.Automation.ErrorRecord]) {
                $ok = 0
                $text = $_.ToString()
                foreach ($l in ($text -split "`r?`n")) { Write-ErrLine $callId $l }
            } else {
                $text = $_.ToString()
                foreach ($l in ($text -split "`r?`n")) { Write-OutLine $callId $l }
            }
        }
    } catch {
        $ok = 0
        $errText = $_.ToString()
        foreach ($l in ($errText -split "`r?`n")) { Write-ErrLine $callId $l }
    }
    try {
        if ($Error.Count -gt $errCountBefore) {
            for ($i = 0; $i -lt ($Error.Count - $errCountBefore); $i++) {
                $e = $Error[$i]
                if ($null -ne $e) {
                    foreach ($l in ($e.ToString() -split "`r?`n")) { Write-ErrLine $callId $l }
                }
            }
        }
    } catch {}
    try { if ($null -ne $LASTEXITCODE) { $exit = [string]$LASTEXITCODE } } catch { $exit = '' }
    Write-ProtoLine ('PCHOST|DONE|' + $callId + '|' + $ok + '|' + $exit)
}
