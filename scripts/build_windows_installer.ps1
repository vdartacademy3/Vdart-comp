<#
.SYNOPSIS
Builds the VDart Companion (VCamp) Windows executable, NSIS installer (.exe), and MSI installer cleanly.
#>
param(
    [string]$ApiBaseUrl = $env:VITE_API_BASE_URL
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DesktopDir = Join-Path $RepoRoot "desktop"
$ReleaseDir = Join-Path $RepoRoot "release"

if (-not $ApiBaseUrl -and $env:VCAMP_API_BASE_URL) {
    $ApiBaseUrl = $env:VCAMP_API_BASE_URL
}

if ($ApiBaseUrl) {
    if ($ApiBaseUrl -match "localhost|127\.0\.0\.1") {
        Write-Warning "Building installer with local development API URL: $ApiBaseUrl"
    }
    $env:VITE_API_BASE_URL = $ApiBaseUrl
    $env:VITE_BACKEND_URL = $ApiBaseUrl
}

Write-Host "Installing desktop dependencies & building production Tauri installers..."
Push-Location $DesktopDir
try {
    npm ci
    npm run tauri build
} finally {
    Pop-Location
}

New-Item -ItemType Directory -Force -Path $ReleaseDir | Out-Null
$BundleRoot = Join-Path $DesktopDir "src-tauri\target\release"

$MainExe = Join-Path $BundleRoot "vcamp-desktop.exe"
if (Test-Path $MainExe) {
    Copy-Item $MainExe (Join-Path $ReleaseDir "VDart-Companion.exe") -Force
}

$NsisDir = Join-Path $BundleRoot "bundle\nsis"
if (Test-Path $NsisDir) {
    Get-ChildItem $NsisDir -Filter "*.exe" | ForEach-Object {
        Copy-Item $_.FullName (Join-Path $ReleaseDir "VDart-Companion-Setup.exe") -Force
    }
}

$MsiDir = Join-Path $BundleRoot "bundle\msi"
if (Test-Path $MsiDir) {
    Get-ChildItem $MsiDir -Filter "*.msi" | ForEach-Object {
        Copy-Item $_.FullName (Join-Path $ReleaseDir "VDart-Companion-Setup.msi") -Force
    }
}

$Checksums = @()
Get-ChildItem (Join-Path $ReleaseDir "*") -Include "*.exe","*.msi" -File | ForEach-Object {
    $hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
    $Checksums += "$hash  $($_.Name)"
}
$Checksums | Set-Content (Join-Path $ReleaseDir "checksums.txt") -Encoding UTF8
Write-Host "Build artifacts copied to $ReleaseDir"
