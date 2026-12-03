# Clean up the BART project folder.
#
# Nothing is deleted. Files that are not needed are MOVED to
#   Darlington Jones_BartProject\_to_delete\  (same sub-folders as before)
# so you can check them and delete that folder yourself later.
#
# Step 1 (preview, changes nothing):
#   powershell -ExecutionPolicy Bypass -File .\tools\cleanup_project.ps1
# Step 2 (really do it):
#   powershell -ExecutionPolicy Bypass -File .\tools\cleanup_project.ps1 -Apply
#
# Stop BART (Ctrl+C in window 1) before step 2.

param([switch]$Apply)

$li    = Split-Path -Parent $PSScriptRoot          # ...\LabelIntegration
$root  = Split-Path -Parent $li                     # ...\Darlington Jones_BartProject
$trash = Join-Path $root "_to_delete"
$log   = New-Object System.Collections.Generic.List[string]

function Move-One([string]$from, [string]$to, [string]$why) {
    $src = Join-Path $root $from
    if (-not (Test-Path -LiteralPath $src)) { Write-Host "  (already gone) $from" -ForegroundColor DarkGray; return }
    $dst = Join-Path $root $to
    if ($Apply) {
        $parent = Split-Path -Parent $dst
        if (-not (Test-Path -LiteralPath $parent)) { New-Item -ItemType Directory -Path $parent -Force | Out-Null }
        if (Test-Path -LiteralPath $dst) { Write-Host "  SKIP (target exists) $to" -ForegroundColor Yellow; return }
        Move-Item -LiteralPath $src -Destination $dst
    }
    Write-Host ("  {0,-70} -> {1}" -f $from, $to)
    $log.Add("$from -> $to   ($why)")
}
function Trash([string]$rel, [string]$why) { Move-One $rel ("_to_delete\" + $rel) $why }

Write-Host ""
if ($Apply) { Write-Host "APPLYING clean-up" -ForegroundColor Green } else { Write-Host "PREVIEW only - nothing is moved. Add -Apply to do it." -ForegroundColor Cyan }

# ---------------------------------------------------------------- project root
Write-Host "`n[Project root]"
Trash "BART_Jones.zip" "old full backup of 27-10-2026 incl. .venv and .git; Git now holds the history"
Move-One "List of properties to buy in the Ga.txt" "_to_delete\_PERSONAL_not_BART\List of properties to buy in the Ga.txt" "personal file, not part of BART - move it to your own folder"

# ---------------------------------------------------------------- camera
Write-Host "`n[camera]"
Trash "camera\Example_program.py"   "early blurry experiment (README: do not use)"
Trash "camera\find_sharp_focus.py"  "older focus sweep, replaced by bart_quality_capture.py"
Trash "camera\tune_camera_best.py"  "older settings sweep, replaced by bart_quality_capture.py"
foreach ($run in "run_20261009_103755","run_20261009_103919","run_20261009_105329","run_20261009_112209","run_20261009_112232","run_20261009_112313","run_20261022_151138","run_20261022_151338") {
    Trash "camera\captures\$run" "older tuning run; the final settings are in run_20261022_151632"
}

# ---------------------------------------------------------------- program code
Write-Host "`n[LabelIntegration\src]"
foreach ($v in 2..7) { Trash "LabelIntegration\src\BART_Software_v$v.py" "intermediate test version; v8 is the working version" }
Trash "LabelIntegration\src\__pycache__" "Python cache, rebuilt automatically"
Move-One "LabelIntegration\src\BART_Software.py"    "LabelIntegration\reference\BART_Software_original.py" "original program of 28-10-2026, kept as reference"
Move-One "LabelIntegration\src\BART_Software_v8.py" "LabelIntegration\src\BART_Software.py"               "v8 becomes THE program"

# ---------------------------------------------------------------- notes
Write-Host "`n[LabelIntegration\notes]"
$n = "LabelIntegration\notes"
Move-One "$n\Start_Docs__DarlingtonJones_FINAL_2interviews.docx" "$n\start_document\Start_Document_FINAL.docx" "final start document (28-09-2026)"
$oldStartDocs = @(
 "FINAL_CLICKABLE_TOC","FINAL_COMPLETE","FINAL_COMPLETE2","FINAL_COMPLETE_v2","FINAL_TOC","FINAL_TOC_PRO",
 "FINAL_ready","FINAL_ready2","JH_complete","JH_final","JH_polished","JH_ready","StartDoc_FINAL","StartDoc_FINAL2",
 "TWO_INTERVIEWS","updated","updated_systems")
foreach ($s in $oldStartDocs) { Trash "$n\Start_Docs__DarlingtonJones_$s.docx" "older draft of the start document" }
foreach ($s in "BART_NAMED","CLICKABLE_TOC","JUDGED","v3") { Trash "$n\Start_Docs__STARTDOC_$s.docx" "older draft of the start document" }
foreach ($v in 2..7) { Trash "$n\BART_Software_v$v.patch" "replaced by the v8 change list" }
Move-One "$n\BART_Software_v8.patch" "$n\software\BART_Software_changes_vs_original.patch" "all code changes vs. the original"
Move-One "$n\BART_OCR_review.md"     "$n\software\BART_OCR_review.md" "code review"
Move-One "$n\TESTING.md"             "$n\software\TESTING.md"         "test guide"
Trash "$n\print_poster_A2.html"   "broken: needs BART_Poster_A2.svg, which does not exist"
Trash "$n\make_poster_image.bat"  "broken: needs BART_Poster_A2.svg, which does not exist"
Trash "$n\Hilton_Foods_Holland_organisational_chart.png" "old org chart, replaced by the professional version"
Move-One "$n\BART_idea_poster_A2.html" "$n\poster\BART_idea_poster_A2.html" "idea poster"
Move-One "$n\BART_idea_poster_A3.html" "$n\poster\BART_idea_poster_A3.html" "idea poster"
foreach ($f in "Figure2_BART_as_is_flow.jpg","Figure3_product_change_BART.jpg","Hilton_BART_asis_vs_intended.png","Hilton_Foods_Holland_org_chart_professional.png","Hilton_systems_interconnection_asis.png","System_Diagram.svg") {
    Move-One "$n\$f" "$n\figures\$f" "figure for the documents"
}
foreach ($f in "architecture_diagrams.md","BART_interface_manager_plan.md","BART_line_pc_mockup.html") {
    Move-One "$n\$f" "$n\design\$f" "design document"
}

# ---------------------------------------------------------------- report
if ($Apply) {
    New-Item -ItemType Directory -Path $trash -Force | Out-Null
    $log | Set-Content -Path (Join-Path $trash "MOVED_FILES.txt") -Encoding UTF8
    Write-Host "`nDone. $($log.Count) items moved. List: _to_delete\MOVED_FILES.txt" -ForegroundColor Green
    Write-Host "Next: check the project still runs, then save in Git:"
    Write-Host "  git add -A"
    Write-Host "  git commit -m `"Clean project structure; BART v8 is src\BART_Software.py`""
} else {
    Write-Host "`n$($log.Count) items would be moved. Run again with -Apply to do it." -ForegroundColor Cyan
}
