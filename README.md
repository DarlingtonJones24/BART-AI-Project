# BART Label Integration

BART checks the label on every meat pack. When the Digi labeller sends a pack
message, BART takes a photo of the pack, reads the label and approves the pack
only if every value matches. Anything it cannot verify is rejected.

**The program is `src\BART_Software.py`** (version 11, 17-11-2026).

## Folder structure

```
LabelIntegration\
├── src\                    Program code
│   ├── BART_Software.py    THE program: receiver, camera, OCR, checks, results
│   ├── product_catalog.py  Completes the Digi message per PLU (label, best-before, €/kg)
│   ├── get_label.py        Label layouts from World View (SQL) or the catalog folder
│   ├── fill_label.py       Maps message values to label fields (used by BART)
│   ├── parse_event.py      Reads fields from an XML message
│   ├── app_log.py          Writes log messages (used by get_label)
│   └── inspect_label.py    Manual tool: show/compare a label layout XML
├── tools\
│   ├── export_catalog.py   World View -> catalog\ folder (for BART on the camera)
│   ├── camera_deploy.ps1   Puts BART on the camera and runs it there (no internet on the camera)
│   ├── send_test.ps1       Sends a test pack message to BART
│   ├── summarize_results.py  Score table from test_results\results_log.csv
│   └── cleanup_project.ps1 The script that made this folder clean
├── app\                    AI models for the OAK camera (YOLO detector, PaddleOCR)
├── XML_map\XML_data.xml    Start-up label layout (BART loads it at start)
├── catalog\                Made by export_catalog.py (products.json, labels\*.xml)
├── deploy\camera\          Scripts that run ON the camera (start/stop, settings, offline install)
├── oakapp.toml             Official camera app definition (needs internet once to build)
├── requirements-camera.txt Python packages for the camera app
├── .oakappignore           Files left out of the camera app
├── Samples\                Example messages (Omega / World View / Digi)
├── reference\              Previous intern's vision model + the original program
├── notes\                  Documents
├── test_results\           results_log.csv, events_log.csv, photos/crops per capture
├── output\  output1\  output2\   Generated at run time (latest label, photo, result)
├── run.cmd                 Starts Python from the project's .venv
└── requirements.txt        Packages for the laptop (includes pyodbc for SQL)
```

## The Digi message

The Digi should send one message per pack with everything BART checks:

```xml
<data Plu_Number="71380" Plu_Name="Shoarmareepjes 250g BL1" Quick_Send_Event="1"
      Labeller1="45573" Weight="0.248" Unit_Price="11.96" Pack_Price="2.99"
      Best_Before_Date="23-11-26"/>
```

`Labeller1`, `Weight` (or `Weightnet`), `Pack_Price`, `Best_Before_Date` and
`Plu_Number` are required; `Unit_Price` only for products that print a price per kg.
The tag name does not matter (`<data>` or the Digi's `<Quicksend_Element_Name>`).

When the message is complete, BART uses only the message. Only when the label
name or the date is missing does BART complete it per PLU from World View's
product data (table `PLUData`, the same data Omega writes with "write PLU"):

| Needed by BART | Comes from |
|---|---|
| Weight | message `Weightnet` (or `Weight`) |
| Pack price | message `Pack_Price` |
| Label layout | catalog `Labeller1` / `Labeller2` -> layout from `Label`/`LabelFormat` |
| Best-before date | message `Pack_Date` + catalog `Best Before Date` (days) |
| Price per kg | message `Unit_Price`, else catalog `Unit Price` |

A value in the message is never replaced by the catalog. The date is only
calculated from the message's own `Pack_Date`, never from today's date.

## Run BART on the laptop

Window 1, from this folder:

```powershell
$env:BART_CAMERA_IP = "172.16.193.243"   # camera over the network (leave out for USB)
$env:BART_LOCAL_TEST_MODE = "1"          # test mode: no uploads, no reject signal
$env:BART_LABELLER_SLOT = "1"            # which Digi labeller BART checks
$env:BART_CAMERA_FPS = "10"
$env:BART_FRAMES_PER_TRIGGER = "2"
.\run.cmd src\BART_Software.py
```

Wait for `Listening for BART XML on 0.0.0.0:7000`. Stop with Ctrl+C.

Window 2, send a test message (the pack under the camera must match):

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\send_test.ps1 -Product shoarma
powershell -ExecutionPolicy Bypass -File .\tools\send_test.ps1 -Product karbonade -Count 1
.\run.cmd tools\summarize_results.py
```

`-Product shoarma` sends the real Digi format, so it tests the catalog lookup too.

## Run BART on the camera

The Digi sends to the camera (172.16.193.243:7000); the camera takes the photo and
decides by itself. The laptop is only needed to install and update, over the
**USB-C cable**: it does not have to be on the line network, and the camera does
not need internet.

```powershell
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action check     # what the camera has
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action deploy    # install + start BART
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action status
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action logs      # live log, Ctrl+C to stop watching
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action results   # photos + results -> camera_results\
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action sync      # LIVE copy -> camera_results\live
powershell -ExecutionPolicy Bypass -File .\tools\camera_deploy.ps1 -Action diag      # memory, disk, why BART stopped
```

`-Action sync` keeps running: every 5 seconds it copies new photos and results
from the camera to `camera_results\live` (over USB-C) and shows each pack's
result in green (APPROVED) or red (REJECTED) with every field.

What `deploy` does:

1. checks the camera's Python and free space;
2. downloads BART's packages for the camera on the **laptop** (Wi-Fi), the same
   depthai versions as the laptop;
3. exports label layouts and products from World View into `catalog\`;
4. copies BART, the AI models, the catalog and the packages to `/data/bart` on the camera;
5. installs the packages there without internet and checks that they load;
6. starts BART with automatic restart after an error.

Settings on the camera are in `deploy\camera\bart.env` (test mode, trigger mode,
photos kept, ...). Change them on the laptop, then run `-Action settings`.
After a code change: `-Action deploy -SkipWheels -SkipCatalog` (quick).
After products or labels change in World View: `-Action deploy -SkipWheels`.

On the camera itself (via `oakctl adb shell`): `sh /data/bart/camera/bart.sh status`
(also `start`, `stop`, `restart`, `logs`).

Notes:

* After a camera restart, start BART again with `-Action start` (automatic start at
  boot comes with the official app, `oakapp.toml`, which needs internet once to build).
* The camera's clock was wrong on 17-11-2026; dates on the labels are checked
  against the Digi message, so this only affects log times and photo names.

## Trigger: when is the photo taken?

| `BART_TRIGGER_MODE` | Photo is taken | Use |
|---|---|---|
| `message` (default) | as soon as the Digi message arrives | quick send tests; pack already under the camera |
| `sensor` | when the photo-eye under the camera sees a pack | moving line |

In **sensor** mode the photo-eye is wired to the camera's **brown wire (GPIO 27)**;
the reject output is the **yellow wire (GPIO 26)**. Messages wait in a queue and
each pack at the sensor is paired with the **oldest** waiting message:

* pack at the sensor but no message waiting -> **rejected** (`REJECTED_NO_MESSAGE`)
* message waits longer than `BART_MESSAGE_MAX_AGE` seconds -> **alarm**
  (`ALARM_MESSAGE_WITHOUT_PACK`): its pack may have passed the sensor unseen
* a message that cannot be verified is rejected when **its pack** reaches the sensor

BART handles **one pack at a time**: a new pack starts only when the previous
pack's decision is made, so values of two packs can never be mixed. Per pack
BART must be faster than the time between two packs; check the
`Frames ready after .. ms` and `time model total` lines in the log.

## How BART decides

* Every pack message ends in exactly **one** decision: approved or rejected.
* A pack is **approved only if** every field is read correctly, the readings agree,
  and the label is on the pack.
* It is **rejected** when anything is missing or uncertain: unknown product, no
  label layout, no readable photo, a processing error, OCR that does not answer
  within `BART_OCR_TIMEOUT` seconds, a missing value or a mismatch.
* The reject signal is sent **first**, before logging, photo saving or uploads,
  so it is never delayed. Photos are written in the background.
* Result statuses: `VERIFIED`, `VERIFICATION_FAILED`, `INCOMPLETE_LIVE_DATA`, `LAYOUT_ONLY`.
  Rejects without an OCR result are written to `test_results\events_log.csv`.

## Settings (environment variables)

| Variable | Default | Meaning |
|---|---|---|
| `BART_LOCAL_TEST_MODE` | off | `1` = test mode, no uploads and no reject signal |
| `BART_CAMERA_IP` | (empty) | Camera address; empty = first camera found (USB, or on the camera itself) |
| `BART_LABELLER_SLOT` | (empty) | `1` or `2`: which Digi labeller BART checks (needed when a product has two labels) |
| `BART_CATALOG_DIR` | (empty) | Catalog folder; empty = read the World View database |
| `BART_USE_CATALOG` | 1 | `0` = do not complete messages from the catalog |
| `BART_DEFAULT_LABEL` | (empty) | Testing only: label name when nothing else gives one |
| `BART_DATA_DIR` | project folder | Where photos, results and logs are written |
| `BART_KEEP_CAPTURES` | 300 | Newest capture folders kept in test_results\captures |
| `BART_UPLOAD_HOST` / `_PORT` | off / 9999 | Result ZIP upload; off when no host is set |
| `BART_SQL_SERVER` / `_DATABASE` | localhost\SQLEXPRESS / WorldView | World View database |
| `BART_TRIGGER_MODE` | message | `message` or `sensor` (see "Trigger") |
| `BART_MESSAGE_MAX_AGE` | 20 | Sensor mode: seconds a message may wait for its pack |
| `BART_MAX_PENDING_MESSAGES` | 20 | Sensor mode: messages that may wait at the same time |
| `BART_SENSOR_DEBOUNCE_MS` | 200 | Ignore extra sensor pulses within this time |
| `BART_REJECT_PULSE_MS` | 50 | Length of the reject pulse on the yellow wire |
| `BART_CAMERA_FPS` | 5 | Camera frames per second (camera app: 10) |
| `BART_FRAMES_PER_TRIGGER` | 2 | New camera frames to look at per pack |
| `BART_OCR_TIMEOUT` | 5 | Seconds to wait for OCR before rejecting the pack |
| `BART_SAVE_PHOTOS` | all (test) / rejects | `all` or `rejects` (rejected packs + a sample of approved) |
| `BART_SAMPLE_APPROVED` | 50 | In `rejects` mode keep 1 in N approved photos |
| `BART_LABEL_CACHE_SECONDS` | 300 | How long a layout read from the database is reused |
| `BART_CAMERA_FOCUS` / `_EXPOSURE_US` / `_ISO` | 135 / 1600 / 400 | Camera settings |
| `BART_UPRIGHT_ONLY` | 1 | Read the label only the right way up |
| `BART_CROP_FROM_DETECTION` | 1 | Crop fields from the AI-detected boxes |
| `BART_STRAIGHTEN` | 1 | Straighten slanted crops |
| `BART_POSITION_MODE` | inside_package | `legacy` = old fixed-ratio position check |
| `BART_POSITION_TOLERANCE` | 0.05 | Margin for the position check |

## Test results (13-11-2026, version 8)

| Test | Captures | Approved | Wrongly approved |
|---|---|---|---|
| Rib Karbonade, pack still | 20 | 20 | 0 |
| Rib Karbonade, pack turned | 2 | 2 | 0 |
| Boomstammetjes, pack still | 10 | 10 | 0 |
| Wrong product under camera | 10 | 0 (correct) | 0 |

Version 10 was tested with a simulated camera (message mode, sensor mode, rejects,
alarms, photo policy). Not yet tested on hardware: the photo-eye, 10 fps, moving belt
at line speed, other label layouts, BART running on the camera.
