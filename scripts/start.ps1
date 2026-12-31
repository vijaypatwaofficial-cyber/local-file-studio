param(
    [switch]$Web
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

$Py = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$Pyw = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"

$HealthCheck = & $Py -c "import fastapi, uvicorn, pypdf, fpdf, pptx, docx, openpyxl, webview" 2>$null
if ($LASTEXITCODE -ne 0) {
    Write-Host "Installing dependencies from requirements.txt..." -ForegroundColor Cyan
    & $Py -m pip install -r requirements.txt
}

if (-not $Web -and (Test-Path $Pyw)) {
    Write-Host "Launching Local File Studio standalone desktop app..." -ForegroundColor Green
    Start-Process -FilePath $Pyw -ArgumentList "-m", "app.desktop" -WorkingDirectory $RepoRoot
    exit 0
}

# Fallback / explicit browser mode
$ChosenPort = 8000
foreach ($Candidate in 8000..8020) {
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Candidate)
        $listener.Start()
        $ChosenPort = $Candidate
        break
    } catch {
        continue
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

$Url = "http://127.0.0.1:$ChosenPort"
Write-Host "Starting Local File Studio offline at $Url ..." -ForegroundColor Green
Start-Job -ScriptBlock {
    param($TargetUrl)
    Start-Sleep -Seconds 2
    Start-Process $TargetUrl
} -ArgumentList $Url | Out-Null

& $Py -m app.main --host 127.0.0.1 --port $ChosenPort
