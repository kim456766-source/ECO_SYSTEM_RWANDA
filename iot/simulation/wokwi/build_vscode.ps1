# Builds the Wokwi projects for the Wokwi VS Code extension (creates <project>\build\sketch.ino.bin / .elf).
#   .\build_vscode.ps1                              # all four projects
#   .\build_vscode.ps1 household_non_perishable     # only one
#   .\build_vscode.ps1 bins                         # all per-bin projects (bins\*)
#   .\build_vscode.ps1 bins\BIN-000013_main_perishable   # one bin
# Needs arduino-cli with the esp32:esp32 core and the libraries from libraries.txt installed.
param([string]$Project = "", [switch]$Force)  # -Force rebuilds projects that are already up to date
$ErrorActionPreference = "Stop"
$projects = if ($Project -eq "bins") {
    Get-ChildItem (Join-Path $PSScriptRoot "bins") -Directory | ForEach-Object { "bins\" + $_.Name }
} elseif ($Project) { @($Project) } else { @("all_bins_gateway", "household_perishable", "household_non_perishable", "main_perishable", "main_non_perishable") }
foreach ($p in $projects) {
    $dir = Join-Path $PSScriptRoot $p
    $bin = Join-Path $dir "build\sketch.ino.bin"
    $newest = (Get-ChildItem $dir -File | Where-Object { $_.Extension -in ".ino", ".h" } | Sort-Object LastWriteTime -Descending | Select-Object -First 1).LastWriteTime
    if (-not $Force -and (Test-Path $bin) -and (Get-Item $bin).LastWriteTime -gt $newest) {
        Write-Host "--- $p is up to date (skipped)" -ForegroundColor DarkGray
        continue
    }
    # arduino-cli wants the .ino named like its folder, so build from a temporary "sketch" folder
    $tmpRoot = Join-Path $env:TEMP "ecosmart_wokwi_build"
    $tmp = Join-Path $tmpRoot "sketch"
    Remove-Item -Recurse -Force $tmpRoot -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force $tmp | Out-Null
    Get-ChildItem $dir -File | Where-Object { $_.Extension -in ".ino", ".h" } | Copy-Item -Destination $tmp
    Write-Host "=== Building $p ===" -ForegroundColor Cyan
    arduino-cli compile --fqbn esp32:esp32:esp32 --output-dir (Join-Path $dir "build") $tmp
    if ($LASTEXITCODE -ne 0) { throw "Build failed for $p" }
    Write-Host "OK -> $p\build\sketch.ino.bin" -ForegroundColor Green
}
