# One-time setup + build for the Wokwi VS Code extension (ECOSMART RWANDA).
#   powershell -ExecutionPolicy Bypass -File .\setup_vscode_wokwi.ps1
# Installs arduino-cli (if missing), the ESP32 core and the libraries, then builds all four Wokwi projects.
# Safe to run again: steps that are already done are skipped quickly.
$ErrorActionPreference = "Stop"

function Refresh-Path {
    $env:Path = [Environment]::GetEnvironmentVariable("Path", "Machine") + ";" + [Environment]::GetEnvironmentVariable("Path", "User")
}

Write-Host "1/4 arduino-cli" -ForegroundColor Cyan
if (-not (Get-Command arduino-cli -ErrorAction SilentlyContinue)) {
    winget install --id ArduinoSA.CLI -e --accept-source-agreements --accept-package-agreements
    Refresh-Path
}
if (-not (Get-Command arduino-cli -ErrorAction SilentlyContinue)) { throw "arduino-cli was not found after installing. Close this terminal, open a new one and run the script again." }
arduino-cli version

Write-Host "2/4 ESP32 board package (large download the first time)" -ForegroundColor Cyan
$url = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"
arduino-cli config init --overwrite | Out-Null
arduino-cli config add board_manager.additional_urls $url
arduino-cli core update-index
arduino-cli core install esp32:esp32
if ($LASTEXITCODE -ne 0) { throw "ESP32 core install failed (network?). Run the script again to resume." }

Write-Host "3/4 Libraries" -ForegroundColor Cyan
arduino-cli lib install MQTT ArduinoJson "DHT sensor library" "Adafruit Unified Sensor"
if ($LASTEXITCODE -ne 0) { throw "Library install failed. Run the script again." }

Write-Host "4/4 Building the Wokwi projects" -ForegroundColor Cyan
& (Join-Path $PSScriptRoot "build_vscode.ps1")

Write-Host ""
Write-Host "Done. Open a project's diagram.json in VS Code and press the green Play button." -ForegroundColor Green
Write-Host "(Licence: F1 > 'Wokwi: Request a New License' if VS Code shows INVALID LICENSE.)" -ForegroundColor Green
