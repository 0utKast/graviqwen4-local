<#
.SYNOPSIS
Arranca llama-server.exe localmente con el perfil calibrado de Qwen4-35B-A3B (UD-IQ3_XXS + mmproj-F16).
Pensado para ejecutarse manualmente en una terminal externa.

Nota de Fase 0: con --n-cpu-moe 28 en RTX 5070 Ti (16 GB VRAM), MTP OFF rinde 63.51 tok/s
frente a 58.86 tok/s con MTP ON, ahorrando ~1.2 GB de VRAM y ~1.2+ GB de RAM.
Por ello MTP viene desactivado por defecto y se habilita opcionalmente con -EnableMtp.
#>
param(
    [int]$ContextSize = 32768,
    [int]$Port = 8080,
    [int]$NCpuMoe = 28,
    [string]$BindHost = "127.0.0.1",
    [switch]$EnableMtp
)

$ErrorActionPreference = "Stop"

$llamaExe = "C:\tools\llama.cpp\llama-server.exe"
$modelPath = "C:\models\qwen4\UD-IQ3_XXS\Qwen4-35B-A3B-UD-IQ3_XXS-00001-of-00002.gguf"
$mmprojPath = "C:\models\qwen4\mmproj-F16.gguf"

if (-not (Test-Path $llamaExe)) { throw "No existe $llamaExe. Ejecuta scripts/setup_env.ps1 primero." }
if (-not (Test-Path $modelPath)) { throw "No existe $modelPath. Ejecuta scripts/setup_env.ps1 primero." }
if (-not (Test-Path $mmprojPath)) { throw "No existe $mmprojPath. Ejecuta scripts/setup_env.ps1 primero." }

$argsList = @(
    "-m", $modelPath,
    "--mmproj", $mmprojPath,
    "-c", "$ContextSize",
    "-np", "1",
    "-ngl", "99",
    "--n-cpu-moe", "$NCpuMoe",
    "--load-mode", "mmap",
    "--lazy-mode", "on",
    "-ot", "per_layer_token_embd=CPU",
    "--flash-attn", "on",
    "--jinja",
    "--reasoning-format", "deepseek",
    "--metrics",
    "--host", $BindHost,
    "--port", "$Port"
)

if ($EnableMtp) {
    $argsList += @("--spec-type", "draft-mtp", "--spec-draft-n-max", "3")
}

Write-Host "Iniciando llama-server en http://${BindHost}:${Port} (ctx=$ContextSize, n-cpu-moe=$NCpuMoe, mtp=$($EnableMtp.IsPresent))..."
& $llamaExe @argsList
