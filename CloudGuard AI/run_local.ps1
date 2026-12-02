$ErrorActionPreference = "Stop"
$ProjectRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $ProjectRoot

if (-not (Test-Path ".venv")) {
    py -3 -m venv .venv
}
. .\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
python -m pip install -r .\backend\requirements.txt

# Development-only local SQLite configuration with fresh random signing secrets.
$env:DATABASE_URL = "sqlite:///./cloudguard.db"
$env:SECRET_KEY = (python -c "import secrets; print(secrets.token_urlsafe(48))").Trim()
$env:AGENT_TOKEN_PEPPER = (python -c "import secrets; print(secrets.token_urlsafe(48))").Trim()
$env:CORS_ORIGINS = "http://127.0.0.1:8000"

Push-Location .\backend
$WorkerProcess = $null
try {
    python -m alembic -c alembic.ini upgrade head
    if ($LASTEXITCODE -ne 0) { throw "Database migration failed." }
    $WorkerProcess = Start-Process -FilePath python -ArgumentList @("worker.py") `
        -WorkingDirectory (Join-Path $ProjectRoot "backend") -PassThru -NoNewWindow
    if (-not $WorkerProcess) { throw "Monitoring worker failed to start." }
    python -m uvicorn main:app --reload --host 127.0.0.1 --port 8000
} finally {
    if ($WorkerProcess -and -not $WorkerProcess.HasExited) {
        Stop-Process -Id $WorkerProcess.Id -Force -ErrorAction SilentlyContinue
    }
    Pop-Location
}
