param(
    [ValidateSet('simulation','market_simulation','alpaca_paper')]
    [string]$Mode = 'simulation'
)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (!(Test-Path -LiteralPath $python)) { throw 'Create .venv and install requirements.txt first (see README.md).' }
if (!(Test-Path -LiteralPath 'frontend\dist\index.html')) { throw 'Run npm ci and npm run build in frontend first.' }
if (Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue) { throw 'Port 8000 is occupied. Stop the existing server before launching another instance.' }
$env:GHOSTTRADE_MODE = $Mode
$env:GHOSTTRADE_DB = "sqlite:///data/$Mode.db"
function Stop-OwnedProcessTree([int]$RootId) {
    # Windows venv launchers may own a second Python process. Stop descendants too.
    $children = @(Get-CimInstance Win32_Process -Filter "ParentProcessId=$RootId" -ErrorAction SilentlyContinue)
    foreach ($child in $children) { Stop-OwnedProcessTree -RootId $child.ProcessId }
    Stop-Process -Id $RootId -ErrorAction SilentlyContinue
}
$worker = $null
$research = $null
try {
    $worker = Start-Process -FilePath $python -ArgumentList '-m','ghosttrade.worker' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    $research = Start-Process -FilePath $python -ArgumentList '-m','ghosttrade.jobs' -WorkingDirectory $PSScriptRoot -WindowStyle Hidden -PassThru
    $research.PriorityClass = 'BelowNormal'
    Start-Sleep -Milliseconds 1000
    if ($worker.HasExited) { throw 'Worker startup failed. Check database ownership and local credentials.' }
    if ($research.HasExited) { Write-Warning 'Research runner did not start; another runner may already own data/research.db.' }
    Write-Host "GhostTrade $Mode : http://127.0.0.1:8000. Enter your control token and click Start. Ctrl+C stops API, execution and research processes."
    & $python -m uvicorn ghosttrade.api:app --host 127.0.0.1 --port 8000
} finally {
    if ($null -ne $research -and !$research.HasExited) { Stop-OwnedProcessTree -RootId $research.Id }
    if ($null -ne $worker -and !$worker.HasExited) { Stop-OwnedProcessTree -RootId $worker.Id }
}
