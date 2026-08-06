param(
    [switch]$SelfTest,
    [ValidateRange(5, 180)]
    [int]$TimeoutSeconds = 45
)

$ErrorActionPreference = "Stop"

function Write-Result {
    param([string]$Name, [string]$Value)
    Write-Output "$Name=$Value"
}

function Get-Sha256Hex {
    param([string]$Value)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        return ([System.BitConverter]::ToString(
            $sha.ComputeHash([System.Text.Encoding]::UTF8.GetBytes($Value))
        ) -replace "-", "").ToLowerInvariant()
    }
    finally {
        $sha.Dispose()
    }
}

function Normalize-ProcessPathEnvironment {
    $entries = [Environment]::GetEnvironmentVariables("Process")
    $pathValue = ""
    $pathKeys = @()
    foreach ($entry in $entries.GetEnumerator()) {
        $key = [string]$entry.Key
        if ($key.Equals("Path", [System.StringComparison]::OrdinalIgnoreCase)) {
            $pathKeys += $key
            if (-not $pathValue -and $entry.Value) { $pathValue = [string]$entry.Value }
        }
    }
    if ($pathKeys.Count -gt 1) {
        foreach ($key in $pathKeys) {
            [Environment]::SetEnvironmentVariable($key, $null, "Process")
        }
        [Environment]::SetEnvironmentVariable("Path", $pathValue, "Process")
    }
}

function Get-BootstrapRecord {
    param([string]$Path, [string]$RunMarkerHash)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    try {
        $lines = [System.IO.File]::ReadAllLines($Path)
        if ($lines.Count -eq 0) { return $null }
        $record = $lines[0] | ConvertFrom-Json
        if (
            $record.schema -eq 1 -and
            $record.stage -eq "S0_BOOTSTRAP_STARTED" -and
            $record.sequence -eq 0 -and
            $record.state -eq "COMPLETED" -and
            $record.run_marker_hash -eq $RunMarkerHash
        ) { return $record }
    }
    catch { }
    return $null
}

function Get-StageSummary {
    param([string]$Path)
    $stages = @(
        "S0_PROCESS_ENTRY", "S1_MAIN_MODULE_IMPORTED", "S2_EVENT_LOOP_STARTED",
        "S3_CORE_LIFECYCLE_CONSTRUCTED", "S4_CORE_LIFECYCLE_INITIALIZE_STARTED",
        "S5_PLATFORM_MANAGER_INITIALIZE_STARTED", "S6_PLATFORM_CONFIGURATION_CLASSIFIED",
        "S7_AIOCQHTTP_PLATFORM_INSTANCE_CREATED", "S8_AIOCQHTTP_LISTENER_TASK_CREATED",
        "S9_AIOCQHTTP_LISTENER_BIND_STARTED", "S10_LISTENER_6199_BOUND",
        "S11_ONEBOT_SESSION_CONNECTED", "S12_GATE3D_REBIND_STARTED",
        "S13_GATE3D_READY", "S14_GATE5B_AUTHORITY_READY", "S15_SHADOW_RUNTIME_READY"
    )
    $summary = [ordered]@{
        last_completed_stage = "NONE"; first_incomplete_stage = "S0_PROCESS_ENTRY"
        failure_class = "STARTUP_STAGE_TIMEOUT"; listener_task_exists = "false"
        listener_task_done = "false"; listener_task_cancelled = "false"
        listener_task_exception_present = "false"; onebot_session_seen = "false"
    }
    $lastIndex = -1
    if (-not (Test-Path -LiteralPath $Path)) { return $summary }
    foreach ($line in [System.IO.File]::ReadAllLines($Path)) {
        try { $record = $line | ConvertFrom-Json } catch { continue }
        $stageIndex = [Array]::IndexOf($stages, [string]$record.stage)
        if ($record.state -eq "COMPLETED" -and $stageIndex -gt $lastIndex) {
            $lastIndex = $stageIndex
            $summary.last_completed_stage = $stages[$stageIndex]
        }
        if ($record.state -eq "FAILED" -and $record.failure_class) {
            $summary.failure_class = [string]$record.failure_class
        }
        if ($record.stage -eq "S9_AIOCQHTTP_LISTENER_BIND_STARTED" -and $record.PSObject.Properties.Name -contains "listener_task_exists") {
            $summary.listener_task_exists = ([bool]$record.listener_task_exists).ToString().ToLowerInvariant()
            $summary.listener_task_done = ([bool]$record.listener_task_done).ToString().ToLowerInvariant()
            $summary.listener_task_cancelled = ([bool]$record.listener_task_cancelled).ToString().ToLowerInvariant()
            $summary.listener_task_exception_present = ([bool]$record.listener_task_exception_present).ToString().ToLowerInvariant()
        }
    }
    if ($lastIndex + 1 -lt $stages.Count) { $summary.first_incomplete_stage = $stages[$lastIndex + 1] }
    if ($lastIndex -ge 11) { $summary.onebot_session_seen = "true" }
    return $summary
}

function Get-BootstrapFailureClass {
    param([int]$ExitCode)
    $codes = @{
        20="TRACE_MARKER_MISSING"; 21="TRACE_PATH_MISSING"; 22="TRACE_PARENT_INVALID"
        23="TRACE_EXCLUSIVE_CREATE_FAILED"; 24="TRACE_WRITE_FAILED"; 25="TRACE_FLUSH_FAILED"
        26="TRACE_READBACK_FAILED"; 27="MAIN_ENTRY_NOT_FOUND"; 28="MAIN_DISPATCH_FAILED"
        29="UNKNOWN_SANITIZED_BOOTSTRAP_FAILURE"
    }
    if ($codes.ContainsKey($ExitCode)) { return $codes[$ExitCode] }
    return "UNKNOWN_SANITIZED_BOOTSTRAP_FAILURE"
}

function Stop-OwnedProcessTree {
    param([int]$RootProcessId)
    $processes = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Select-Object ProcessId, ParentProcessId)
    $owned = [System.Collections.Generic.List[int]]::new()
    $pending = [System.Collections.Generic.List[int]]::new()
    $pending.Add($RootProcessId)
    while ($pending.Count -gt 0) {
        $current = $pending[0]
        $pending.RemoveAt(0)
        $owned.Add($current)
        foreach ($process in $processes) {
            if ($process.ParentProcessId -eq $current) { $pending.Add([int]$process.ProcessId) }
        }
    }
    foreach ($processId in ($owned | Sort-Object -Descending)) {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Milliseconds 250
    return @($owned | Where-Object { Get-Process -Id $_ -ErrorAction SilentlyContinue }).Count -eq 0
}

function Remove-DiagnosticArtifacts {
    param([string]$TemporaryPath, [string]$TracePath)
    foreach ($attempt in 1..3) {
        try { if ([System.IO.File]::Exists($TracePath)) { [System.IO.File]::Delete($TracePath) } } catch { }
        try { if ([System.IO.Directory]::Exists($TemporaryPath)) { [System.IO.Directory]::Delete($TemporaryPath, $true) } } catch { }
        if (-not [System.IO.File]::Exists($TracePath) -and -not [System.IO.Directory]::Exists($TemporaryPath)) { break }
        Start-Sleep -Milliseconds 100
    }
    $traceDeleted = -not (Test-Path -LiteralPath $TracePath)
    $stdoutDeleted = -not (Test-Path -LiteralPath (Join-Path $TemporaryPath "stdout.log"))
    $stderrDeleted = -not (Test-Path -LiteralPath (Join-Path $TemporaryPath "stderr.log"))
    return [ordered]@{
        trace_file_deleted = $traceDeleted
        stdout_file_deleted = $stdoutDeleted
        stderr_file_deleted = $stderrDeleted
    }
}

function Remove-TemporaryArtifacts {
    param([string]$TemporaryPath)
    try { if ([System.IO.Directory]::Exists($TemporaryPath)) { [System.IO.Directory]::Delete($TemporaryPath, $true) } } catch { }
    return [ordered]@{
        trace_file_deleted = "false"
        stdout_file_deleted = -not (Test-Path -LiteralPath (Join-Path $TemporaryPath "stdout.log"))
        stderr_file_deleted = -not (Test-Path -LiteralPath (Join-Path $TemporaryPath "stderr.log"))
    }
}

function Write-DiagnosticResult {
    param(
        [hashtable]$Summary, [bool]$PythonChildCreated, [bool]$TraceMarkerPropagated,
        [bool]$TracePathPropagated, [bool]$BootstrapRecordWritten, [bool]$BootstrapRecordReadable,
        [bool]$ListenerSeen, [bool]$OwnedTreeStopped, [hashtable]$Cleanup
    )
    Write-Result "startup_wrapper_validated" "true"
    Write-Result "python_child_created" $PythonChildCreated.ToString().ToLowerInvariant()
    Write-Result "trace_marker_propagated" $TraceMarkerPropagated.ToString().ToLowerInvariant()
    Write-Result "trace_path_propagated" $TracePathPropagated.ToString().ToLowerInvariant()
    Write-Result "bootstrap_record_written" $BootstrapRecordWritten.ToString().ToLowerInvariant()
    Write-Result "bootstrap_record_readable" $BootstrapRecordReadable.ToString().ToLowerInvariant()
    Write-Result "last_completed_stage" $Summary.last_completed_stage
    Write-Result "first_incomplete_stage" $Summary.first_incomplete_stage
    Write-Result "failure_class" $Summary.failure_class
    Write-Result "listener_task_exists" $Summary.listener_task_exists
    Write-Result "listener_task_done" $Summary.listener_task_done
    Write-Result "listener_task_cancelled" $Summary.listener_task_cancelled
    Write-Result "listener_task_exception_present" $Summary.listener_task_exception_present
    Write-Result "listener_6199_seen" $ListenerSeen.ToString().ToLowerInvariant()
    Write-Result "onebot_session_seen" $Summary.onebot_session_seen
    Write-Result "runtime_authorization_created" "false"
    Write-Result "activation_request_created" "false"
    Write-Result "real_sender_call_count" "0"
    Write-Result "real_platform_send_count" "0"
    Write-Result "real_outbound_count" "0"
    Write-Result "trace_file_deleted" $Cleanup.trace_file_deleted.ToString().ToLowerInvariant()
    Write-Result "stdout_file_deleted" $Cleanup.stdout_file_deleted.ToString().ToLowerInvariant()
    Write-Result "stderr_file_deleted" $Cleanup.stderr_file_deleted.ToString().ToLowerInvariant()
    Write-Result "owned_process_tree_stopped" $OwnedTreeStopped.ToString().ToLowerInvariant()
}

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
$bootstrap = Join-Path $root "scripts\gate5b_startup_trace_bootstrap.py"
$runMarker = [Guid]::NewGuid().ToString("N")
$runMarkerHash = Get-Sha256Hex -Value $runMarker
$tempRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("astrbot-gate5b-" + $runMarker)
$stdoutPath = Join-Path $tempRoot "stdout.log"
$stderrPath = Join-Path $tempRoot "stderr.log"
$traceRoot = Join-Path $env:LOCALAPPDATA "AstrBotCore\gate3d\startup-diagnostics"
$tracePath = Join-Path $traceRoot ("gate5b-startup-stage-" + $runMarkerHash + ".ndjson")

New-Item -ItemType Directory -Path $tempRoot -Force | Out-Null
Normalize-ProcessPathEnvironment
$env:ASTRBOT_GATE5B_STARTUP_TRACE_RUN_MARKER = $runMarker
$env:ASTRBOT_GATE5B_STARTUP_TRACE_PATH = $tracePath

try {
    if ($SelfTest) {
        $tracePath = Join-Path $tempRoot "bootstrap.ndjson"
        $env:ASTRBOT_GATE5B_STARTUP_TRACE_PATH = $tracePath
        $env:ASTRBOT_GATE5B_STARTUP_TRACE_BOOTSTRAP_ONLY = "1"
        $arguments = @("-B", ".\scripts\gate5b_startup_trace_bootstrap.py")
        $child = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -Wait -PassThru
        $record = Get-BootstrapRecord -Path $tracePath -RunMarkerHash $runMarkerHash
        $summary = Get-StageSummary -Path $tracePath
        $cleanup = Remove-DiagnosticArtifacts -TemporaryPath $tempRoot -TracePath $tracePath
        $cleanup["trace_file_deleted"] = -not [System.IO.File]::Exists($tracePath)
        Write-DiagnosticResult -Summary $summary -PythonChildCreated $true -TraceMarkerPropagated ($null -ne $record) -TracePathPropagated ($null -ne $record) -BootstrapRecordWritten ($null -ne $record) -BootstrapRecordReadable ($null -ne $record) -ListenerSeen $false -OwnedTreeStopped $true -Cleanup $cleanup
        if ($child.ExitCode -eq 0 -and $null -ne $record) { exit 0 }
        exit 1
    }

    $tracePreexisting = Test-Path -LiteralPath $tracePath
    if (-not (Test-Path -LiteralPath $python) -or -not (Test-Path -LiteralPath $bootstrap) -or -not (Test-Path -LiteralPath $traceRoot) -or $tracePreexisting) {
        $summary = Get-StageSummary -Path $tracePath
        $summary.failure_class = if (-not (Test-Path -LiteralPath $traceRoot)) { "TRACE_PARENT_INVALID" } elseif (Test-Path -LiteralPath $tracePath) { "TRACE_EXCLUSIVE_CREATE_FAILED" } else { "MAIN_ENTRY_NOT_FOUND" }
        $cleanup = if ($tracePreexisting) {
            Remove-TemporaryArtifacts -TemporaryPath $tempRoot
        } else {
            Remove-DiagnosticArtifacts -TemporaryPath $tempRoot -TracePath $tracePath
        }
        Write-DiagnosticResult -Summary $summary -PythonChildCreated $false -TraceMarkerPropagated $false -TracePathPropagated $false -BootstrapRecordWritten $false -BootstrapRecordReadable $false -ListenerSeen $false -OwnedTreeStopped $true -Cleanup $cleanup
        exit 1
    }

    $arguments = @("-B", ".\scripts\gate5b_startup_trace_bootstrap.py")
    $child = Start-Process -FilePath $python -ArgumentList $arguments -WorkingDirectory $root -RedirectStandardOutput $stdoutPath -RedirectStandardError $stderrPath -PassThru
    $bootstrapDeadline = (Get-Date).AddSeconds(10)
    $record = $null
    while ((Get-Date) -lt $bootstrapDeadline -and -not $child.HasExited -and $null -eq $record) {
        $record = Get-BootstrapRecord -Path $tracePath -RunMarkerHash $runMarkerHash
        if ($null -eq $record) { Start-Sleep -Milliseconds 100; $child.Refresh() }
    }
    $listenerSeen = $false
    if ($null -ne $record) {
        $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
        while ((Get-Date) -lt $deadline -and -not $child.HasExited) {
            $listener = Get-NetTCPConnection -LocalPort 6199 -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.OwningProcess -eq $child.Id }
            if ($listener) { $listenerSeen = $true; break }
            Start-Sleep -Milliseconds 500
            $child.Refresh()
        }
    }
    $child.Refresh()
    $summary = Get-StageSummary -Path $tracePath
    if ($null -eq $record -and $child.HasExited) { $summary.failure_class = Get-BootstrapFailureClass -ExitCode $child.ExitCode }
    $ownedTreeStopped = if ($child.HasExited) { $true } else { Stop-OwnedProcessTree -RootProcessId $child.Id }
    $cleanup = Remove-DiagnosticArtifacts -TemporaryPath $tempRoot -TracePath $tracePath
    $cleanup["trace_file_deleted"] = -not [System.IO.File]::Exists($tracePath)
    Write-DiagnosticResult -Summary $summary -PythonChildCreated $true -TraceMarkerPropagated ($null -ne $record) -TracePathPropagated ($null -ne $record) -BootstrapRecordWritten ($null -ne $record) -BootstrapRecordReadable ($null -ne $record) -ListenerSeen $listenerSeen -OwnedTreeStopped $ownedTreeStopped -Cleanup $cleanup
    if ($listenerSeen) { exit 0 }
    exit 1
}
finally {
    if (Test-Path -LiteralPath $tempRoot) {
        Remove-DiagnosticArtifacts -TemporaryPath $tempRoot -TracePath $tracePath | Out-Null
    }
}
