param(
    [ValidateRange(1, 65535)]
    [int]$Port = 8765
)

$ErrorActionPreference = 'Stop'
$runtime = @(
    (Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object { $_.Source -notlike '*\Microsoft\WindowsApps\*' } |
        Select-Object -First 1 -ExpandProperty Source),
    (Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1 -ExpandProperty Source)
) | Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) } | Select-Object -First 1

if (-not $runtime) {
    throw 'Python 3.11+ is required. Install Python from https://www.python.org/downloads/ and try again.'
}

$entry = Join-Path $PSScriptRoot 'app.py'
if ($runtime -like '*\py.exe') {
    & $runtime -3 $entry --port $Port
} else {
    & $runtime $entry --port $Port
}
exit $LASTEXITCODE
