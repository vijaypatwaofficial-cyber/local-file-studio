$ErrorActionPreference = "Stop"

$RepoUrl = "https://github.com/vijaypatwaofficial-cyber/local-file-studio.git"
$InstallDir = Join-Path $env:USERPROFILE "local-file-studio"

Write-Host ""
Write-Host "=== Local File Studio - Offline Windows Installer ===" -ForegroundColor Cyan

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    throw "Git is required to install from GitHub. Install Git for Windows first."
}
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    throw "Python 3.10+ is required. Install Python from python.org first."
}

if (Test-Path (Join-Path $InstallDir ".git")) {
    Write-Host "Updating existing installation at $InstallDir ..." -ForegroundColor Yellow
    Set-Location $InstallDir
    git pull --ff-only origin main
} else {
    Write-Host "Cloning Local File Studio to $InstallDir ..." -ForegroundColor Cyan
    git clone $RepoUrl $InstallDir
    Set-Location $InstallDir
}

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Host "Creating Python virtual environment (.venv)..." -ForegroundColor Cyan
    python -m venv .venv
}

$Py = Join-Path $InstallDir ".venv\Scripts\python.exe"
Write-Host "Installing offline dependencies..." -ForegroundColor Cyan
& $Py -m pip install --upgrade pip | Out-Null
& $Py -m pip install -r requirements.txt

# Create Desktop shortcut for 1-click standalone native desktop launch
try {
    $Desktop = [Environment]::GetFolderPath("Desktop")
    $ShortcutPath = Join-Path $Desktop "Local File Studio.lnk"
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
    $PywPath = Join-Path $InstallDir ".venv\Scripts\pythonw.exe"
    if (Test-Path $PywPath) {
        $Shortcut.TargetPath = $PywPath
        $Shortcut.Arguments = "-m app.desktop"
    } else {
        $Shortcut.TargetPath = Join-Path $InstallDir "scripts\start.bat"
    }
    $Shortcut.WorkingDirectory = $InstallDir
    $Shortcut.Description = "Launch Local File Studio (Standalone Offline App)"
    $Shortcut.Save()
    Write-Host "Created Desktop shortcut: $ShortcutPath" -ForegroundColor Green
} catch {
    Write-Host "Skipped Desktop shortcut creation: $($_.Exception.Message)" -ForegroundColor DarkGray
}

Write-Host ""
Write-Host "Install complete! Launching Local File Studio..." -ForegroundColor Green
& (Join-Path $InstallDir "scripts\start.ps1")
