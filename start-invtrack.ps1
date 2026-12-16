#Requires -Version 5.1
<#
.SYNOPSIS
  Start InvTrack on this computer, without Docker:
    - FastAPI backend   http://127.0.0.1:8000  (database and photos: Supabase, from backend\.env)
    - Web app (Vite)    http://localhost:5173  (forwards /api to the backend)

.DESCRIPTION
  Both run in the background. Their process ids are saved so that stop-invtrack.ps1 stops
  exactly these processes and nothing else. Startup is reported as successful only after the
  backend says it is ready (database reachable) and the web app answers.

  Never runs database migrations and never changes data.

.PARAMETER NoBrowser
  Do not open the web app in the browser after starting.
#>
param([switch]$NoBrowser)

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$runDir = Join-Path $env:LOCALAPPDATA 'InvTrack\run'
$stateFile = Join-Path $runDir 'processes.json'
$apiPort = 8000
$webPort = 5173

function Write-Step([string]$text) { Write-Host "  $text" }
function Fail([string]$text) { Write-Host ""; Write-Host "FAILED: $text" -ForegroundColor Red; exit 1 }

function Test-SameStart($proc, $entry) {
    # True if $proc is still the process that was recorded (same start time, to the millisecond).
    $saved = $entry.started
    if (-not ($saved -is [datetime])) {
        $saved = [datetime]::Parse([string]$saved, [Globalization.CultureInfo]::InvariantCulture,
                                   [Globalization.DateTimeStyles]::RoundtripKind)
    }
    $delta = $proc.StartTime.ToUniversalTime() - $saved.ToUniversalTime()
    return [math]::Abs($delta.TotalMilliseconds) -lt 1
}

function Get-OwnProcess($entry) {
    # The process with this id, but only if it is still the one we started (same start time):
    # a process id can be reused by Windows for an unrelated program later.
    if (-not $entry) { return $null }
    $p = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
    if ($p -and (Test-SameStart $p $entry)) { return $p }
    return $null
}

function Stop-OwnTree($proc) {
    # Stops the process we started and its child processes (the Python launcher's interpreter,
    # Vite's helpers). Never touches anything else.
    if ($proc) { & taskkill.exe /PID $proc.Id /T /F 2>&1 | Out-Null }
}

function Test-PortListening([int]$port) {
    [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

function Wait-Url([string]$url, [int]$seconds, $proc, [scriptblock]$accept) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if ($proc.HasExited) { return 'exited' }
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5
            if (& $accept $r) { return 'ok' }
        } catch { }
        Start-Sleep -Milliseconds 700
    }
    return 'timeout'
}

function Show-LogTail([string]$path) {
    if (Test-Path $path) {
        Write-Host "--- last lines of $path"
        Get-Content $path -Tail 15 | ForEach-Object { Write-Host "    $_" }
    }
}

Write-Host "Starting InvTrack..."
New-Item -ItemType Directory -Force $runDir | Out-Null

# Already running (started by this script)?
if (Test-Path $stateFile) {
    $state = Get-Content $stateFile -Raw | ConvertFrom-Json
    $a = Get-OwnProcess $state.api
    $w = Get-OwnProcess $state.web
    if ($a -and $w) {
        Write-Host "InvTrack is already running: http://localhost:$webPort  (stop it with stop-invtrack)"
        exit 0
    }
    if ($a -or $w) {
        Fail "InvTrack is only partly running. Run stop-invtrack first, then start-invtrack again."
    }
    Remove-Item $stateFile -Force
}

# Prerequisites
$python = Join-Path $backend '.venv\Scripts\python.exe'
$vite = Join-Path $frontend 'node_modules\vite\bin\vite.js'
if (-not (Test-Path (Join-Path $backend '.env'))) { Fail "backend\.env is missing." }
if (-not (Test-Path $python)) { Fail "Backend environment missing. Run once: cd backend; python -m uv sync" }
if (-not (Test-Path $vite)) { Fail "Web app packages missing. Run once: cd frontend; npm ci" }
$nodeCmd = Get-Command node -ErrorAction SilentlyContinue
if (-not $nodeCmd) { Fail "Node.js is not installed or not on PATH." }

# Ports must be free: this script never stops another program to get them.
foreach ($port in @($apiPort, $webPort)) {
    if (Test-PortListening $port) {
        Fail ("Port $port is already used by another program (for example the old Docker app). " +
              "Close that program first; this script does not stop it.")
    }
}

$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$apiOut = Join-Path $runDir "api-$stamp.out.log"
$apiErr = Join-Path $runDir "api-$stamp.err.log"
$webOut = Join-Path $runDir "web-$stamp.out.log"
$webErr = Join-Path $runDir "web-$stamp.err.log"

# 1. Backend
Write-Step "backend: starting on http://127.0.0.1:$apiPort ..."
$api = Start-Process -FilePath $python -WorkingDirectory $backend -WindowStyle Hidden -PassThru `
    -ArgumentList @('-m', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', "$apiPort") `
    -RedirectStandardOutput $apiOut -RedirectStandardError $apiErr
$state = [ordered]@{
    api = [ordered]@{ pid = $api.Id; started = $api.StartTime.ToUniversalTime().ToString('o') }
    web = $null
}
$state | ConvertTo-Json | Set-Content -Path $stateFile -Encoding UTF8

$ready = Wait-Url "http://127.0.0.1:$apiPort/readyz" 90 $api {
    param($r) $r.StatusCode -eq 200 -and ($r.Content | ConvertFrom-Json).status -eq 'ready'
}
if ($ready -ne 'ok') {
    Show-LogTail $apiErr
    Stop-OwnTree $api
    Remove-Item $stateFile -Force -ErrorAction SilentlyContinue
    Fail "the backend did not become ready ($ready). Check the database connection in backend\.env."
}
Write-Step "backend: ready (database connected)"

# 2. Web app
Write-Step "web app: starting on http://localhost:$webPort ..."
$web = Start-Process -FilePath $nodeCmd.Source -WorkingDirectory $frontend -WindowStyle Hidden -PassThru `
    -ArgumentList @($vite, '--host', 'localhost', '--port', "$webPort", '--strictPort') `
    -RedirectStandardOutput $webOut -RedirectStandardError $webErr
$state.web = [ordered]@{ pid = $web.Id; started = $web.StartTime.ToUniversalTime().ToString('o') }
$state | ConvertTo-Json | Set-Content -Path $stateFile -Encoding UTF8

# The web app answers, and its /api forwarding reaches the backend.
$up = Wait-Url "http://localhost:$webPort/api/v1/health/ready" 60 $web {
    param($r) $r.StatusCode -eq 200 -and ($r.Content | ConvertFrom-Json).status -eq 'ready'
}
if ($up -ne 'ok') {
    Show-LogTail $webErr
    Show-LogTail $webOut
    Stop-OwnTree $web
    Stop-OwnTree $api
    Remove-Item $stateFile -Force -ErrorAction SilentlyContinue
    Fail "the web app did not start ($up)."
}
Write-Step "web app: ready (forwarding /api to the backend)"

Write-Host ""
Write-Host "InvTrack is running:  http://localhost:$webPort" -ForegroundColor Green
Write-Host "Stop it with:         stop-invtrack"
Write-Host "Logs:                 $runDir"
if (-not $NoBrowser) { Start-Process "http://localhost:$webPort" }
exit 0
