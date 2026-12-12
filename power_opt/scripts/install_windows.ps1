# PowerOpt Windows Installation Script
# Run as Administrator

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

Write-Host "Installing PowerOpt dependencies..." -ForegroundColor Green

# Check for Python
if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Host "Python not found. Installing via winget..." -ForegroundColor Yellow
    winget install Python.Python.3.11
}

# Check for required tools
$tools = @("nvidia-smi", "powercfg")
foreach ($tool in $tools) {
    if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) {
        Write-Warning "$tool not found in PATH"
    }
}

# Create virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"

# Check for Intel undervolt tool (optional)
if (-not (Get-Command intel-undervolt -ErrorAction SilentlyContinue)) {
    Write-Host "Intel undervolt tool not found. CPU voltage control will be limited." -ForegroundColor Yellow
}

# Create Windows service (requires admin)
Write-Host "To install as Windows service, run:" -ForegroundColor Cyan
Write-Host "  sc create PowerOpt binPath= \"$(Get-Location)\.venv\Scripts\python.exe -m power_opt.cli start --foreground\" start= auto" -ForegroundColor Cyan
Write-Host "  sc description PowerOpt \"ML-based laptop power optimization daemon\"" -ForegroundColor Cyan

Write-Host "`nInstallation complete!" -ForegroundColor Green
Write-Host "Activate environment: .\.venv\Scripts\Activate.ps1" -ForegroundColor Cyan
Write-Host "Run daemon: power-opt start --foreground" -ForegroundColor Cyan
Write-Host "Install service (Admin): .\scripts\install_windows.ps1 -InstallService" -ForegroundColor Cyan

param(
    [switch]$InstallService
)

if ($InstallService) {
    if (-not ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        Write-Error "Service installation requires Administrator privileges. Re-run as Admin."
        exit 1
    }

    $pythonPath = Resolve-Path ".\.venv\Scripts\python.exe"
    $scriptPath = Resolve-Path ".\src\power_opt\__main__.py"

    $serviceName = "PowerOpt"
    $binPath = "`"$pythonPath`" -m power_opt.cli start --foreground"

    Write-Host "Creating Windows service..." -ForegroundColor Green
    sc.exe create $serviceName binPath= $binPath start= auto
    sc.exe description $serviceName "ML-based laptop power optimization daemon"
    sc.exe start $serviceName

    Write-Host "Service installed and started." -ForegroundColor Green
}