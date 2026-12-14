# PowerOpt Windows Installation Script
# Run from the power_opt directory. -InstallService needs an Administrator PowerShell.
param(
    [switch]$InstallService
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

if ($InstallService) {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $admin = [Security.Principal.WindowsBuiltInRole]::Administrator
    if (-not ([Security.Principal.WindowsPrincipal]$identity).IsInRole($admin)) {
        Write-Error "Installing the background task requires Administrator privileges."
        exit 1
    }

    # A Python script cannot be a Windows service (sc.exe would fail with error 1053),
    # so it is started by the Task Scheduler instead.
    $python = (Resolve-Path ".\.venv\Scripts\pythonw.exe").Path
    $action = New-ScheduledTaskAction -Execute $python -Argument "-m power_opt.cli start" `
        -WorkingDirectory (Get-Location).Path
    $trigger = New-ScheduledTaskTrigger -AtLogOn -User $identity.Name
    $principal = New-ScheduledTaskPrincipal -UserId $identity.Name -RunLevel Highest
    $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
        -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName "PowerOpt" -Action $action -Trigger $trigger `
        -Principal $principal -Settings $settings -Force | Out-Null
    Start-ScheduledTask -TaskName "PowerOpt"
    Write-Host "Task PowerOpt registered and started." -ForegroundColor Green
    exit 0
}

Write-Host "Installing PowerOpt dependencies..." -ForegroundColor Green

if (-not (Get-Command python -ErrorAction SilentlyContinue)) {
    Write-Error "Python 3.11+ not found. Install it (winget install Python.Python.3.11), open a new terminal and run this script again."
    exit 1
}
if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Write-Host "nvidia-smi not found: GPU limits will be skipped."
}

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
if ($LASTEXITCODE -ne 0) {
    Write-Error "pip install failed"
    exit 1
}

Write-Host "`nInstallation complete!" -ForegroundColor Green
Write-Host "Activate environment: .\.venv\Scripts\Activate.ps1" -ForegroundColor Cyan
Write-Host "Run daemon (Administrator): power-opt start" -ForegroundColor Cyan
Write-Host "Start at logon (Administrator): .\scripts\install_windows.ps1 -InstallService" -ForegroundColor Cyan
