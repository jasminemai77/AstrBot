param(
    [Parameter(Mandatory = $true)]
    [string]$Path
)

Get-Content -LiteralPath $Path -Encoding UTF8 -Wait
