param(
    [switch]$Seed
)

$ErrorActionPreference = "Stop"

# Windows PowerShell's Start-Process cannot copy an environment containing
# both PATH and Path. Keep the active virtual environment first, then add
# any missing directories from the other spelling. Only repair this process.
$processEnv = [Environment]::GetEnvironmentVariables('Process')
$pathKeys = @($processEnv.Keys | Where-Object { $_ -ieq 'Path' })
if ($pathKeys.Count -gt 1) {
    $seen = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
    $paths = @($env:Path) + @($pathKeys | ForEach-Object { $processEnv[$_] })
    $mergedPath = ($paths -split ';' | Where-Object { $_ -and $seen.Add($_) }) -join ';'
    if (-not $mergedPath) { throw "The process PATH is empty." }
    foreach ($key in $pathKeys) {
        [Environment]::SetEnvironmentVariable($key, $null, 'Process')
    }
    [Environment]::SetEnvironmentVariable('Path', $mergedPath, 'Process')
}

$Root = $PSScriptRoot
$LogDir = Join-Path $Root ".logs"
$PidFile = Join-Path $Root ".pids.json"

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Test-PortListening {
    param([int]$Port)
    $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($conn) { return $true }
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $async = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
        $ok = $async.AsyncWaitHandle.WaitOne(200, $false)
        if ($ok -and $tcp.Connected) {
            $tcp.Close()
            return $true
        }
        $tcp.Close()
    } catch {
        # not listening
    }
    return $false
}

function Wait-HttpOk {
    param(
        [string]$Url,
        [int]$TimeoutSeconds = 15
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -Method Get -UseBasicParsing -TimeoutSec 2 -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 400) {
                return $true
            }
        } catch {
            Start-Sleep -Milliseconds 350
        }
    }
    return $false
}

$pids = @{}
if (Test-Path $PidFile) {
    try {
        $existing = Get-Content $PidFile -Raw | ConvertFrom-Json
        foreach ($prop in $existing.PSObject.Properties) {
            $pids[$prop.Name] = $prop.Value
        }
    } catch {
        $pids = @{}
    }
}

# 1. SWI-Prolog Rule Engine (Port 8080)
$swiplCmd = Get-Command swipl -ErrorAction SilentlyContinue
$swiplPath = if ($swiplCmd) { $swiplCmd.Source } else { $null }
if (-not $swiplCmd) {
    $scoopSwipl = Join-Path $env:USERPROFILE "scoop\shims\swipl.exe"
    if (Test-Path $scoopSwipl) {
        $swiplPath = $scoopSwipl
    }
}
if (-not $swiplPath) {
    throw "SWI-Prolog ('swipl') was not found on PATH. Please install SWI-Prolog first."
}

if (Test-PortListening -Port 8080) {
    Write-Host "[SKIP] SWI-Prolog already listening on port 8080." -ForegroundColor Yellow
} else {
    Write-Host "[START] Starting SWI-Prolog Rule Engine (port 8080)..."
    $prologProc = Start-Process -FilePath $swiplPath `
        -ArgumentList "prolog-engine/server.pl" `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir "prolog.out.log") `
        -RedirectStandardError (Join-Path $LogDir "prolog.err.log") `
        -PassThru
    $pids["prolog"] = $prologProc.Id
}

# 2. Python FastAPI Backend (Port 8000)
$venvPython = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $venvPython) {
    $pythonExe = $venvPython
} else {
    $pyCmd = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pyCmd) {
        throw "Python was not found. Create .venv or install Python 3.11+."
    }
    $pythonExe = $pyCmd.Source
}

if (Test-PortListening -Port 8000) {
    Write-Host "[SKIP] Python FastAPI already listening on port 8000." -ForegroundColor Yellow
} else {
    Write-Host "[START] Starting Python FastAPI Backend (port 8000)..."
    $fastapiProc = Start-Process -FilePath $pythonExe `
        -ArgumentList "-m", "uvicorn", "main:app", "--app-dir", "python-backend", "--port", "8000" `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir "fastapi.out.log") `
        -RedirectStandardError (Join-Path $LogDir "fastapi.err.log") `
        -PassThru
    $pids["fastapi"] = $fastapiProc.Id
}

# 3. Node-RED Dashboard 2.0 (Port 1880)
$localNodeRedDir = Join-Path $Root ".node-red"
$localNodeRed = Join-Path $localNodeRedDir "node_modules\node-red\red.js"
$nodeRedPath = $null
$nrCmd = Get-Command node-red.cmd -ErrorAction SilentlyContinue
if (-not $nrCmd) { $nrCmd = Get-Command node-red -ErrorAction SilentlyContinue }
if (Test-Path -LiteralPath $localNodeRed) {
    $nodeRedPath = $localNodeRed
} elseif ($nrCmd) {
    $nodeRedPath = $nrCmd.Source
} else {
    $npmNr = Join-Path $env:APPDATA "npm\node-red.cmd"
    if (Test-Path $npmNr) { $nodeRedPath = $npmNr }
}

$nodeRedActive = $false
if (-not $nodeRedPath) {
    Write-Host "[WARN] Node-RED is missing. Run npm.cmd install --prefix .\.node-red node-red@4 @flowfuse/node-red-dashboard@1" -ForegroundColor Yellow
} elseif (Test-PortListening -Port 1880) {
    Write-Host "[SKIP] Node-RED already listening on port 1880." -ForegroundColor Yellow
    $nodeRedActive = $true
} else {
    $flowsFile = Join-Path $Root "node-red\flows.json"
    if ($nodeRedPath -eq $localNodeRed) {
        $nrExe = (Get-Command node.exe -ErrorAction Stop).Source
        $nrArgs = '"{0}" --userDir "{1}" "{2}"' -f $localNodeRed, $localNodeRedDir, $flowsFile
    } else {
        $nrExe = "cmd.exe"
        $nrArgs = '/d /c ""{0}" "{1}""' -f $nodeRedPath, $flowsFile
    }
    Write-Host "[START] Starting Node-RED (port 1880) with node-red\flows.json..."
    $nrProc = Start-Process -FilePath $nrExe `
        -ArgumentList $nrArgs `
        -WorkingDirectory $Root `
        -WindowStyle Hidden `
        -RedirectStandardOutput (Join-Path $LogDir "nodered.out.log") `
        -RedirectStandardError (Join-Path $LogDir "nodered.err.log") `
        -PassThru
    $pids["nodered"] = $nrProc.Id
    $nodeRedActive = $true
}

$pids | ConvertTo-Json | Set-Content -Path $PidFile -Encoding UTF8

# Wait for HTTP readiness
$prologReady = Wait-HttpOk -Url "http://127.0.0.1:8080/health" -TimeoutSeconds 15
$fastapiReady = Wait-HttpOk -Url "http://127.0.0.1:8000/health" -TimeoutSeconds 15
$nodeRedReady = $false
if ($nodeRedActive) {
    $nodeRedReady = Wait-HttpOk -Url "http://127.0.0.1:1880" -TimeoutSeconds 20
}

if (-not $prologReady) {
    Write-Host "[ERROR] SWI-Prolog did not become ready on port 8080. Check .logs\prolog.err.log" -ForegroundColor Red
}
if (-not $fastapiReady) {
    Write-Host "[ERROR] FastAPI did not become ready on port 8000. Check .logs\fastapi.err.log" -ForegroundColor Red
}

if ($Seed -and $prologReady) {
    Write-Host "[SEED] Seeding demo data into SQLite..."
    & $pythonExe (Join-Path $Root "python-backend\seed.py")
}

Write-Host ""
Write-Host "=== Food Redistribution & Expiry Rule Engine ===" -ForegroundColor Green
Write-Host ("SWI-Prolog (8080) : {0} -> http://localhost:8080/health" -f $(if ($prologReady) { "RUNNING" } else { "FAILED" }))
Write-Host ("FastAPI    (8000) : {0} -> http://localhost:8000/docs" -f $(if ($fastapiReady) { "RUNNING" } else { "FAILED" }))
if ($nodeRedPath) {
    Write-Host ("Node-RED   (1880) : {0} -> http://localhost:1880/dashboard" -f $(if ($nodeRedReady) { "RUNNING" } else { "STARTING/CHECK LOG" }))
} else {
    Write-Host "Node-RED   (1880) : NOT INSTALLED" -ForegroundColor Yellow
}
Write-Host "Logs folder       : .logs\"
Write-Host "Stop everything   : .\stop.ps1"
Write-Host ""
