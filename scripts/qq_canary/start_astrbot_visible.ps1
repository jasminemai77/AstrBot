$ErrorActionPreference = "Stop"
$root = "D:\Project files\AstrBotCore"
$Host.UI.RawUI.WindowTitle = "AstrBot 前台运行 - QQ Canary"
$env:ASTRBOT_ONLINE_DEBUG_PRODUCTION = "1"
$env:ASTRBOT_GLOBAL_OUTBOUND_DENY = "0"
$env:ASTRBOT_NATIVE_SEARCH_TRACE = "1"
$env:ASTRBOT_GATE_B_LITE_ONE_SHOT = "0"
$env:ASTRBOT_GATE5B_COMPOSITION_ENABLED = "0"
$env:ASTRBOT_IRIS_EXPLICIT_MEMORY_TOOL_VALIDATION = "1"
$env:ASTRBOT_MEMORY_PIPELINE_TRACE = "1"
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
Set-Location $root
$python = "$root\.venv-memory\Scripts\python.exe"
try {
    & $python -X utf8 -u "$root\scripts\qq_canary\visible_astrbot_runner.py"
    $runnerExitCode = $LASTEXITCODE
    Write-Host ""
    Write-Host "Runner 已退出，exit_code=$runnerExitCode" -ForegroundColor Yellow
}
catch {
    Write-Host ""
    Write-Host "可见启动器异常：" -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
}
finally {
    Write-Host ""
    Write-Host "按 Enter 关闭此窗口。"
    [void](Read-Host)
}
