# Fabric7: one-command start (Windows PowerShell).
#   powershell -ExecutionPolicy Bypass -File .\start.ps1
# First run installs dependencies and builds the Relate store (a few minutes); later runs start in seconds.
# Needs Python 3.11+ and Node 20.9+. No Docker and no database server: Relate is embedded in the backend.

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"
$py = Join-Path $backend ".venv\Scripts\python.exe"

# Check the toolchain first, so a missing or old tool fails here with a clear message.
# Probing runs with errors non-fatal: a launcher asked for a version it lacks writes to stderr.
function Test-Tool([string]$exe, [string[]]$toolArgs) {
    $ErrorActionPreference = "Continue"
    if (-not (Get-Command $exe -ErrorAction SilentlyContinue)) { return $false }
    try { & $exe @toolArgs 2>$null | Out-Null; return ($LASTEXITCODE -eq 0) } catch { return $false }
}
$pyCheck = "import sys; sys.exit(sys.version_info < (3, 11))"
$sysPy = $null
foreach ($c in @("py -3.13", "py -3.12", "py -3.11", "python")) {
    $exe, $arg = $c.Split(" ")
    if (Test-Tool $exe (@($arg | Where-Object { $_ }) + @("-c", $pyCheck))) { $sysPy = $c; break }
}
if (-not $sysPy) {
    Write-Host "Fabric7 needs Python 3.11 or newer. Install it from https://www.python.org/downloads/ (tick 'Add to PATH')."
    exit 1
}
$nodeCheck = "const [a,b]=process.versions.node.split('.').map(Number); process.exit(a>20||(a===20&&b>=9)?0:1)"
if (-not (Test-Tool "node" @("-e", $nodeCheck))) {
    Write-Host "Fabric7 needs Node.js 20.9 or newer. Get it from https://nodejs.org"
    exit 1
}
$pyExe, $pyArg = $sysPy.Split(" ")
$pyArgs = @($pyArg | Where-Object { $_ })

Write-Host "1/4  Backend dependencies (Relate is the relate-db package)"
if (-not (Test-Path $py)) {
    & $pyExe @pyArgs -m venv (Join-Path $backend ".venv")
    & $py -m pip install -q --upgrade pip
}
# A slow link to PyPI can stall a download midway, which pip's own retries do not cover: try the whole
# install up to three times (finished downloads are cached), then stop with a clear message.
for ($attempt = 1; $attempt -le 3; $attempt++) {
    & $py -m pip install -q --default-timeout=60 --retries 8 -r (Join-Path $backend "requirements.txt")
    if ($LASTEXITCODE -eq 0) { break }
    Write-Host "     Package download interrupted (attempt $attempt of 3); trying again ..."
}
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing the backend packages failed (often a slow or blocked connection to pypi.org). Run .\start.ps1 again."
    exit 1
}

Write-Host "2/4  Data"
Push-Location $backend
if (-not (Test-Path (Join-Path $root "data\cables.geojson"))) { & $py -m app.ingestion.fetch_telegeography }
if (-not (Test-Path (Join-Path $root "data\graph\topology.json"))) { & $py -m app.ingestion.import_telegeography --no-load }
Pop-Location
# The backend's start-up self-check builds the Relate store (data/store/fabric7) and seeds the workloads when needed.

Write-Host "3/4  Frontend"
Push-Location $frontend
if (-not (Test-Path "node_modules")) { npm ci --no-audit --no-fund --loglevel=error }
if ($LASTEXITCODE -ne 0) { Write-Host "Installing the frontend packages failed. Run .\start.ps1 again."; exit 1 }
if (-not (Test-Path ".next\BUILD_ID")) { npm run build }
if ($LASTEXITCODE -ne 0) { Write-Host "Building the frontend failed."; exit 1 }
Pop-Location

Write-Host "4/4  Starting servers"
Start-Process -FilePath $py -ArgumentList "-m", "uvicorn", "app.main:app", "--port", "8010" -WorkingDirectory $backend
Start-Process -FilePath "npm.cmd" -ArgumentList "start" -WorkingDirectory $frontend
# The first start builds the Relate store, which takes a few minutes; wait for the API before opening the app.
Write-Host "     Waiting for the backend (the first start prepares the Relate store) ..."
$ready = $false
for ($i = 0; $i -lt 120; $i++) {
    try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 5 "http://127.0.0.1:8010/api/health" | Out-Null; $ready = $true; break } catch { Start-Sleep -Seconds 5 }
}
if (-not $ready) { Write-Host "The backend did not answer within 10 minutes; see its window for the error."; exit 1 }
Start-Process "http://localhost:3000"
Write-Host "Fabric7 is running: http://localhost:3000  (API http://localhost:8010, MCP http://localhost:8010/mcp)"
