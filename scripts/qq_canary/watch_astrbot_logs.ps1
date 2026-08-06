param(
    [string]$StdoutLog = "D:\Project files\AstrBotCore\artifacts\qq-memory-pipeline-trace.stdout.log",
    [string]$StderrLog = "D:\Project files\AstrBotCore\artifacts\qq-memory-pipeline-trace.stderr.log"
)

$Host.UI.RawUI.WindowTitle = "AstrBot 实时日志 - QQ Canary"
Write-Host "========================================"
Write-Host "AstrBot 实时日志监视"
Write-Host "按 Ctrl+C 仅停止日志监视，不停止 AstrBot"
Write-Host "========================================"
$jobs = @(
    Start-Job -ArgumentList $StdoutLog -ScriptBlock {
        param($path)
        Get-Content -LiteralPath $path -Tail 80 -Wait -Encoding UTF8 |
            ForEach-Object { "[STDOUT] $_" }
    },
    Start-Job -ArgumentList $StderrLog -ScriptBlock {
        param($path)
        Get-Content -LiteralPath $path -Tail 80 -Wait -Encoding UTF8 |
            ForEach-Object { "[STDERR] $_" }
    }
)
try {
    while ($true) {
        Receive-Job $jobs
        Start-Sleep -Milliseconds 250
    }
}
finally {
    $jobs | Stop-Job -ErrorAction SilentlyContinue
    $jobs | Remove-Job -Force -ErrorAction SilentlyContinue
}
