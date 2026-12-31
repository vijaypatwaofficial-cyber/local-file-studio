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

function Test-PortFree([int]$Port) {
    $listener = $null
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        return $true
    } catch {
        return $false
    } finally {
        if ($listener) { $listener.Stop() }
    }
}

# Check if Local File Studio is already running on 127.0.0.1:8000..8010
foreach ($CheckPort in 8000..8010) {
    if (-not (Test-PortFree $CheckPort)) {
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$CheckPort/api/health" -TimeoutSec 1
            if ($resp.status -eq "ok" -and $resp.local_only -eq $true) {
                $ExistingUrl = "http://127.0.0.1:$CheckPort"
                Write-Host "Local File Studio is already running at $ExistingUrl - opening app..." -ForegroundColor Green
                Start-Process $ExistingUrl
                exit 0
            }
        } catch {
            # Port is occupied by another application; continue checking
        }
    }
}

# Find first available local port starting at 8000
$ChosenPort = $null
foreach ($Candidate in 8000..8020) {
    if (Test-PortFree $Candidate) {
        $ChosenPort = $Candidate
        break
    }
}
if (-not $ChosenPort) {
    throw "No free port found between 8000 and 8020."
}

$Url = "http://127.0.0.1:$ChosenPort"
Write-Host "Starting Local File Studio offline at $Url ..." -ForegroundColor Green
Start-Job -ScriptBlock {
    param($TargetUrl)
    Start-Sleep -Seconds 2
    Start-Process $TargetUrl
} -ArgumentList $Url | Out-Null

& $Py -m app.main --host 127.0.0.1 --port $ChosenPort
