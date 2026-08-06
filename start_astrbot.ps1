param(
    [switch]$CheckOnly,
    [switch]$FullCheck,
    [switch]$RuntimeCheck,
    [switch]$BrowserCheck,
    [switch]$BrowserSmoke,
    [switch]$StartupSignals,
    [switch]$SearchSignals,
    [switch]$PostRestartCheck,
    [switch]$PostRestartSmokeCheck,
    [switch]$FailOnWarn,
    [switch]$StopExisting,
    [switch]$Gate3DPreflight,
    [switch]$Gate3DTestRun,
    [ValidateRange(15, 900)]
    [int]$StartupTimeoutSeconds = 180,
    [ValidateRange(15, 900)]
    [int]$OneBotTimeoutSeconds = 120,
    [ValidateRange(5, 300)]
    [int]$ReadyTimeoutSeconds = 45
)

$ErrorActionPreference = "Stop"

chcp 65001 | Out-Null
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$originalPath = $env:Path
$proxyUrl = "http://127.0.0.1:7897"
# PowerShell inherits environment variables from launchers that may differ only
# by case (for example npm_config_noproxy/NPM_CONFIG_NOPROXY).  Start-Process
# rejects that dictionary before the child script can normalize it, so collapse
# every duplicate key at the boundary first and retain the first value.
$environmentEntries = [Environment]::GetEnvironmentVariables().GetEnumerator()
$environmentGroups = $environmentEntries | Group-Object {
    $_.Key.ToString().ToLowerInvariant()
}
foreach ($environmentGroup in $environmentGroups | Where-Object Count -gt 1) {
    $firstEntry = $environmentGroup.Group | Select-Object -First 1
    $firstName = [string]$firstEntry.Key
    $firstValue = [string]$firstEntry.Value
    foreach ($duplicateEntry in $environmentGroup.Group) {
        [Environment]::SetEnvironmentVariable(
            [string]$duplicateEntry.Key,
            $null,
            [EnvironmentVariableTarget]::Process
        )
    }
    [Environment]::SetEnvironmentVariable(
        $firstName,
        $firstValue,
        [EnvironmentVariableTarget]::Process
    )
}
# Windows environment names are case-insensitive, but inherited process
# environments can contain both spellings. Normalize them before spawning
# uv/Python so PowerShell does not reject the child environment as duplicate.
$proxyEnvironmentNames = @(
    "ALL_PROXY", "all_proxy", "HTTP_PROXY", "http_proxy",
    "HTTPS_PROXY", "https_proxy", "FTP_PROXY", "ftp_proxy",
    "WS_PROXY", "ws_proxy", "WSS_PROXY", "wss_proxy",
    "NO_PROXY", "no_proxy",
    "PATH", "Path",
    "npm_config_proxy", "npm_config_http_proxy", "npm_config_https_proxy",
    "NPM_CONFIG_PROXY", "NPM_CONFIG_HTTP_PROXY", "NPM_CONFIG_HTTPS_PROXY"
)
foreach ($proxyEnvironmentName in $proxyEnvironmentNames) {
    Remove-Item ("Env:{0}" -f $proxyEnvironmentName) -ErrorAction SilentlyContinue
}
if ($originalPath) {
    $env:Path = $originalPath
}
$env:HTTP_PROXY = $proxyUrl
$env:HTTPS_PROXY = $proxyUrl
$env:QQTOOLS_BROWSER_PROXY = $proxyUrl
# Some Windows launchers provide an incomplete environment.  Python libraries
# such as ChromaDB and DashScope call Path.home() during import, so make the
# user-home variables explicit before starting AstrBot.
if (-not $env:USERPROFILE) {
    $env:USERPROFILE = [Environment]::GetFolderPath("UserProfile")
}
if (-not $env:HOMEDRIVE -and $env:USERPROFILE) {
    $env:HOMEDRIVE = [IO.Path]::GetPathRoot($env:USERPROFILE).TrimEnd("\\")
}
if (-not $env:HOMEPATH -and $env:USERPROFILE -and $env:HOMEDRIVE) {
    $env:HOMEPATH = $env:USERPROFILE.Substring($env:HOMEDRIVE.Length)
}
if (-not $env:HOME) {
    $env:HOME = $env:USERPROFILE
}
$WinGetLinks = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links"
if ((Test-Path $WinGetLinks) -and ($env:Path -notlike "*$WinGetLinks*")) {
    $env:Path = "$WinGetLinks;$env:Path"
}
$FfmpegLink = Join-Path $WinGetLinks "ffmpeg.exe"
if (Test-Path $FfmpegLink) {
    $FfmpegTarget = (Get-Item $FfmpegLink).Target | Select-Object -First 1
    if ($FfmpegTarget) {
        $FfmpegBin = Split-Path $FfmpegTarget -Parent
        if ($env:Path -notlike "*$FfmpegBin*") {
            $env:Path = "$FfmpegBin;$env:Path"
        }
    }
}

$Root = $PSScriptRoot
$UvPath = "C:\Users\mai\.local\bin\uv.exe"
$PythonPath = Join-Path $Root ".venv\Scripts\python.exe"
$env:UV_CACHE_DIR = Join-Path $Root "data\cache\uv"
$env:HF_HOME = Join-Path $Root "data\cache\huggingface"

function Invoke-CheckedCommand {
    param(
        [Parameter(Mandatory = $true)]
        [string]$FilePath,
        [string[]]$Arguments = @()
    )

    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath $($Arguments -join ' ')"
    }
}

function Test-TcpPortOpen {
    param(
        [Parameter(Mandatory = $true)]
        [string]$HostName,
        [Parameter(Mandatory = $true)]
        [int]$Port
    )

    $Client = [System.Net.Sockets.TcpClient]::new()
    try {
        $Connect = $Client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $Connect.AsyncWaitHandle.WaitOne(750)) {
            return $false
        }
        $Client.EndConnect($Connect)
        return $true
    }
    catch {
        return $false
    }
    finally {
        $Client.Close()
    }
}

function Get-ListeningPortOwner {
    param(
        [Parameter(Mandatory = $true)]
        [int]$Port
    )

    $Connection = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $Connection) {
        return $null
    }

    $Process = Get-Process -Id $Connection.OwningProcess -ErrorAction SilentlyContinue
    $ProcessName = ""
    if ($Process) {
        $ProcessName = $Process.ProcessName
    }

    [pscustomobject]@{
        Port = $Port
        ProcessId = [int]$Connection.OwningProcess
        ProcessName = $ProcessName
    }
}

function Get-PortOwnerLabel {
    param(
        [Parameter(Mandatory = $true)]
        [int]$Port
    )

    $Owner = Get-ListeningPortOwner -Port $Port
    if (-not $Owner) {
        return ""
    }
    if ($Owner.ProcessName) {
        return " (PID $($Owner.ProcessId), $($Owner.ProcessName))"
    }
    return " (PID $($Owner.ProcessId))"
}

function Get-ProcessChain {
    param(
        [Parameter(Mandatory = $true)]
        [int]$ProcessId
    )

    $Chain = @()
    $CurrentProcessId = $ProcessId
    for ($Depth = 0; $Depth -lt 8; $Depth++) {
        $ProcessInfo = Get-CimInstance Win32_Process -Filter "ProcessId = $CurrentProcessId" -ErrorAction SilentlyContinue
        if (-not $ProcessInfo) {
            break
        }
        $Chain += $ProcessInfo
        if (-not $ProcessInfo.ParentProcessId -or $ProcessInfo.ParentProcessId -eq $CurrentProcessId) {
            break
        }
        $CurrentProcessId = [int]$ProcessInfo.ParentProcessId
    }
    return $Chain
}

function Test-IsCurrentAstrBotProcess {
    param(
        [Parameter(Mandatory = $true)]
        [int]$ProcessId
    )

    $Chain = Get-ProcessChain -ProcessId $ProcessId
    foreach ($ProcessInfo in $Chain) {
        if (Test-ProcessCommandBelongsToCurrentAstrBot -ProcessInfo $ProcessInfo) {
            return $true
        }
    }
    return $false
}

function Test-ProcessCommandBelongsToCurrentAstrBot {
    param(
        [Parameter(Mandatory = $true)]
        [object]$ProcessInfo
    )

    $CommandLine = [string]$ProcessInfo.CommandLine
    return (
        $CommandLine.IndexOf($Root, [System.StringComparison]::OrdinalIgnoreCase) -ge 0 -and
        $CommandLine.IndexOf("main.py", [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    )
}

function Test-IsAstrBotRuntimeCommand {
    param(
        [Parameter(Mandatory = $true)]
        [object]$ProcessInfo
    )

    $Name = ([string]$ProcessInfo.Name).ToLowerInvariant()
    $CommandLine = [string]$ProcessInfo.CommandLine
    return (
        @("python.exe", "python", "uv.exe", "uv") -contains $Name -and
        $CommandLine.IndexOf("main.py", [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    )
}

function Get-AstrBotRuntimeProcesses {
    $AllProcesses = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue)
    $RuntimeByProcessId = @{}

    foreach ($ProcessInfo in $AllProcesses) {
        if (
            (Test-IsAstrBotRuntimeCommand -ProcessInfo $ProcessInfo) -and
            ([string]$ProcessInfo.CommandLine).IndexOf($Root, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
        ) {
            $RuntimeByProcessId[[int]$ProcessInfo.ProcessId] = $ProcessInfo
        }
    }

    $Changed = $true
    while ($Changed) {
        $Changed = $false
        foreach ($ProcessInfo in $AllProcesses) {
            $ProcessId = [int]$ProcessInfo.ProcessId
            if ($RuntimeByProcessId.ContainsKey($ProcessId)) {
                continue
            }
            if (-not (Test-IsAstrBotRuntimeCommand -ProcessInfo $ProcessInfo)) {
                continue
            }

            $ParentProcessId = [int]$ProcessInfo.ParentProcessId
            $IsParentOfRuntime = $false
            foreach ($RuntimeProcess in $RuntimeByProcessId.Values) {
                if ([int]$RuntimeProcess.ParentProcessId -eq $ProcessId) {
                    $IsParentOfRuntime = $true
                    break
                }
            }

            if ($RuntimeByProcessId.ContainsKey($ParentProcessId) -or $IsParentOfRuntime) {
                $RuntimeByProcessId[$ProcessId] = $ProcessInfo
                $Changed = $true
            }
        }
    }

    return @($RuntimeByProcessId.Values | Sort-Object ProcessId)
}

function Format-ProcessSummary {
    param(
        [Parameter(Mandatory = $true)]
        [object]$ProcessInfo
    )

    # Never print the raw command line here. It may contain tokens, URLs or
    # other private launcher arguments. Only emit safe ownership booleans.
    $CommandLine = [string]$ProcessInfo.CommandLine
    $RepoMatch = $CommandLine.IndexOf($Root, [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    $MainMatch = $CommandLine.IndexOf("main.py", [System.StringComparison]::OrdinalIgnoreCase) -ge 0
    return "PID $($ProcessInfo.ProcessId) ($($ProcessInfo.Name), PPID $($ProcessInfo.ParentProcessId), repo_match=$RepoMatch, main_py_match=$MainMatch, command_line_exposed=false)"
}

function Stop-ExistingAstrBotOwners {
    param(
        [Parameter(Mandatory = $true)]
        [object[]]$Owners
    )

    $ProcessIds = Get-AstrBotStopPlan -Owners $Owners
    foreach ($ProcessId in $ProcessIds) {
        Write-Host "Stopping old AstrBot process PID $ProcessId ..." -ForegroundColor Yellow
        Stop-Process -Id $ProcessId -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 2
}

function Get-AstrBotStopPlan {
    param(
        [Parameter(Mandatory = $true)]
        [object[]]$Owners
    )

    $RuntimeProcesses = @(Get-AstrBotRuntimeProcesses)
    $RuntimeProcessIds = @($RuntimeProcesses | ForEach-Object { [int]$_.ProcessId })

    $ProcessIds = @()
    foreach ($Owner in $Owners) {
        if (
            ($RuntimeProcessIds -notcontains [int]$Owner.ProcessId) -and
            (-not (Test-IsCurrentAstrBotProcess -ProcessId $Owner.ProcessId))
        ) {
            throw "Refusing to stop PID $($Owner.ProcessId); its process chain does not clearly belong to $Root."
        }

        if ($ProcessIds -notcontains $Owner.ProcessId) {
            $ProcessIds += $Owner.ProcessId
        }

        foreach ($ProcessInfo in (Get-ProcessChain -ProcessId $Owner.ProcessId)) {
            if (
                (Test-ProcessCommandBelongsToCurrentAstrBot -ProcessInfo $ProcessInfo) -and
                ($ProcessIds -notcontains [int]$ProcessInfo.ProcessId)
            ) {
                $ProcessIds += [int]$ProcessInfo.ProcessId
            }
        }
    }

    foreach ($RuntimeProcessId in $RuntimeProcessIds) {
        if ($ProcessIds -notcontains $RuntimeProcessId) {
            $ProcessIds += $RuntimeProcessId
        }
    }

    return $ProcessIds
}

function Assert-NoStaleAstrBotProcesses {
    $RuntimeProcesses = @(Get-AstrBotRuntimeProcesses)
    if ($RuntimeProcesses.Count -eq 0) {
        return
    }

    if ($StopExisting) {
        $Owners = @()
        foreach ($ProcessInfo in $RuntimeProcesses) {
            $Owners += [pscustomobject]@{
                Port = 0
                ProcessId = [int]$ProcessInfo.ProcessId
                ProcessName = [string]$ProcessInfo.Name
            }
        }
        Stop-ExistingAstrBotOwners -Owners $Owners
        Assert-NoStaleAstrBotProcesses
        return
    }

    Write-Host "AstrBot runtime processes already exist. They may be a running instance or a stale hung chain:" -ForegroundColor Yellow
    foreach ($ProcessInfo in $RuntimeProcesses) {
        Write-Host "  - $(Format-ProcessSummary -ProcessInfo $ProcessInfo)" -ForegroundColor Yellow
    }
    Write-Host "If this is the old stuck instance, run this script with -StopExisting to stop only the matching AstrBot process chain." -ForegroundColor Yellow
    Write-Host "Or run with -CheckOnly -RuntimeCheck to inspect without starting a second instance." -ForegroundColor Yellow
    exit 2
}

function Assert-StartupPortsFree {
    $ConfigPath = Join-Path $Root "data\cmd_config.json"
    if (-not (Test-Path $ConfigPath)) {
        return
    }

    $Config = Get-Content $ConfigPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $BusyPorts = @()
    $BusyOwners = @()

    if ($Config.dashboard -and $Config.dashboard.enable) {
        $DashboardPort = [int]$Config.dashboard.port
        if (Test-TcpPortOpen -HostName "127.0.0.1" -Port $DashboardPort) {
            $BusyPorts += "dashboard 127.0.0.1:$DashboardPort$(Get-PortOwnerLabel -Port $DashboardPort)"
            $Owner = Get-ListeningPortOwner -Port $DashboardPort
            if ($Owner) {
                $BusyOwners += $Owner
            }
        }
    }

    foreach ($Platform in @($Config.platform)) {
        if ($Platform.type -eq "aiocqhttp" -and $Platform.enable) {
            $WsPort = [int]$Platform.ws_reverse_port
            if (Test-TcpPortOpen -HostName "127.0.0.1" -Port $WsPort) {
                $BusyPorts += "OneBot reverse WebSocket 127.0.0.1:$WsPort$(Get-PortOwnerLabel -Port $WsPort)"
                $Owner = Get-ListeningPortOwner -Port $WsPort
                if ($Owner) {
                    $BusyOwners += $Owner
                }
            }
        }
    }

    if ($BusyPorts.Count -gt 0) {
        if ($StopExisting) {
            if ($BusyOwners.Count -eq 0) {
                throw "Ports are busy, but no owning process could be identified."
            }
            Stop-ExistingAstrBotOwners -Owners $BusyOwners
            Assert-StartupPortsFree
            return
        }

        Write-Host "AstrBot already appears to be running or its ports are occupied:" -ForegroundColor Yellow
        foreach ($BusyPort in $BusyPorts) {
            Write-Host "  - $BusyPort" -ForegroundColor Yellow
        }
        if ($BusyOwners.Count -gt 0) {
            try {
                $StopPlan = Get-AstrBotStopPlan -Owners $BusyOwners
                if ($StopPlan.Count -gt 0) {
                    Write-Host "If you run with -StopExisting, these current AstrBot PIDs will be stopped:" -ForegroundColor Yellow
                    foreach ($ProcessId in $StopPlan) {
                        $Process = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
                        $ProcessName = if ($Process) { $Process.ProcessName } else { "unknown" }
                        Write-Host "  - PID $ProcessId ($ProcessName)" -ForegroundColor Yellow
                    }
                }
            }
            catch {
                Write-Host "Could not build a safe -StopExisting stop plan: $($_.Exception.Message)" -ForegroundColor Yellow
            }
        }
        Write-Host "To stop a listed PID manually, use: Stop-Process -Id <PID>" -ForegroundColor Yellow
        Write-Host "Or run this script with -StopExisting to stop a matching old AstrBot process safely." -ForegroundColor Yellow
        Write-Host "Stop the old process first, or run this script with -CheckOnly -RuntimeCheck to inspect it." -ForegroundColor Yellow
        exit 2
    }
}

if (-not (Test-Path (Join-Path $Root "main.py"))) {
    throw "main.py was not found. Please put this script in the AstrBotCore root directory."
}

if (-not (Test-Path $UvPath)) {
    $UvCommand = Get-Command "uv.exe" -ErrorAction SilentlyContinue
    if (-not $UvCommand) {
        throw "uv.exe not found. Please install uv or update `$UvPath in this script."
    }
    $UvPath = $UvCommand.Source
}

if (-not (Test-Path $PythonPath)) {
    Write-Host ".venv python was not found. Falling back to uv run python for config guard."
    $ConfigGuardCommand = $UvPath
    $ConfigGuardArgs = @("run", "python", ".\scripts\ensure_runtime_config.py")
    $HealthCheckCommand = $UvPath
    $HealthCheckArgs = @("run", "python", ".\scripts\diagnose_runtime_health.py")
    $RuntimeCommand = $UvPath
    $RuntimeArgs = @("run", "main.py")
}
else {
    $ConfigGuardCommand = $PythonPath
    $ConfigGuardArgs = @(".\scripts\ensure_runtime_config.py")
    $HealthCheckCommand = $PythonPath
    $HealthCheckArgs = @(".\scripts\diagnose_runtime_health.py")
    # The virtualenv already contains the project runtime. Avoid `uv run`
    # rebuilding/reinstalling the package on every launch, which can make a
    # healthy startup look hung to a desktop launcher.
    $RuntimeCommand = $PythonPath
    $RuntimeArgs = @(".\main.py")
}

Write-Host "AstrBot root: $Root"
Write-Host "uv path: $UvPath"
Write-Host "config guard: $ConfigGuardCommand"

Set-Location $Root

if ($FullCheck) {
    $CheckOnly = $true
    $RuntimeCheck = $true
    $BrowserCheck = $true
    $StartupSignals = $true
}

if ($PostRestartCheck) {
    $CheckOnly = $true
    $RuntimeCheck = $true
    $BrowserCheck = $true
    $StartupSignals = $true
    $SearchSignals = $true
}

if ($PostRestartSmokeCheck) {
    $CheckOnly = $true
    $RuntimeCheck = $true
    $BrowserCheck = $true
    $BrowserSmoke = $true
    $StartupSignals = $true
    $SearchSignals = $true
}

if ($CheckOnly) {
    Invoke-CheckedCommand -FilePath $ConfigGuardCommand -Arguments ($ConfigGuardArgs + @("--check"))
    $CheckArgs = $HealthCheckArgs
    if ($RuntimeCheck) {
        $CheckArgs = $CheckArgs + @("--runtime")
    }
    if ($BrowserCheck) {
        $CheckArgs = $CheckArgs + @("--browser")
    }
    if ($BrowserSmoke) {
        $CheckArgs = $CheckArgs + @("--browser-smoke")
    }
    if ($StartupSignals) {
        $CheckArgs = $CheckArgs + @("--startup-signals")
    }
    if ($SearchSignals) {
        $CheckArgs = $CheckArgs + @("--search-signals")
    }
    if ($FailOnWarn) {
        $CheckArgs = $CheckArgs + @("--fail-on-warn")
    }
    Invoke-CheckedCommand -FilePath $HealthCheckCommand -Arguments $CheckArgs
    Write-Host "Check completed. AstrBot was not started."
    exit 0
}

function Get-Gate3dRuntimeDirectory {
    $Resolver = "from astrbot.core.agent.secure_runtime_directory import resolve_gate3d_runtime_directory; print(resolve_gate3d_runtime_directory())"
    if (Test-Path $PythonPath) {
        $Directory = & $PythonPath -c $Resolver
    }
    else {
        $Directory = & $UvPath run python -c $Resolver
    }
    if ($LASTEXITCODE -ne 0 -or -not $Directory) {
        throw "Gate 3D secure runtime directory resolver failed."
    }
    return ([string]$Directory).Trim()
}

function Get-Gate3dReadyManifestStatus {
    param(
        [Parameter(Mandatory = $true)]
        [int]$RuntimeProcessId
    )

    $RuntimeDirectory = Get-Gate3dRuntimeDirectory
    $ReadyPath = Join-Path $RuntimeDirectory "ready.json"
    if (-not (Test-Path -LiteralPath $ReadyPath)) {
        return [pscustomobject]@{
            Ready = $false
            Reason = "MANIFEST_MISSING"
            AclSafe = $false
        }
    }

    try {
        $Ready = Get-Content -LiteralPath $ReadyPath -Raw -Encoding UTF8 | ConvertFrom-Json -ErrorAction Stop
        $NotExpired = [DateTimeOffset]::Parse([string]$Ready.expires_at).ToUniversalTime() -gt [DateTimeOffset]::UtcNow
        $FieldsValid = (
            [int]$Ready.schema_version -eq 1 -and
            [int]$Ready.pid -eq $RuntimeProcessId -and
            ([string]$Ready.runtime_fingerprint).Length -ge 16 -and
            ([string]$Ready.source_fingerprint).Length -gt 0 -and
            ([string]$Ready.config_fingerprint).Length -ge 16 -and
            ([string]$Ready.platform_instance_identity_hash).Length -ge 16 -and
            ([string]$Ready.target_safe_hash).Length -ge 16 -and
            ([string]$Ready.message_safe_hash).Length -ge 16 -and
            ([string]$Ready.activation_nonce).Length -ge 32 -and
            $Ready.sender_ready -eq $true -and
            $Ready.runtime_path_composed -eq $true -and
            [int]$Ready.send_budget -eq 1 -and
            [int]$Ready.retry_budget -eq 0 -and
            [int]$Ready.timeout_seconds -eq 15 -and
            $NotExpired
        )
        return [pscustomobject]@{
            Ready = $FieldsValid
            Reason = if (-not $FieldsValid) { "MANIFEST_INVALID_OR_STALE" } else { "READY" }
            AclSafe = $FieldsValid
        }
    }
    catch {
        return [pscustomobject]@{
            Ready = $false
            Reason = "MANIFEST_PARSE_FAILED"
            AclSafe = $false
        }
    }
}

function Get-Gate3dClassifiedStartFailure {
    $LogPath = Join-Path $Root "data\logs\astrbot.log"
    if (-not (Test-Path -LiteralPath $LogPath)) {
        return ""
    }
    $Line = Get-Content -LiteralPath $LogPath -Tail 4000 -ErrorAction SilentlyContinue |
        Where-Object { $_ -match "gate3d_file_transport_start=FAILED reason=([A-Z_]+)" } |
        Select-Object -Last 1
    if ($Line -match "reason=(RUNTIME_DIRECTORY_ACL_FAILED|READINESS_TEMP_WRITE_FAILED|READINESS_ATOMIC_REPLACE_FAILED|RUNTIME_BINDING_INVALID|FILE_WORKER_START_FAILED|UNEXPECTED_FILE_TRANSPORT_EXCEPTION)") {
        return $Matches[1]
    }
    return ""
}

function Wait-Gate3dRuntimePreflight {
    param(
        [Parameter(Mandatory = $true)]
        [System.Diagnostics.Process]$LauncherProcess
    )

    Write-Host "Waiting for AstrBot port 6199 (timeout ${StartupTimeoutSeconds}s)..." -ForegroundColor Cyan
    $ListenerOwner = $null
    $Deadline = (Get-Date).AddSeconds($StartupTimeoutSeconds)
    do {
        if ($LauncherProcess.HasExited) {
            return "GATE_3D_RUNTIME_PROCESS_EXITED"
        }
        $Owner = Get-ListeningPortOwner -Port 6199
        if ($Owner -and (Test-IsCurrentAstrBotProcess -ProcessId $Owner.ProcessId)) {
            $ListenerOwner = $Owner
            break
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $Deadline)

    if (-not $ListenerOwner) {
        return "GATE_3D_RUNTIME_CONNECTION_NOT_READY"
    }

    Write-Host "AstrBot listener ready: PID $($ListenerOwner.ProcessId), command_line_exposed=false" -ForegroundColor Green
    Write-Host "Waiting for the existing OneBot connection (timeout ${OneBotTimeoutSeconds}s)..." -ForegroundColor Cyan
    $OneBotConnected = $false
    $Deadline = (Get-Date).AddSeconds($OneBotTimeoutSeconds)
    do {
        $EstablishedCount = @(
            Get-NetTCPConnection -LocalPort 6199 -State Established -ErrorAction SilentlyContinue |
                Where-Object { $_.OwningProcess -eq $ListenerOwner.ProcessId }
        ).Count
        if ($EstablishedCount -eq 1) {
            $OneBotConnected = $true
            break
        }
        if (-not (Get-Process -Id $ListenerOwner.ProcessId -ErrorAction SilentlyContinue)) {
            return "GATE_3D_RUNTIME_PROCESS_EXITED"
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $Deadline)

    if (-not $OneBotConnected) {
        return "GATE_3D_RUNTIME_CONNECTION_NOT_READY"
    }

    Write-Host "OneBot connection ready. Waiting for Gate 3D ready.json (timeout ${ReadyTimeoutSeconds}s)..." -ForegroundColor Green
    $Deadline = (Get-Date).AddSeconds($ReadyTimeoutSeconds)
    $ManifestStatus = $null
    do {
        $ManifestStatus = Get-Gate3dReadyManifestStatus -RuntimeProcessId $ListenerOwner.ProcessId
        if ($ManifestStatus.Ready) {
            $RuntimeDirectory = Get-Gate3dRuntimeDirectory
            $RequestPath = Join-Path $RuntimeDirectory "activate.request.json"
            $ProcessingPath = Join-Path $RuntimeDirectory "activate.processing.json"
            if ((Test-Path -LiteralPath $RequestPath) -or (Test-Path -LiteralPath $ProcessingPath)) {
                return "GATE_3D_FILE_TRANSPORT_STALE_STATE_DETECTED"
            }
            return "GATE_3D_CANARY_RUNTIME_FILE_TRANSPORT_PREFLIGHT_READY"
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $Deadline)

    $Failure = Get-Gate3dClassifiedStartFailure
    if ($Failure -eq "RUNTIME_DIRECTORY_ACL_FAILED") {
        return "GATE_3D_FILE_TRANSPORT_WINDOWS_ACL_REMEDIATION_REQUIRED"
    }
    if ($Failure) {
        return "GATE_3D_FILE_TRANSPORT_START_FAILED_$Failure"
    }
    return "GATE_3D_FILE_TRANSPORT_NOT_READY"
}

Invoke-CheckedCommand -FilePath $ConfigGuardCommand -Arguments $ConfigGuardArgs
Invoke-CheckedCommand -FilePath $HealthCheckCommand -Arguments ($HealthCheckArgs + @("--skip-logs"))
Assert-NoStaleAstrBotProcesses
Assert-StartupPortsFree

if ($Gate3DPreflight) {
    Write-Host "Starting one AstrBot instance with Gate 3D zero-message preflight monitoring..." -ForegroundColor Cyan
    $RuntimeProcess = Start-Process `
        -FilePath $RuntimeCommand `
        -ArgumentList $RuntimeArgs `
        -WorkingDirectory $Root `
        -NoNewWindow `
        -PassThru

    Write-Host "Launcher PID: $($RuntimeProcess.Id); command_line_exposed=false" -ForegroundColor Cyan
    $PreflightResult = Wait-Gate3dRuntimePreflight -LauncherProcess $RuntimeProcess
    Write-Host ""
    if ($PreflightResult -eq "GATE_3D_CANARY_RUNTIME_FILE_TRANSPORT_PREFLIGHT_READY") {
        Write-Host $PreflightResult -ForegroundColor Green
    }
    else {
        Write-Host $PreflightResult -ForegroundColor Yellow
        if ($PreflightResult -eq "GATE_3D_FILE_TRANSPORT_NOT_READY") {
            Write-Host "AstrBot and OneBot are ready, but ready.json was not created. This points to the Lifecycle platform-connected rebind path, not the launcher." -ForegroundColor Yellow
        }
    }

    if ($Gate3DTestRun) {
        $Owner = Get-ListeningPortOwner -Port 6199
        if ($Owner -and (Test-IsCurrentAstrBotProcess -ProcessId $Owner.ProcessId)) {
            Stop-ExistingAstrBotOwners -Owners @($Owner)
        }
        elseif (-not $RuntimeProcess.HasExited) {
            Stop-Process -Id $RuntimeProcess.Id -Force -ErrorAction SilentlyContinue
        }
        if ($PreflightResult -eq "GATE_3D_CANARY_RUNTIME_FILE_TRANSPORT_PREFLIGHT_READY") {
            exit 0
        }
        exit 3
    }

    # Keep the console attached to the running AstrBot. The launcher does not
    # create an activation request and never calls any send API.
    Wait-Process -Id $RuntimeProcess.Id
    exit $RuntimeProcess.ExitCode
}

Invoke-CheckedCommand -FilePath $RuntimeCommand -Arguments $RuntimeArgs
