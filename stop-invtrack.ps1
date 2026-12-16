#Requires -Version 5.1
<#
.SYNOPSIS
  Stop InvTrack started by start-invtrack.ps1 (backend and web app).

.DESCRIPTION
  Stops only the processes start-invtrack.ps1 recorded, and only if they are still the same
  processes (same id and start time). Other programs, including ones using ports 8000 / 5173,
  are never touched. Data is not affected: it is stored in Supabase.
#>
$ErrorActionPreference = 'Stop'
$stateFile = Join-Path $env:LOCALAPPDATA 'InvTrack\run\processes.json'

if (-not (Test-Path $stateFile)) {
    Write-Host "InvTrack is not running (nothing was started by start-invtrack)."
    exit 0
}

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

$state = Get-Content $stateFile -Raw | ConvertFrom-Json
foreach ($name in @('web', 'api')) {
    $entry = $state.$name
    $label = @{ web = 'web app'; api = 'backend' }[$name]
    if (-not $entry) { continue }
    $p = Get-Process -Id $entry.pid -ErrorAction SilentlyContinue
    if (-not $p) {
        Write-Host "  ${label}: already stopped"
    } elseif (-not (Test-SameStart $p $entry)) {
        Write-Host "  ${label}: already stopped (process id now belongs to another program; not touched)"
    } else {
        & taskkill.exe /PID $p.Id /T /F 2>&1 | Out-Null
        Write-Host "  ${label}: stopped"
    }
}
Remove-Item $stateFile -Force
Write-Host "InvTrack stopped."
exit 0
