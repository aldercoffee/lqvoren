# lqvoren: creates its own .venv on first run (standard library only), then starts the backend and opens the page.
# Usage: right-click "Run with PowerShell", or double-click start-lqvoren.bat. Arguments go to python -m lqvoren
# (e.g. --port 8771).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$Venv = Join-Path $PSScriptRoot ".venv"
$Py = Join-Path $Venv "Scripts\python.exe"

function Find-Python {
    foreach ($c in @(@("py", "-3"), @("python"), @("python3"))) {
        if (-not (Get-Command $c[0] -ErrorAction SilentlyContinue)) { continue }
        $rest = @(); if ($c.Count -gt 1) { $rest = $c[1..($c.Count - 1)] }
        $v = & $c[0] @rest -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and [version]"$v" -ge [version]"3.10") { return ,$c }
    }
    return $null
}

if (-not (Test-Path $Py)) {
    $c = Find-Python
    if (-not $c) { Write-Host "Python 3.10+ not found. Install Python first (e.g. winget install -e --id Python.Python.3.12)." -ForegroundColor Red; exit 1 }
    Write-Host "First run: creating lqvoren's .venv ..." -ForegroundColor Cyan
    $rest = @(); if ($c.Count -gt 1) { $rest = $c[1..($c.Count - 1)] }
    & $c[0] @rest -m venv $Venv
    if ($LASTEXITCODE -ne 0) { Write-Host "Could not create .venv" -ForegroundColor Red; exit 1 }
}
$Marker = Join-Path $Venv ".launcher_deps_ok"
if (-not (Test-Path $Marker)) {
    # truststore: HTTPS checks through Windows (GitHub / Hugging Face). Optional: without it the launcher still runs.
    & $Py -m pip install --disable-pip-version-check -q -r (Join-Path $PSScriptRoot "requirements.txt")
    if ($LASTEXITCODE -eq 0) { New-Item -ItemType File -Path $Marker -Force | Out-Null }
    else { Write-Host "Dependencies were not installed (offline?), so downloads and updates may not reach GitHub; the next start tries again." -ForegroundColor Yellow }
}
$env:PYTHONIOENCODING = "utf-8"
# "Restart" in the interface ends lqvoren with exit code 75: start it again in this window (without reopening the browser)
$env:LQVOREN_SUPERVISED = "1"
$again = @()
do {
    & $Py -m lqvoren @args @again
    $code = $LASTEXITCODE
    $again = @("--no-browser", "--restarted")
} while ($code -eq 75)
exit $code
