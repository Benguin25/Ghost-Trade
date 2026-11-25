param(
    [ValidateSet('simulation','market_simulation','alpaca_paper')]
    [string]$Mode = 'simulation'
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Create .venv and install requirements.txt first (see README.md).' }
if (!(Test-Path -LiteralPath 'frontend\dist\index.html')) { throw 'Run npm ci and npm run build in frontend first.' }
$env:GHOSTTRADE_MODE = $Mode
# Each execution mode owns an isolated ledger. .env credentials are loaded by Python.
$env:GHOSTTRADE_DB = "sqlite:///data/$Mode.db"
$worker = Start-Process -FilePath $python -ArgumentList '-m','ghosttrade.worker' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
try {
    Write-Host "GhostTrade $Mode : http://127.0.0.1:8000. Enter your control token and click Start. Ctrl+C stops both processes."
    & $python -m uvicorn ghosttrade.api:app --host 127.0.0.1 --port 8000
} finally {
    if (!$worker.HasExited) { Stop-Process -Id $worker.Id }
}
