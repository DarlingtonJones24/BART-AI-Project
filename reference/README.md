# Reference material (not my code)

Files from the previous intern's work on the BART vision model. They are the
specification for what my Request Service has to produce, so they live with the
project rather than on the desktop.

| File | What it is | Why it matters |
| --- | --- | --- |
| `XML_data.xml` | The label layout the vision model was fed | Confirms my output format: it is a `FormatData` document, straight out of `LabelFormat` |
| `bart_vision_model.py` | The vision model itself (DepthAI + YOLO + PaddleOCR) | Confirms BART validates labels, and shows exactly what it reads and what it lacks |

## What these files prove

**The output format is already settled.** `parse_xml()` in the vision model
reads `<format>` / `<items>` and pulls out `X`, `Y`, `Width`, `Height`, `ID`,
`Field` and `Text` for each item. That is the same structure stored in
`LabelFormat.FormatData`, so there is no new format to invent.

**It arrives as a file**, at `XML_map/XML_data.xml`. Not over a port. The
"port 8080 or 700" hint appears to be a mix-up with the model's own 8082
visualiser and its 9999 result upload.

**The layout alone is not enough.** `01O_90` has four OCR fields, and every
one carries a placeholder rather than a real value:

| Field | Placeholder in the layout |
| --- | --- |
| Best Before Date | `99-99-9999` |
| Weight | `0,234` |
| Unit Price | `23,45` |
| Price | `23,45` |

So the intern hardcoded the real ones as
`tekst_correct = ['24-07-25', '0,330', '8,63', '2,85']`, and left the order
number and production line as `"W.I.P"`. Those hardcoded lines are the gap
this project fills.

## Two traps to avoid

**The model reads its label file only once, at startup.** `parse_xml()` is
called before the pipeline loop begins, so writing a new file mid-shift has no
effect. A reload on run start is needed, or the model restarts per run. That is
a change on the model side.

**It compares values by position, not by name.** Unit Price and Price share the
placeholder `23,45`, so a positional mismatch would silently compare the wrong
pair and still look plausible. My message specification pairs each expected
value to its field **by name**.

## Do not run these files

`bart_vision_model.py` needs a Luxonis OAK camera, DepthAI, PaddleOCR and GPIO
hardware. It is here to be read, not executed. Copied verbatim from
`model (1).py` so the line numbers quoted in my notes still match.
