$ErrorActionPreference = "Stop"

$rootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$batPath = Join-Path $rootDir "Lanzar_Qwen4_Local.bat"
$iconPath = Join-Path $rootDir "assets\qwen4_local.ico"
$desktopDir = [Environment]::GetFolderPath("Desktop")
$shortcutPath = Join-Path $desktopDir "Qwen4 Local.lnk"

if (-not (Test-Path $batPath)) { throw "Falta $batPath" }
if (-not (Test-Path $iconPath)) { throw "Falta $iconPath" }

$shell = New-Object -ComObject WScript.Shell
$shortcut = $shell.CreateShortcut($shortcutPath)
$shortcut.TargetPath = $batPath
$shortcut.WorkingDirectory = $rootDir
$shortcut.IconLocation = "$iconPath,0"
$shortcut.Description = "Lanzar GraviQwen 4: Agente local (LLM + Backend + Frontend)"
$shortcut.WindowStyle = 7
$shortcut.Save()

Write-Host "Acceso directo creado en: $shortcutPath"
