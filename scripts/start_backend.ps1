<#
.SYNOPSIS
Arranca el backend orquestador FastAPI para Qwen4 Local Antigravity en una terminal externa.
#>
param(
    [int]$Port = 8000,
    [string]$BindHost = "127.0.0.1",
    [switch]$NoReload
)

$ErrorActionPreference = "Stop"

$backendDir = (Resolve-Path (Join-Path $PSScriptRoot "..\backend")).Path
$argsList = @("run", "--directory", $backendDir, "uvicorn", "app.main:app", "--host", $BindHost, "--port", "$Port")
if (-not $NoReload) {
    $appDir = Join-Path $backendDir "app"
    $argsList += @("--reload", "--reload-dir", $appDir)
}

Write-Host "Iniciando backend FastAPI en http://${BindHost}:${Port}..."
& uv @argsList
