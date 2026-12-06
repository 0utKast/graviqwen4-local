<#
.SYNOPSIS
Arranca el frontend ligero React + Vite en una terminal externa.
#>
param(
    [int]$Port = 5173
)

$ErrorActionPreference = "Stop"

$frontendDir = (Resolve-Path (Join-Path $PSScriptRoot "..\frontend")).Path
Push-Location $frontendDir
try {
    Write-Host "Iniciando frontend Vite en http://127.0.0.1:${Port}..."
    & npm run dev -- --port $Port --host 127.0.0.1
}
finally {
    Pop-Location
}
