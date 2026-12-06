# Fabric7: one-command start (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File .\start.ps1
# First run installs dependencies and builds the Relate store (a few minutes); later runs start in seconds.
# Needs Python 3.10+ and Node 20+. No Docker and no database server: Relate is embedded in the backend.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
$py = Join-Path $backend ".venv\Scripts\python.exe"

Write-Host "1/4  Backend dependencies (Relate is the relate-db package)"
if (-not (Test-Path $py)) {
    python -m venv (Join-Path $backend ".venv")
    & $py -m pip install -q --upgrade pip
}
& $py -m pip install -q -r (Join-Path $backend "requirements.txt")

Write-Host "2/4  Data"
Push-Location $backend
if (-not (Test-Path (Join-Path $root "data\cables.geojson"))) { & $py -m app.ingestion.fetch_telegeography }
if (-not (Test-Path (Join-Path $root "data\graph\topology.json"))) { & $py -m app.ingestion.import_telegeography --no-load }
Pop-Location
# The backend's start-up self-check builds the Relate store (data/store/fabric7) and seeds the workloads when needed.

Write-Host "3/4  Frontend"
Push-Location $frontend
if (-not (Test-Path "node_modules")) { npm install --no-audit --no-fund }
if (-not (Test-Path ".next\BUILD_ID")) { npm run build }
Pop-Location

Write-Host "4/4  Starting servers"
Start-Process -FilePath $py -ArgumentList "-m", "uvicorn", "app.main:app", "--port", "8010" -WorkingDirectory $backend
Start-Process -FilePath "npm.cmd" -ArgumentList "start" -WorkingDirectory $frontend
Start-Sleep -Seconds 6
Start-Process "http://localhost:3000"
Write-Host "Fabric7 is running: http://localhost:3000  (API http://localhost:8010, MCP http://localhost:8010/mcp)"
