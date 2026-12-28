# Builds dist\RoundReel.exe (single-file portable Windows executable).
# Usage:  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

$python = $env:ROUNDREEL_PYTHON
if (-not $python) {
  $candidate = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
  if (Test-Path $candidate) { $python = $candidate } else { $python = "python" }
}

# ffmpeg.exe + ffprobe.exe must exist in .\bin (they are bundled inside the exe).
foreach ($b in @("bin\ffmpeg.exe", "bin\ffprobe.exe")) {
  if (-not (Test-Path (Join-Path $root $b))) {
    throw "Falta $b. Descargá ffmpeg (gyan.dev o BtbN) y copiá ffmpeg.exe y ffprobe.exe en la carpeta bin\."
  }
}

& $python -m PyInstaller --noconfirm --clean --onefile --windowed `
  --name RoundReel `
  --icon "assets\icon.ico" `
  --version-file "assets\version_info.txt" `
  --add-data "clipper\web;clipper\web" `
  --add-data "clipper\locales;clipper\locales" `
  --add-data "assets;assets" `
  --add-binary "bin\ffmpeg.exe;bin" `
  --add-binary "bin\ffprobe.exe;bin" `
  --collect-submodules webview `
  --collect-submodules pystray `
  --hidden-import webview.platforms.edgechromium `
  --hidden-import webview.platforms.winforms `
  --hidden-import pystray._win32 `
  --hidden-import clipper.mcp_server `
  --hidden-import clipper.updates `
  run_roundreel.py

if ($LASTEXITCODE -ne 0) { throw "PyInstaller falló (código $LASTEXITCODE)" }
Write-Host "Listo: $(Join-Path $root 'dist\RoundReel.exe')"
