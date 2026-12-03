# BART test in one go (camera on USB-C).
#
#   powershell -ExecutionPolicy Bypass -File .\tools\bart_test.ps1              # 5 saved messages, PLU 75420
#   powershell -ExecutionPolicy Bypass -File .\tools\bart_test.ps1 -Send 0      # only watch, press Quick Send on the Digi
#   powershell -ExecutionPolicy Bypass -File .\tools\bart_test.ps1 -Send 3 -Plu 75420
#
# It checks everything that went wrong before, fixes what it can, then shows each message and its
# result LIVE, the moment BART decides. (Photos: run -Action sync afterwards.)
param(
    [int]$Send = 5,
    [string]$Plu = "75420"
)

$ErrorActionPreference = "Continue"
$CameraIp = "172.16.193.243"
$DigiIp = "172.16.193.242"
$Deploy = Join-Path $PSScriptRoot "camera_deploy.ps1"

function Camera([string]$command) {
    (& oakctl adb shell $command 2>&1 | ForEach-Object { "$_" } |
        Where-Object { $_ -notmatch "Oakctl v|self-update" }) -join "`n"
}

function Step([string]$text) { Write-Host ""; Write-Host "== $text" -ForegroundColor Cyan }

# 1. A leftover Android setting made every camera command look for a device that is not there.
Remove-Item Env:ANDROID_SERIAL -ErrorAction SilentlyContinue

Step "1/4 Camera over USB-C"
# Admin rights on the camera are needed to set its network address. After every camera restart
# they are off again; switching them on briefly drops the USB connection, so wait and retry.
& oakctl adb root 2>&1 | Out-Null
$answers = $false
foreach ($try in 1..5) {
    Start-Sleep -Seconds 3
    if ((Camera "echo CAMERA_OK") -match "CAMERA_OK") { $answers = $true; break }
}
if (-not $answers) {
    Write-Host "STOPPED: the camera does not answer. Check the USB-C cable, then run: oakctl list" -ForegroundColor Red
    exit 1
}
if ((Camera "id -u").Trim() -ne "0") {
    Write-Host "Note: no admin rights on the camera; setting the address may fail." -ForegroundColor Yellow
}
Write-Host "Camera answers." -ForegroundColor Green

Step "2/4 Camera network address ($CameraIp)"
if ((Camera "ip -4 addr show eth0") -notmatch [regex]::Escape($CameraIp)) {
    Write-Host "Address missing (the camera restarted). Setting it again..." -ForegroundColor Yellow
    $answer = Camera "ip link set eth0 up; ip addr add $CameraIp/24 dev eth0"
    if ($answer) { Write-Host "  camera said: $answer" -ForegroundColor DarkGray }
}
if ((Camera "ip -4 addr show eth0") -notmatch [regex]::Escape($CameraIp)) {
    Write-Host "STOPPED: could not set $CameraIp on the camera." -ForegroundColor Red
    Write-Host ("Camera network now:`n" + (Camera "ip -4 addr show")) -ForegroundColor DarkGray
    exit 1
}
Write-Host "Address OK." -ForegroundColor Green
# The Digi may ignore pings (Windows firewall), so look at what matters: its connections to BART.
if ((Camera "netstat -tn") -match ([regex]::Escape($DigiIp) + ":\d+\s+ESTABLISHED")) {
    Write-Host "Digi ($DigiIp) is connected to BART." -ForegroundColor Green
} elseif ((Camera "ping -c 1 -W 2 $DigiIp") -match "1 packets received") {
    Write-Host "Digi ($DigiIp) is on the network, not connected to BART yet (it connects when it sends)." -ForegroundColor Yellow
} else {
    Write-Host "Digi ($DigiIp) is not connected to BART and does not answer a ping (it may block pings)." -ForegroundColor Yellow
}

Step "3/4 BART running"
$status = (& powershell -ExecutionPolicy Bypass -File $Deploy -Action status 2>&1) -join "`n"
if ($status -match "NOT running") {
    Write-Host "BART was not running. Starting it..." -ForegroundColor Yellow
    & powershell -ExecutionPolicy Bypass -File $Deploy -Action start | Out-Host
    Start-Sleep -Seconds 15
}
# BART needs up to a minute after starting (camera pipeline) before it listens for the Digi.
$listening = $false
foreach ($try in 1..12) {
    if ((Camera "netstat -tln") -match ":7000") { $listening = $true; break }
    if ($try -eq 1) { Write-Host "Waiting for BART to listen on port 7000 (up to 1 minute)..." -ForegroundColor Yellow }
    Start-Sleep -Seconds 5
}
if (-not $listening) {
    Write-Host "STOPPED: BART is not listening on port 7000. Last lines of its log:" -ForegroundColor Red
    Write-Host (Camera "tail -n 25 /data/bart/data/bart.log") -ForegroundColor DarkGray
    exit 1
}
Write-Host "BART is running and listening." -ForegroundColor Green

Step "4/4 Test"
if ($Send -gt 0) {
    Write-Host "Put the pack of PLU $Plu still under the camera (the price on its label must match the message)." -ForegroundColor White
    Read-Host "Press Enter when the pack is in place"
    & powershell -ExecutionPolicy Bypass -File $Deploy -Action live -Send $Send -Plu $Plu
} else {
    Write-Host "Put the pack under the camera and press Quick Send on the Digi." -ForegroundColor White
    & powershell -ExecutionPolicy Bypass -File $Deploy -Action live
}
