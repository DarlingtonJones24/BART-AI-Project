# BART OCR review – why the readings change between photos

Reviewed: `LabelIntegration/src/BART_Software.py` (28-10-2026), the debug crops in
`output1/ocr_debug/capture_1`, the result `output2/2026-10-28_15-34-57_resultaten_1.xml`
and the camera settings in `camera/`.

Fixed copy: `src/BART_Software_v2.py` (the original is unchanged). The changes are in `BART_Software_v2.patch`.

---

## 1. Bug: consensus can only succeed for the FIRST field (fixed in v2)

Every field is read 6 times (normal/rotated180 × gray/contrast/otsu). The candidates of
field *n* are at the global indexes `n*6 … n*6+5`. The agreement check uses

```python
if orientation_start <= index < orientation_start + 3   # orientation_start = 0 or 3
```

with the **global** index. That is only correct for field 0. For Pack Price (indexes 6–11) and
Best Before Date (12–17) no candidate is ever "inside" 0–2 or 3–5, so consensus is always
false, even when every reading is correct.

This matches the 28 October result exactly: `Weight ocrConsensus="true"`,
`Pack Price ocrConsensus="false"`, `Best Before Date ocrConsensus="false"`, while all three
values were read correctly. A simulation with that input gives the old result
`['0400', None, None]`, and the fixed code gives `['0400', '399', '230725']`.

**v2:** `index - field_start` is used, with `field_start = field_index * 6`.

## 2. The weight crop includes the ℮ sign (fixed in v2)

`1_Weight_crop.png` shows `0,400℮`. The weight crop gets 35% extra margin on the right, so
the estimated sign is inside the crop. OCR sometimes returns `0,400e` or `0,400c`, and
sometimes `0,400`. These are different values for the consensus vote, and `e` is not removed
by `normaliseer()`. This is one reason why the same pack gives different results.

**v2:** a trailing `℮ / e / € / c` is removed before voting and before comparing.

## 3. The comparison was too loose: the comma is thrown away (fixed in v2)

`normaliseer()` deletes `,` `.` `-` and spaces. So `3,99`, `39,9` and `399` all count as equal.
That creates a risk of approving a wrong label, which is worse than rejecting a good pack.

**v2:** if OCR read a decimal separator, the number of digits after it must match the
expected value.

## 4. Old frames are used (fixed in v2)

The camera runs at **2 fps** into a non-blocking queue of 3 frames. On a trigger,
`video_output.getAll()` returns what is in the buffer, and those frames can be up to
about 1.5 s old. On a moving line at about 2 packs per second, that can be the previous pack,
or the pack can be half out of view.

**v2:** old frames are dropped (`tryGetAll()`), and the code waits for
`BART_FRAMES_PER_TRIGGER` new frames (default 2).

## 5. The crop position depends on the detector's box size (NOT changed – needs testing)

The field crops are calculated as follows: YOLO label box → scaled XML layout → rotated by an
angle from the date and price box centres. Small changes in the YOLO boxes therefore move
every crop. Several fixed numbers make this worse:

| Place | Fixed number | Effect |
|---|---|---|
| `hoek_vinden_beter` | `correctie_nummer = 0.12` rad (≈ 7°) | rotates every crop by 7°, always |
| label correction | `/1.5`, `/4` | shrinks the label box by a guess |
| margins | 12%, 35%, 17–72% price band | the debug crops show header text and clipped digits |
| position check | `0.9/12`, `1.7/9.5`, `4.2/12`, `6.3/9.5` | fits one tray size only, so "label in the right position" fails for other packs |

Also, the YOLO boxes are **axis-aligned** (`xmin, xmax, ymin, ymax`), not rotated boxes, so the
angle estimate is rough.

**Advice:** train YOLO with one class per field (weight, price, date already exist as classes
0/2/3) and crop the **detected field box** directly, instead of calculating it from the XML
layout. Then the crop follows the printed text, not a calculation.

## 6. Camera settings for a moving line (NOT changed – needs a test on the line)

* Exposure is **1600 µs**. On a belt of about 0.5 m/s the pack moves about 0.8 mm during the
  exposure, and the digits are about 4 mm high, so the text gets blurred. Aim for **≤ 200–300 µs**
  with a strong light or a flash (the PLC already has "flash control").
* **2 fps** is too slow for about 120 packs per minute. Use the sensor trigger to take one
  still photo per pack (or at least 10–15 fps).
* Keep focus manual (`136` for 27 cm, as now) and fix the camera height.

## 7. "100% accuracy" – what is realistic

No camera-and-OCR system can promise 100% correct readings. What you can make close to 100%
is the **decision**:

1. **Never approve a wrong label** ("when in doubt, reject"). v2 makes the comparison stricter
   for this.
2. **Keep false rejects very low** with good light, short exposure, a fixed crop and voting
   over 2–3 frames.
3. **Read the 2D code on the label.** There is a small 2D code next to `PRIJS €`. If it is a
   GS1 DataMatrix with weight, price and date (ask the label owner), decoding it is
   deterministic and has a built-in checksum. That is far more reliable than OCR. OCR then only
   checks that the printed text matches the code.

## 8. How to measure progress (repeatability test)

1. Put one pack under the camera. Do **not** move it.
2. Run v2 in test mode (`BART_LOCAL_TEST_MODE=1`) and send the same order message 20 times.
3. Count for each field: how often was the value correct? How often was there consensus?
4. Repeat with 5 different products and with the belt moving.
5. Write the numbers in a table (expected, read, pass/fail). This is also evidence for your
   report.

Target before a live test: 20/20 correct on a still pack, ≥ 99% on the moving belt, and
**0 wrong approvals**.

## Other things found

* `THRESH_LOW = 1.10` can never be reached (confidence ≤ 1.0), so `should_capture` never
  re-arms. The function is not used now, but fix it before using it.
* `hoek_vinden_simpel` has `… in radiansen` on line 435. That is a comparison, not a comment,
  and gives a NameError if the function is ever called. It is not used now.
* The tests `3 < rotatie < -2` and `4 < rotatie < -4` can never be true.
