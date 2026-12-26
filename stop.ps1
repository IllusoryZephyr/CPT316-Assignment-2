$ErrorActionPreference = "SilentlyContinue"

$Root = $PSScriptRoot
$PidFile = Join-Path $Root ".pids.json"

function Stop-PidTree {
    param([int]$ProcessId)
    if ($ProcessId -le 0) { return }
    $proc = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
    if ($proc) {
        & taskkill.exe /PID $ProcessId /T /F | Out-Null
        if ($LASTEXITCODE -ne 0) {
            Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
        }
    }
}

# 1. Stop process trees recorded in .pids.json
if (Test-Path $PidFile) {
    try {
        $saved = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($prop in $saved.PSObject.Properties) {
            $pidVal = [int]$prop.Value
            if ($pidVal -gt 0) {
                Stop-PidTree -ProcessId $pidVal
            }
        }
    } catch {
        # ignore malformed pid file
    }
    Remove-Item $PidFile -Force -ErrorAction SilentlyContinue
}

# 2. Ensure anything still listening on ports 8080, 8000, 1880 is stopped
$ports = @(8080, 8000, 1880)
foreach ($port in $ports) {
    $conns = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($conns) {
        $ownerPids = $conns | Select-Object -ExpandProperty OwningProcess -Unique
        foreach ($ownerPid in $ownerPids) {
            if ([int]$ownerPid -gt 0) {
                Stop-PidTree -ProcessId ([int]$ownerPid)
            }
        }
    }
}

Start-Sleep -Milliseconds 400

Write-Host ""
Write-Host "=== Service Shutdown Status ===" -ForegroundColor Cyan
foreach ($port in $ports) {
    $stillUp = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($stillUp) {
        Write-Host ("Port {0} : STILL LISTENING" -f $port) -ForegroundColor Red
    } else {
        Write-Host ("Port {0} : STOPPED" -f $port) -ForegroundColor Green
    }
}
Write-Host ""
