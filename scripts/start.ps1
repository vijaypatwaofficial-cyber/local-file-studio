$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

$Py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$HealthCheck = & $Py -c "import fastapi, uvicorn, pypdf, fpdf, pptx, docx, openpyxl" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing dependencies from requirements.txt..." -ForegroundColor Cyan
    & $Py -m pip install -r requirements.txt
}

$Url = "http://127.0.0.1:8000"
Write-Host "Starting Local File Studio offline at $Url ..." -ForegroundColor Green
Start-Job -ScriptBlock {
    param($TargetUrl)
    Start-Sleep -Seconds 2
    Start-Process $TargetUrl
} -ArgumentList $Url | Out-Null

& $Py -m app.main --host 127.0.0.1 --port 8000
