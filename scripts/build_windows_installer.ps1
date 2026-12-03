<#
.SYNOPSIS
Builds the single production VDart Companion (VCamp) Windows x64 Setup Installer:
  1) Bundled FastAPI Backend (PyInstaller -> backend/dist/vcamp-backend/vcamp-backend.exe)
  2) React + Vite Desktop Bundle (desktop/dist)
  3) Single Electron Windows x64 NSIS Installer (release/VDart-Companion-Setup-x64.exe + release/SHA256SUMS.txt)
#>
param(
    [string]$ApiBaseUrl = $env:VITE_API_BASE_URL,
    [switch]$SkipBackendBuild
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BackendDir = Join-Path $RepoRoot "backend"
$DesktopDir = Join-Path $RepoRoot "desktop"
$ReleaseDir = Join-Path $RepoRoot "release"
$TempDir = Join-Path $DesktopDir "dist-electron\tmp"

if (-not $SkipBackendBuild) {
    Write-Host "[1/3] Building bundled FastAPI desktop backend (PyInstaller)..."
    Push-Location $BackendDir
    try {
        python -m PyInstaller --noconfirm --clean vcamp_backend.spec
    } finally {
        Pop-Location
    }
}

if (-not $ApiBaseUrl -and $env:VCAMP_API_BASE_URL) {
    $ApiBaseUrl = $env:VCAMP_API_BASE_URL
}
if ($ApiBaseUrl) {
    $env:VITE_API_BASE_URL = $ApiBaseUrl
    $env:VITE_BACKEND_URL = $ApiBaseUrl
}

Write-Host "[2/3] Building Electron React frontend + Windows x64 NSIS installer..."
New-Item -ItemType Directory -Force -Path $TempDir | Out-Null
$env:TEMP = $TempDir
$env:TMP = $TempDir
$env:ELECTRON_BUILDER_CACHE = (Join-Path $DesktopDir "dist-electron\eb-cache")

$SetupSrc = Join-Path $DesktopDir "dist-electron\VDart-Companion-Setup-x64.exe"
if (Test-Path $SetupSrc) { Remove-Item $SetupSrc -Force -ErrorAction SilentlyContinue }

Push-Location $DesktopDir
try {
    if (-not (Test-Path (Join-Path $DesktopDir "node_modules"))) {
        npm ci
        if ($LASTEXITCODE -ne 0) { throw "npm ci failed with exit code $LASTEXITCODE" }
    }
    node ..\scripts\node-mem-safe.mjs dist:win
    if ($LASTEXITCODE -ne 0) { throw "Safe Node desktop build/packaging failed with exit code $LASTEXITCODE" }
} finally {
    Pop-Location
    Remove-Item -Recurse -Force $TempDir -ErrorAction SilentlyContinue
}

Write-Host "[3/3] Publishing single release installer & SHA-256 checksums..."
New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null

# Remove obsolete legacy/duplicate installers before publishing the single validated setup EXE
Get-ChildItem (Join-Path $ReleaseDir "*") -Include "*.exe","*.msi","checksums.txt" -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue

$SetupSrc = Join-Path $DesktopDir "dist-electron\VDart-Companion-Setup-x64.exe"
if (-not (Test-Path $SetupSrc)) {
    throw "Expected installer not found at $SetupSrc"
}
$SetupDest = Join-Path $ReleaseDir "VDart-Companion-Setup-x64.exe"
Copy-Item $SetupSrc $SetupDest -Force

$hash = (Get-FileHash $SetupDest -Algorithm SHA256).Hash.ToLower()
"$hash  VDart-Companion-Setup-x64.exe" | Set-Content (Join-Path $ReleaseDir "SHA256SUMS.txt") -Encoding UTF8
Write-Host "Release build complete! Installer: $SetupDest (SHA256: $hash)"
