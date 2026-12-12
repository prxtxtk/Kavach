# Launch Kavach locally (HTTPS on :8443, CA cert helper on :8080)
# Usage:  .\start.ps1
# Or bind to a specific LAN/hotspot IP:  .\start.ps1 -BindHost 192.168.137.1
param(
    [string]$BindHost = "0.0.0.0",
    [int]$Port = 8443
)
Set-Location $PSScriptRoot
$env:HF_HOME = Join-Path $PSScriptRoot "models\hf"
$env:TORCH_HOME = Join-Path $PSScriptRoot "models\torch"
$env:HF_HUB_DISABLE_SYMLINKS_WARNING = "1"

if (-not (Test-Path ".venv\Scripts\python.exe")) {
    Write-Error "Virtual environment not found. Run .\setup.ps1 first."
    exit 1
}

& .\.venv\Scripts\python.exe run.py --host $BindHost --port $Port
