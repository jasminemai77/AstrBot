param(
    [Parameter(Mandatory = $true)]
    [int]$ProcessId,
    [Parameter(Mandatory = $true)]
    [int]$ExpectedSupervisorProcessId,
    [switch]$Force
)

$ErrorActionPreference = "Stop"
$Root = $PSScriptRoot
$ProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $ProcessId"
if (-not $ProcessInfo) {
    $PythonPath = Join-Path $Root ".venv\Scripts\python.exe"
    if (-not (Test-Path $PythonPath)) {
        throw "AstrBot process was not found and cleanup cannot be verified."
    }
    & $PythonPath -c "import sys; from astrbot.core.operations.shadow_events import invalidate_stopped_runtime_transients; assert invalidate_stopped_runtime_transients(int(sys.argv[1]))" $ProcessId
    if ($LASTEXITCODE -ne 0) {
        throw "Stopped runtime transient cleanup could not be verified."
    }
    Write-Host "Owned AstrBot runtime was already stopped; command_line_exposed=false"
    exit 0
}

# Read the command line only for ownership verification. Never print it because
# local launch arguments can include private configuration values.
$CommandLine = [string]$ProcessInfo.CommandLine
$MainAndSupervisorMatch = $false
if (
    ([string]$ProcessInfo.Name).ToLowerInvariant() -match "^(python|python\.exe)$" -and
    $CommandLine.IndexOf("main.py", [System.StringComparison]::OrdinalIgnoreCase) -ge 0
) {
    $CurrentPid = $ProcessId
    for ($Depth = 0; $Depth -lt 12; $Depth++) {
        if ($CurrentPid -eq $ExpectedSupervisorProcessId) {
            $MainAndSupervisorMatch = $true
            break
        }
        $Current = Get-CimInstance Win32_Process -Filter "ProcessId = $CurrentPid" -ErrorAction SilentlyContinue
        if (-not $Current -or -not $Current.ParentProcessId) {
            break
        }
        $CurrentPid = [int]$Current.ParentProcessId
    }
}
if (-not $MainAndSupervisorMatch) {
    throw "Refusing to stop a process not bound to this AstrBot repository."
}

$Process = Get-Process -Id $ProcessId -ErrorAction Stop
$Graceful = $Process.CloseMainWindow()
$ForcedStop = $false
if ($Graceful) {
    [void]$Process.WaitForExit(10000)
}
if (-not $Process.HasExited -and -not $Force) {
    throw "Graceful shutdown did not complete; explicit -Force is required."
}
if (-not $Process.HasExited) {
    Stop-Process -Id $ProcessId -Force -ErrorAction Stop
    [void]$Process.WaitForExit(10000)
    $ForcedStop = $true
}

if (-not $Process.HasExited) {
    throw "Owned AstrBot process did not exit."
}

$PythonPath = Join-Path $Root ".venv\Scripts\python.exe"
if (Test-Path $PythonPath) {
    $Event = if ($ForcedStop) { "RUNTIME_FORCED_STOP" } else { "RUNTIME_STOPPED" }
    & $PythonPath -c "import sys; from astrbot.core.operations.shadow_events import invalidate_stopped_runtime_transients, record_persistent_shadow_event; assert invalidate_stopped_runtime_transients(int(sys.argv[1])); record_persistent_shadow_event('PLATFORM_DISCONNECTED', 'stop-script'); record_persistent_shadow_event('READY_MANIFEST_REVOKED', 'stop-script'); record_persistent_shadow_event(sys.argv[2], 'stop-script')" $ProcessId $Event
    if ($LASTEXITCODE -ne 0) {
        throw "Forced-stop evidence persistence failed."
    }
}

Write-Host "Owned AstrBot runtime stopped; command_line_exposed=false"
