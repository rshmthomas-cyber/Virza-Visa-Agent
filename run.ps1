# One-command setup and run (Windows):   powershell -ExecutionPolicy Bypass -File .\run.ps1
# Creates .venv (Python 3.12, else 3.11), installs requirements, creates .env with a generated
# encryption key, seeds the sandbox and starts the app on http://127.0.0.1:8000
# Every tool runs as "python -m <tool>" (Device Guard blocks unsigned .exe launchers like pip.exe).
# Options:  -SetupOnly  (do everything except start the server)   -Test  (run the test suite instead)
param([switch]$SetupOnly, [switch]$Test)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    $created = $false
    foreach ($version in @("3.12", "3.11")) {
        & py "-$version" -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) {
            Write-Host "Creating .venv with Python $version"
            & py "-$version" -m venv .venv
            if ($LASTEXITCODE -ne 0) { throw "venv creation failed" }
            $created = $true
            break
        }
    }
    if (-not $created) { throw "Python 3.12 or 3.11 is required (install from python.org; the 'py' launcher must work)." }
}

# Install requirements only when requirements.txt changed since the last install.
$stamp = Join-Path $PSScriptRoot ".venv\requirements.sha256"
$hash = (Get-FileHash requirements.txt -Algorithm SHA256).Hash
if (-not (Test-Path $stamp) -or (Get-Content $stamp) -ne $hash) {
    Write-Host "Installing requirements (first run takes a few minutes)"
    & $venvPython -m pip install --upgrade pip --quiet
    & $venvPython -m pip install -r requirements.txt --quiet
    if ($LASTEXITCODE -ne 0) { throw "pip install failed" }
    Set-Content -Path $stamp -Value $hash
}

& $venvPython -m app.bootstrap_env
if ($LASTEXITCODE -ne 0) { throw ".env setup failed" }

if ($Test) {
    & $venvPython -m pytest
    exit $LASTEXITCODE
}

& $venvPython -m app.seed
if ($LASTEXITCODE -ne 0) { throw "seeding failed" }
if ($SetupOnly) { Write-Host "Setup complete."; exit 0 }

$port = if ($env:PORT) { $env:PORT } else { "8000" }
Write-Host "Starting on http://127.0.0.1:$port  (Ctrl+C to stop)"
& $venvPython -m uvicorn app.main:app --host 127.0.0.1 --port $port
