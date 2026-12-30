# DeerPort Local-First / LAN Startup Helper (PowerShell)
param(
    [string]$BindHost = "127.0.0.1",
    [int]$Port = 8000,
    [switch]$LanMode
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$BackendDir = Join-Path $RepoRoot "backend"

if ($LanMode) {
    $env:DEERPORT_ALLOW_LAN = "true"
    if ($BindHost -eq "127.0.0.1") {
        $BindHost = "0.0.0.0"
    }
    Write-Host "[DeerPort] LAN mode enabled (private CIDR whitelist enforced; do not expose to public internet)."
} else {
    $env:DEERPORT_ALLOW_LAN = "false"
}

$env:PYTHONPATH = Join-Path $BackendDir "src"
Push-Location $BackendDir
try {
    python -m alembic upgrade head
    python -m deerport.cli serve --host $BindHost --port $Port
} finally {
    Pop-Location
}
