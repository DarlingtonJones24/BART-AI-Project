# Put BART on the OAK4 camera and run it there - no internet needed on the camera.
#
# The laptop does the downloading (over its own Wi-Fi) and copies everything to
# the camera over the USB-C cable. The laptop does NOT need to be on the line
# network. Afterwards the Digi sends to the camera (172.16.193.243:7000) and the
# camera takes the photo and decides by itself.
#
# Run from the LabelIntegration folder:
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action check
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action deploy
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action status
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action logs      (Ctrl+C to stop watching)
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action results   (copies photos + results to the laptop)
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action sync      (LIVE: every new result to camera_results\live, Ctrl+C to stop)
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action settings  (after editing deploy\camera\bart.env)
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action diag      (memory, disk, what stopped BART)
#   ... -Action start | stop | restart
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action sync -Send 5 -Plu 75420
#        (test WITHOUT the Digi: re-sends an earlier real Digi message of that PLU
#         5 times and shows each message and its result in this window)
#   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action live [-Send 5 -Plu 75420]
#        (REAL-TIME: each message and its result appear the moment BART decides;
#         nothing is copied, so it never falls behind. Use sync to copy photos/files.)
#
# deploy options:
#   -SkipCatalog   use the existing catalog\ folder (no World View export)
#   -SkipWheels    do not download/install Python packages again (code-only update)

param(
    [ValidateSet("check", "deploy", "start", "stop", "restart", "status", "logs", "results", "settings", "diag", "sync", "live")]
    [string]$Action = "status",
    [switch]$SkipCatalog,
    [switch]$SkipWheels,
    [int]$Send = 0,
    [string]$Plu = "",
    [string]$RemoteBase = "/data/bart"
)

$ErrorActionPreference = "Continue"

# A leftover ANDROID_SERIAL (e.g. from Android Studio) makes adb look for a
# device that is not connected ("device '...' not found"). The camera is the
# only adb device BART uses, so ignore that setting in this script.
Remove-Item Env:ANDROID_SERIAL -ErrorAction SilentlyContinue
$Project = Split-Path -Parent $PSScriptRoot
$Python = Join-Path (Split-Path -Parent $Project) ".venv\Scripts\python.exe"
$DeployDir = Join-Path $Project "deploy"
$CameraDir = Join-Path $DeployDir "camera"

function Write-Step([string]$text) { Write-Host ""; Write-Host "=== $text ===" -ForegroundColor Cyan }
function Fail([string]$text) { Write-Host ""; Write-Host "STOPPED: $text" -ForegroundColor Red; exit 1 }

function Invoke-Camera([string]$command) {
    # Runs a shell command on the camera; returns its output lines.
    $output = & oakctl adb shell $command 2>&1 | ForEach-Object { "$_" }
    return $output | Where-Object { $_ -notmatch "Oakctl v[0-9.]+ is now available|oakctl self-update" }
}

function Copy-ToCamera([string]$local, [string]$remote) {
    & oakctl adb push "$local" "$remote" 2>&1 | ForEach-Object { "$_" } |
        Where-Object { $_ -notmatch "is now available|self-update" } | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "Copying $local to the camera failed." }
}

function Connect-Camera {
    if (-not (Get-Command oakctl -ErrorAction SilentlyContinue)) {
        Fail "oakctl is not installed or not on PATH."
    }
    & oakctl adb root 2>&1 | Out-Null
    Start-Sleep -Seconds 3
    $answer = (Invoke-Camera "echo CAMERA_OK") -join " "
    if ($answer -notmatch "CAMERA_OK") {
        Fail "The camera does not answer over USB-C. Check the USB-C cable, then run: oakctl list"
    }
    Write-Host "Camera connected over USB-C."
}

function Get-CameraInfo {
    Invoke-Camera "mkdir -p $RemoteBase/camera" | Out-Null
    Copy-ToCamera (Join-Path $CameraDir "camera_check.py") "$RemoteBase/camera/camera_check.py"
    $lines = Invoke-Camera "python3 $RemoteBase/camera/camera_check.py"
    $json = $lines | Where-Object { $_.Trim().StartsWith("{") } | Select-Object -Last 1
    if (-not $json) {
        Fail ("The camera could not run Python 3. Output: " + ($lines -join " "))
    }
    return $json | ConvertFrom-Json
}

function Show-CameraInfo($info) {
    Write-Host ("Python on camera : {0} ({1}, {2})" -f $info.python, $info.machine, $info.glibc)
    Write-Host ("Free space       : /data {0} MB, /tmp {1} MB" -f $info.free_mb.'/data', $info.free_mb.'/tmp')
    foreach ($name in "depthai", "depthai_nodes", "numpy", "PIL", "cv2") {
        $version = $info.modules.$name
        if ($version) { Write-Host ("  {0,-14} {1}" -f $name, $version) }
        else { Write-Host ("  {0,-14} not installed (deploy installs it)" -f $name) }
    }
}

function Invoke-BartScript([string]$action) {
    Invoke-Camera "sh $RemoteBase/camera/bart.sh $action" | Out-Host
}

switch ($Action) {

    "check" {
        Connect-Camera
        $info = Get-CameraInfo
        Show-CameraInfo $info
        if ($info.free_mb.'/data' -ne $null -and $info.free_mb.'/data' -lt 1500) {
            Write-Host "WARNING: less than 1.5 GB free on /data." -ForegroundColor Yellow
        }
    }

    "deploy" {
        if (-not (Test-Path $Python)) { Fail "Laptop Python not found: $Python" }

        Write-Step "1/7 Camera"
        Connect-Camera
        $info = Get-CameraInfo
        Show-CameraInfo $info
        if ($info.free_mb.'/data' -eq $null) {
            Fail "The camera has no /data folder. Run again with -RemoteBase /tmp/bart for a test (not kept after restart)."
        }

        Write-Step "2/7 Python packages for the camera"
        $wheelDir = Join-Path $DeployDir ("wheels\cp" + $info.cp)
        if ($SkipWheels) {
            Write-Host "Skipped (-SkipWheels)."
        } else {
            # Same depthai versions as on the laptop, where BART was tested.
            $versions = & $Python -c "import depthai, depthai_nodes; print(depthai.__version__); print(depthai_nodes.__version__)"
            if ($LASTEXITCODE -ne 0 -or $versions.Count -lt 2) { Fail "Could not read the depthai versions on the laptop." }
            $depthaiVersion = $versions[0].Trim()
            $nodesVersion = $versions[1].Trim()
            Write-Host "Using depthai $depthaiVersion and depthai-nodes $nodesVersion (same as the laptop)."
            if (Test-Path $wheelDir) { Remove-Item -Recurse -Force $wheelDir }
            New-Item -ItemType Directory -Force -Path $wheelDir | Out-Null
            & $Python -m pip download "depthai==$depthaiVersion" "depthai-nodes==$nodesVersion" numpy pillow `
                --only-binary=:all: --implementation cp --python-version $info.pyver `
                --platform manylinux_2_28_aarch64 --platform manylinux_2_17_aarch64 --platform manylinux2014_aarch64 `
                -d $wheelDir
            if ($LASTEXITCODE -ne 0) {
                Fail ("Downloading the packages for the camera failed. The laptop needs internet (Wi-Fi). " +
                      "If a package has no version for Python $($info.pyver) on ARM, send the error above.")
            }
            $count = (Get-ChildItem $wheelDir -Filter *.whl).Count
            Write-Host "$count package files ready."
        }

        Write-Step "3/7 Label layouts and products (catalog)"
        $catalog = Join-Path $Project "catalog"
        if ($SkipCatalog) {
            Write-Host "Skipped (-SkipCatalog)."
        } else {
            & $Python (Join-Path $Project "tools\export_catalog.py")
            if ($LASTEXITCODE -ne 0) {
                if (Test-Path (Join-Path $catalog "products.json")) {
                    Write-Host "WARNING: export failed; the existing catalog folder is used." -ForegroundColor Yellow
                } else {
                    Fail "The catalog export failed and there is no catalog folder yet (World View database needed on the laptop)."
                }
            }
        }
        if (-not (Test-Path (Join-Path $catalog "labels"))) { Fail "No catalog\labels folder: the camera would reject every pack." }

        Write-Step "4/7 Packing BART"
        $bundle = Join-Path $DeployDir "bundle"
        if (Test-Path $bundle) { Remove-Item -Recurse -Force $bundle }
        New-Item -ItemType Directory -Force -Path (Join-Path $bundle "src"), (Join-Path $bundle "XML_map") | Out-Null
        Copy-Item (Join-Path $Project "src\*.py") (Join-Path $bundle "src")
        Copy-Item (Join-Path $Project "XML_map\XML_data.xml") (Join-Path $bundle "XML_map")
        Copy-Item -Recurse (Join-Path $Project "app") (Join-Path $bundle "app")
        Copy-Item -Recurse $catalog (Join-Path $bundle "catalog")
        Copy-Item -Recurse $CameraDir (Join-Path $bundle "camera")
        Copy-Item -Recurse (Join-Path $Project "web") (Join-Path $bundle "web")

        Write-Step "5/7 Copying to the camera ($RemoteBase)"
        Invoke-Camera "sh $RemoteBase/camera/bart.sh stop 2>/dev/null; rm -rf $RemoteBase/src $RemoteBase/app $RemoteBase/catalog $RemoteBase/XML_map $RemoteBase/camera $RemoteBase/web; mkdir -p $RemoteBase" | Out-Null
        foreach ($item in Get-ChildItem $bundle) {
            Copy-ToCamera $item.FullName "$RemoteBase/"
        }
        # Windows line endings would break the shell scripts on the camera.
        Invoke-Camera "for f in $RemoteBase/camera/bart.sh $RemoteBase/camera/bart.env; do tr -d '\r' < `$f > `$f.tmp && mv `$f.tmp `$f; done" | Out-Null
        # The old test listener (listen7000.py) must not keep port 7000 busy.
        Invoke-Camera "sh $RemoteBase/camera/bart.sh free-port" | Out-Host
        if (-not $SkipWheels) {
            Invoke-Camera "rm -rf $RemoteBase/wheels; mkdir -p $RemoteBase/wheels" | Out-Null
            foreach ($wheel in Get-ChildItem $wheelDir -Filter *.whl) {
                Copy-ToCamera $wheel.FullName "$RemoteBase/wheels/"
            }
        }

        Write-Step "6/7 Installing packages on the camera (offline)"
        if (-not $SkipWheels) {
            Invoke-Camera "python3 $RemoteBase/camera/install_wheels.py $RemoteBase/wheels $RemoteBase/pylib" | Out-Host
        }
        $verify = Invoke-Camera "sh $RemoteBase/camera/bart.sh verify"
        $verify | Out-Host
        if (($verify -join " ") -notmatch "VERIFY_OK") { Fail "BART's packages do not load on the camera (see above)." }

        Write-Step "7/7 Starting BART on the camera"
        Invoke-BartScript "start"
        Start-Sleep -Seconds 20
        Invoke-BartScript "status"
        Write-Host ""
        Write-Host "BART runs on the camera. The Digi sends to 172.16.193.243 port 7000." -ForegroundColor Green
        Write-Host "Watch it:      powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action logs"
        Write-Host "Get results:   powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action results"
    }

    "settings" {
        Connect-Camera
        Copy-ToCamera (Join-Path $CameraDir "bart.env") "$RemoteBase/camera/bart.env"
        Invoke-Camera "tr -d '\r' < $RemoteBase/camera/bart.env > $RemoteBase/camera/bart.env.tmp && mv $RemoteBase/camera/bart.env.tmp $RemoteBase/camera/bart.env" | Out-Null
        Invoke-BartScript "restart"
    }

    "results" {
        Connect-Camera
        $stamp = Get-Date -Format "yyyy-MM-dd_HH-mm-ss"
        $target = Join-Path $Project ("camera_results\" + $stamp)
        New-Item -ItemType Directory -Force -Path $target | Out-Null
        Write-Host "Copying photos and results from the camera ..."
        foreach ($item in "test_results", "output1", "output2", "bart.log") {
            $exists = (Invoke-Camera "[ -e $RemoteBase/data/$item ] && echo YES") -join " "
            if ($exists -notmatch "YES") {
                Write-Host "  $item : not on the camera yet (no pack checked since the last start?)"
                continue
            }
            & oakctl adb pull "$RemoteBase/data/$item" "$target" 2>&1 | ForEach-Object { "$_" } |
                Where-Object { $_ -notmatch "is now available|self-update" } | Out-Host
        }
        $photos = @(Get-ChildItem $target -Recurse -Filter *.jpg -ErrorAction SilentlyContinue)
        Write-Host ""
        Write-Host "Results copied to: $target" -ForegroundColor Green
        Write-Host "$($photos.Count) photo(s):"
        $photos | Sort-Object LastWriteTime | ForEach-Object { Write-Host ("  " + $_.FullName.Substring($target.Length + 1)) }
        if ($photos.Count -gt 0) { Invoke-Item $target }
    }

    "sync" {
        # Live copy over USB-C: every few seconds, new photos and results go
        # from the camera to camera_results\live, and each pack's result is
        # shown here. The laptop does not need the line network.
        Connect-Camera
        $live = Join-Path $Project "camera_results\live"
        $capturesLocal = Join-Path $live "captures"
        New-Item -ItemType Directory -Force -Path $capturesLocal | Out-Null
        $remote = "$RemoteBase/data/test_results"
        $incoming = Join-Path $live ".incoming"
        New-Item -ItemType Directory -Force -Path $incoming | Out-Null
        $folder = Get-Item $incoming -Force
        $folder.Attributes = $folder.Attributes -bor [System.IO.FileAttributes]::Hidden
        $locked = New-Object System.Collections.Generic.HashSet[string]
        # Results are read from the fresh copies (never locked by Excel).
        $resultsCsv = Join-Path $incoming "results_log.csv"
        $eventsCsv = Join-Path $incoming "events_log.csv"
        $messagesTxt = Join-Path $incoming "messages_log.txt"
        $seenResults = 0
        $seenEvents = 0
        $seenMessages = 0
        if (Test-Path $messagesTxt) { $seenMessages = @(Get-Content $messagesTxt).Count }
        if (Test-Path $resultsCsv) { $seenResults = @(Get-Content $resultsCsv).Count }
        if (Test-Path $eventsCsv) { $seenEvents = @(Get-Content $eventsCsv).Count }
        Write-Host "Live copy to: $live" -ForegroundColor Cyan
        Write-Host "Every new pack result appears below. Press Ctrl+C to stop (BART keeps running on the camera)."
        $firstPass = $true
        while ($true) {
            $answer = (Invoke-Camera "echo CAMERA_OK") -join " "
            if ($answer -notmatch "CAMERA_OK") {
                Write-Host "Camera not reachable over USB-C; trying again in 10 s ..." -ForegroundColor Yellow
                Start-Sleep -Seconds 10
                continue
            }
            # New photo/crop folders (one per pack).
            foreach ($name in (Invoke-Camera "ls -1 $remote/captures 2>/dev/null")) {
                $folder = "$name".Trim()
                if (-not $folder -or $folder -match "No such file|cannot access") { continue }
                if (-not (Test-Path (Join-Path $capturesLocal $folder))) {
                    & oakctl adb pull "$remote/captures/$folder" "$capturesLocal" 2>&1 | Out-Null
                }
            }
            # Copy the logs into a hidden folder first and show results from
            # there. Then a log that is open in Excel (locked) can never hide
            # a result: only the copy in camera_results\live waits.
            foreach ($file in "results_log.csv", "events_log.csv", "messages_log.txt") {
                & oakctl adb pull "$remote/$file" "$incoming" 2>&1 | Out-Null
                $fresh = Join-Path $incoming $file
                if (Test-Path $fresh) {
                    try {
                        Copy-Item $fresh (Join-Path $live $file) -Force -ErrorAction Stop
                        $locked.Remove($file) | Out-Null
                    } catch {
                        if ($locked.Add($file)) {
                            Write-Host ""
                            Write-Host ("NOTE: camera_results\live\{0} is open in another program (Excel?). Results still appear here; close it to update that file." -f $file) -ForegroundColor Yellow
                        }
                    }
                }
            }
            # First round: results that were already on the camera are copied
            # but not shown, so only packs checked from now on appear below.
            if ($firstPass) {
                $firstPass = $false
                $oldResults = 0
                $oldEvents = 0
                if (Test-Path $resultsCsv) {
                    $count = @(Get-Content $resultsCsv).Count
                    $oldResults = [Math]::Max($count - [Math]::Max($seenResults, 1), 0)
                    $seenResults = $count
                }
                if (Test-Path $eventsCsv) {
                    $count = @(Get-Content $eventsCsv).Count
                    $oldEvents = [Math]::Max($count - [Math]::Max($seenEvents, 1), 0)
                    $seenEvents = $count
                }
                if (Test-Path $messagesTxt) { $seenMessages = @(Get-Content $messagesTxt).Count }
                Write-Host ("Earlier results copied (not shown): {0} result lines, {1} rejects without a reading." -f $oldResults, $oldEvents) -ForegroundColor DarkGray
                Write-Host "Waiting for new packs ... (press quick send on the Digi)" -ForegroundColor Cyan
                if ($Send -gt 0) {
                    # Test without the Digi: re-send an earlier real Digi message.
                    Copy-ToCamera (Join-Path $CameraDir "resend_last.py") "$RemoteBase/camera/resend_last.py"
                    Write-Host ("Sending a saved Digi message {0} time(s) (one every 4 s); results follow below." -f $Send) -ForegroundColor Cyan
                    Invoke-Camera "python3 $RemoteBase/camera/resend_last.py $Send $Plu" | Out-Host
                }
            }

            # Every message BART received, exactly as the Digi sent it.
            if (Test-Path $messagesTxt) {
                $lines = @(Get-Content $messagesTxt)
                if ($lines.Count -gt $seenMessages) {
                    foreach ($line in $lines[$seenMessages..($lines.Count - 1)]) {
                        Write-Host ""
                        Write-Host ("RECEIVED  " + $line) -ForegroundColor Cyan
                    }
                    $seenMessages = $lines.Count
                }
            }

            # Show new pack results (one block per photo).
            if (Test-Path $resultsCsv) {
                $lines = @(Get-Content $resultsCsv)
                if ($lines.Count -gt $seenResults) {
                    $start = [Math]::Max($seenResults, 1)
                    $rows = @($lines[$start..($lines.Count - 1)] | ForEach-Object {
                        $c = $_.Split(";")
                        [pscustomobject]@{ Run = $c[0]; Photo = $c[1]; Label = $c[2]; Field = $c[3];
                                           Expected = $c[4]; Read = $c[5]; Match = $c[6];
                                           Approved = $c[10]; Status = $c[11] }
                    })
                    foreach ($group in ($rows | Group-Object Run, Photo)) {
                        $first = $group.Group[0]
                        if ($first.Approved -eq "True") { $verdict = "APPROVED"; $color = "Green" }
                        else { $verdict = "REJECTED"; $color = "Red" }
                        Write-Host ""
                        Write-Host ("{0}  photo {1}  label {2}:  {3}  ({4})" -f (Get-Date -Format "HH:mm:ss"), $first.Photo, $first.Label, $verdict, $first.Status) -ForegroundColor $color
                        foreach ($row in $group.Group) {
                            if ($row.Match -eq "True") { $mark = "OK " } else { $mark = "BAD" }
                            Write-Host ("   {0} {1,-18} expected {2,-10} read {3}" -f $mark, $row.Field, $row.Expected, $row.Read)
                        }
                    }
                    $seenResults = $lines.Count
                }
            }
            # Rejects without an OCR result (no label, no frame, unknown product ...).
            if (Test-Path $eventsCsv) {
                $lines = @(Get-Content $eventsCsv)
                if ($lines.Count -gt $seenEvents) {
                    $start = [Math]::Max($seenEvents, 1)
                    foreach ($line in $lines[$start..($lines.Count - 1)]) {
                        $c = $line.Split(";")
                        Write-Host ""
                        Write-Host ("{0}  PLU {1}:  {2}  - {3}" -f (Get-Date -Format "HH:mm:ss"), $c[2], $c[1], $c[4]) -ForegroundColor Red
                    }
                    $seenEvents = $lines.Count
                }
            }
            Start-Sleep -Seconds 5
        }
    }

    "live" {
        # One open connection that streams BART's own log: a result shows the moment BART decides.
        # (sync copies files every few seconds, which falls behind and adds load on the camera.)
        Connect-Camera
        if ($Send -gt 0) {
            Copy-ToCamera (Join-Path $CameraDir "resend_last.py") "$RemoteBase/camera/resend_last.py"
            $sendCommand = "sleep 2; python3 $RemoteBase/camera/resend_last.py $Send $Plu"
            Start-Job -ScriptBlock { param($c) & oakctl adb shell $c 2>&1 | Out-Null } -ArgumentList $sendCommand | Out-Null
            Write-Host ("Sending a saved Digi message {0} time(s), one every 4 s." -f $Send) -ForegroundColor Cyan
        }
        Write-Host "LIVE results. Press Quick Send on the Digi. Ctrl+C stops watching (BART keeps running)." -ForegroundColor Cyan
        $wanted = @("Plu_Number", "Plu_Name", "Pack_Price", "Nominal_Weight", "Best_Before_Date", "Labeller1")
        & oakctl adb shell "tail -n 0 -f $RemoteBase/data/bart.log" 2>&1 | ForEach-Object {
            $line = "$_"
            $time = Get-Date -Format "HH:mm:ss"
            if ($line -match "^Message from .*?: <\w+> (?<fields>\{.*\})$") {
                $fields = $Matches.fields
                $parts = foreach ($key in $wanted) {
                    if ($fields -match ("'" + $key + "': '(?<v>[^']*)'")) { "{0}={1}" -f $key, $Matches.v }
                }
                Write-Host ""
                Write-Host ("{0}  RECEIVED  {1}" -f $time, ($parts -join "  ")) -ForegroundColor Cyan
            }
            elseif ($line -match "^(?<f>[A-Za-z][A-Za-z ]+): expected=(?<e>'[^']*'|None), found=(?<v>'[^']*'|None)$") {
                $expected = $Matches.e.Trim("'"); $found = $Matches.v.Trim("'")
                $ok = $expected -eq $found
                Write-Host ("   {0} {1,-18} expected {2,-10} read {3}" -f ($(if ($ok) { "OK " } else { "BAD" })), $Matches.f, $expected, $found) `
                    -ForegroundColor $(if ($ok) { "Gray" } else { "Yellow" })
            }
            elseif ($line -match "^Final label result: (?<r>.*)$") {
                $result = $Matches.r
                $color = if ($result -match "^APPROVED") { "Green" } elseif ($result -match "^NOT VERIFIED") { "Yellow" } else { "Red" }
                Write-Host ("{0}  {1}" -f $time, $result) -ForegroundColor $color
            }
            elseif ($line -match "^REJECT \(test mode, signal not sent\): (?<why>.*)$") {
                Write-Host ("{0}  REJECT: {1}" -f $time, $Matches.why) -ForegroundColor Red
            }
            elseif ($line -match "^Waiting for the rest of a message|^Ignored data|^Connection from .* (closed|lost)") {
                Write-Host ("{0}  {1}" -f $time, $line) -ForegroundColor Yellow
            }
            elseif ($line -match "ignored: it has no label values|cannot receive|Traceback|Error") {
                Write-Host ("{0}  {1}" -f $time, $line) -ForegroundColor DarkGray
            }
        }
    }

    "logs" {
        Write-Host "Live BART log from the camera. Press Ctrl+C to stop watching (BART keeps running)."
        & oakctl adb shell "sh $RemoteBase/camera/bart.sh logs"
    }

    default {
        # start | stop | restart | status | diag
        Connect-Camera
        Invoke-BartScript $Action
    }
}
