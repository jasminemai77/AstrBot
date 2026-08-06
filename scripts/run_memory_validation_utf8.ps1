$ErrorActionPreference = "Stop"

$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv-memory\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $Python)) {
    $Python = "python.exe"
}
$LogDir = Join-Path $Root "data\logs"
New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
$LogPath = Join-Path $LogDir ("memory-validation-{0}.log" -f (Get-Date -Format "yyyyMMdd-HHmmss"))

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$env:NO_COLOR = "1"
$env:TERM = "dumb"

$PythonEscaped = $Python.Replace('"', '""')
$MainEscaped = (Join-Path $Root "main.py").Replace('"', '""')
$LogEscaped = $LogPath.Replace('"', '""')
$Command = '"' + $PythonEscaped + '" -X utf8 -u -B "' + $MainEscaped + '" 1>"' + $LogEscaped + '" 2>&1'

Write-Host "UTF-8 log: $LogPath"
Write-Host "Tail: Get-Content -LiteralPath '$LogPath' -Encoding UTF8 -Wait"
& cmd.exe /d /s /c $Command
$ExitCode = $LASTEXITCODE
Write-Host "process_exit_code=$ExitCode"
exit $ExitCode
