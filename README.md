# BART Label Integration

This project runs the BART camera capture and OCR program. The active entry point is `src/BART_Software.py`.

## Active code

- `src/BART_Software.py` receives the production XML message on port 7000, queues the request, captures an image, performs OCR, and writes capture/output files.
- `src/get_label.py` queries the WorldView database for the label format/layout.
- `src/fill_label.py` supplies XML formatting helpers used by the label lookup code.
- `src/parse_event.py` provides XML field parsing used by `fill_label.py`.
- `src/app_log.py` writes application messages to the project log.
- `src/inspect_label.py` is a manual diagnostic tool for inspecting label XML.

The removed listener/sample scripts were an older, separate workflow; the live camera receiver is inside `BART_Software.py`. `parse_event.py` is retained because `fill_label.py` imports it. The duplicate `src/XML_data (1).xml` and generated Python cache were removed.

## Run BART

From this project folder in PowerShell:

```powershell
$env:BART_LOCAL_TEST_MODE = "1"
.\run.cmd src\BART_Software.py
```

Local test mode keeps captures local and disables uploads/reject signals. The live receiver listens on port 7000. Stop BART with Ctrl+C.

The database connection configured in `src/get_label.py` uses SQL Server `localhost\SQLEXPRESS`, database `WorldView`.

## Important distinction

The database lookup provides a label format and its configured field positions. It does not provide the actual values printed on each product unless production values are separately supplied. Values such as `0,234` or `99-99-99` in the layout can be placeholders, so a layout-only result is not proof that a package's product data was validated.

## Output folders

- `output1` and `output2` contain capture images and XML results.
- `output1/ocr_debug` contains the OCR field crops used to diagnose recognition and crop-position issues.
- `logs` contains application logs.

These are generated data. Keep them if you need the latest capture/results; BART may replace or clean selected generated files during a new capture.
