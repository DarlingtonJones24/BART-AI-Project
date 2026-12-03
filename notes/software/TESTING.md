# How to test BART

## What the test tools do

* Every capture is logged to `test_results\results_log.csv` (one row per field:
  expected value, value read, correct yes/no, readings agreed yes/no, position,
  rotation, final result).
* The crops and photo of every capture are kept in
  `test_results\captures\<date_time>_foto<n>\` (`output1` is emptied at every capture).
* All code changes against the original program are listed in
  `notes\software\BART_Software_changes_vs_original.patch`.

## Run a test

**Window 1 – start BART**
```powershell
cd "C:\Users\711336\Desktop\DarlingtonJons_Intern_Docs\Darlington Jones_BartProject\LabelIntegration"
$env:BART_LOCAL_TEST_MODE = "1"
$env:BART_FRAMES_PER_TRIGGER = "4"
.\run.cmd src\BART_Software.py
```
Wait for `Listening for BART XML on 0.0.0.0:7000`.

**Window 2 – send messages** (the pack under the camera must match the product)
```powershell
cd "C:\Users\711336\Desktop\DarlingtonJons_Intern_Docs\Darlington Jones_BartProject\LabelIntegration"
powershell -ExecutionPolicy Bypass -File .\tools\send_test.ps1 -Product karbonade              # one capture
powershell -ExecutionPolicy Bypass -File .\tools\send_test.ps1 -Product karbonade -Count 20    # repeatability test
```

**Window 2 – see the score**
```powershell
.\run.cmd tools\summarize_results.py
.\run.cmd tools\summarize_results.py --since 2026-11-13_10-00-00   # only this test session
```
The table is also saved as `test_results\summary.md`. You can paste it into your report.

## Test plan (do these in order)

| # | Test | Pack under camera | Message | Expected result |
|---|---|---|---|---|
| 1 | One capture | Rib Karbonade | `karbonade` | Approved |
| 2 | Repeatability, pack still | Rib Karbonade | `karbonade` × 20 | 20/20 approved |
| 3 | Repeatability, pack still | Boomstammetjes | `boomstammetjes` × 20 | 20/20 approved |
| 4 | Wrong product (safety) | Rib Karbonade | `boomstammetjes` × 5 | 0/5 approved |
| 5 | Pack moved a bit between captures | Rib Karbonade | `karbonade` × 10 (move the pack slightly each time) | 10/10 approved |

Test 4 matters most for quality: BART must **never** approve a wrong label.

## When something fails

1. Run `summarize_results.py`. It lists every wrong reading with its capture folder.
2. Open the `*_crop.png` for that field in that folder:
   * digits cut off or extra text in the crop → a crop/position problem;
   * the crop looks fine but the reading is wrong → a text-reading or image-quality problem
     (blur, light).
3. Send the summary and the crop to Claude.
