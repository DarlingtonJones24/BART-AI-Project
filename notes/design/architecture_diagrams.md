# Project BART – Label Integration Platform
## Architecture Diagrams

Author: Darlington Jones
Purpose: visual documentation of the integration platform built during the internship.

To turn any diagram below into a picture for Word or a presentation:
open <https://mermaid.live>, paste one `mermaid` block, then export as PNG or SVG.

---

## 1. System context – who talks to whom

Shows the whole landscape and marks clearly which part is built during this internship.

```mermaid
flowchart LR
    subgraph UP["Upstream – existing systems"]
        OMEGA["Omega<br/>order and product master<br/>sends PLU + Labeller data,<br/>starts and stops the run"]
        WV["World View / Digi<br/>production and weighing system<br/>carries out Omega's commands,<br/>holds the live line state"]
    end

    subgraph MINE["Integration Platform – MY INTERNSHIP SCOPE"]
        LIS["1. XML Listener Service<br/>receive, validate, log"]
        REQ["2. Request Service<br/>decide which label is needed"]
        DBS["3. Label Database Service<br/>store and return label definitions"]
    end

    subgraph DOWN["Downstream"]
        BART["BART<br/>Binary Analysis for Real-Time Tracking<br/>CONFIRMED: it validates labels"]
        RA["Camera + YOLO + OCR<br/>reads the label fields and compares<br/>them with the expected values"]
        RB["Reject via GPIO to the PLC<br/>bad packs are kicked out"]
        PRN["Result XML per pack<br/>approved or rejected,<br/>with what was found vs expected"]
    end

    OMEGA -->|"XML commands"| WV
    WV -->|"production event XML<br/>SOURCE NOT CONFIRMED"| LIS
    LIS -->|"parsed event"| REQ
    REQ <-->|"query / result"| DBS
    REQ -->|"layout + expected values<br/>written as a file:<br/>XML_map/XML_data.xml"| BART
    BART --> RA
    RA --> RB
    RA --> PRN

    style MINE fill:#dbeafe,stroke:#1e40af,stroke-width:3px
    style DOWN fill:#f5f3ff,stroke:#6d28d9
    style LIS fill:#bfdbfe,stroke:#1e40af
    style REQ fill:#bfdbfe,stroke:#1e40af
    style DBS fill:#bfdbfe,stroke:#1e40af
    style RA fill:#faf5ff,stroke:#6d28d9,stroke-dasharray: 5 5
    style RB fill:#faf5ff,stroke:#6d28d9,stroke-dasharray: 5 5
```

---

## 2. The three services in detail

The internal design, including the transport uncertainty and the database tables actually used.

```mermaid
flowchart TB
    WV["World View / Digi"]

    subgraph LISTENER["1. XML Listener Service"]
        direction TB
        RECV["Receiver<br/>transport still TO BE CONFIRMED<br/>file drop / HTTP 8080 / TCP 700"]
        VAL["Validator<br/>is the XML well formed and expected?"]
        LOG["Logger<br/>results and exceptions"]
        RECV --> VAL
        VAL --> LOG
    end

    subgraph REQUEST["2. Request Service"]
        direction TB
        INT["Interpret event<br/>extract PLUID, Labeller1, Labeller2, run state"]
        DEC["Decide required label<br/>which labeller slot, which template"]
        BUILD["Build response XML<br/>to the agreed specification"]
        INT --> DEC
        DEC --> BUILD
    end

    subgraph DBSVC["3. Label Database Service"]
        direction TB
        QRY["Lookup by LabelFormatName<br/>NOT by LabelFormatID - not unique"]
        TBL["Tables: PLU, PLUData,<br/>Label, LabelFormat"]
        FMT["Return FormatData<br/>the label layout XML"]
        QRY --> TBL
        TBL --> FMT
    end

    BART["BART labelling solution"]

    WV -->|"raw XML"| RECV
    VAL -->|"valid event"| INT
    DEC -->|"label request"| QRY
    FMT -->|"layout XML"| BUILD
    BUILD -->|"standardised response"| BART

    style LISTENER fill:#dbeafe,stroke:#1e40af,stroke-width:2px
    style REQUEST fill:#dcfce7,stroke:#166534,stroke-width:2px
    style DBSVC fill:#fef3c7,stroke:#92400e,stroke-width:2px
    style RECV fill:#fecaca,stroke:#b91c1c,stroke-width:2px
```

The red box is the open dependency. Neither the delivery mechanism nor the
system we tap is confirmed yet, so receiving is kept separate from parsing and
can be swapped once IT answers.

---

## 3. Sequence – what happens when a production run starts

```mermaid
sequenceDiagram
    participant O as Omega
    participant W as World View / Digi
    participant L as XML Listener
    participant R as Request Service
    participant D as Label Database
    participant B as BART

    O->>W: write PLU (PLUID, PLUName, Labeller1, Labeller2)
    O->>W: selectplu
    O->>W: conveyorcontrol state="Run"

    W->>L: production event XML
    L->>L: validate and log
    L->>R: forward parsed event

    R->>R: read PLUID and Labeller values
    R->>D: find label template by name
    D-->>R: FormatData (label layout XML)
    R->>R: wrap into agreed message format
    R->>B: label definition XML

    B->>B: hold it as the definition for this run

    Note over O,B: later, at end of run
    O->>W: conveyorcontrol state="Stop"
    W->>L: stop event XML
    L->>R: forward stop event
    R->>B: end of run notification
```

---

## 4. Data flow – from event to label

How a single field travels all the way from the incoming message to the printed label.

```mermaid
flowchart LR
    A["Incoming event XML<br/>PLUID = 70000<br/>Labeller2 = BOT103"]
    B["Request Service<br/>reads the labeller value"]
    C["Database query<br/>WHERE LabelFormatName = 'BOT103'"]
    D["LabelFormat.FormatData<br/>&lt;format&gt; ... &lt;/format&gt;<br/>width, height, barcodes, text items,<br/>each with an X / Y position in mm"]
    E["Response XML to BART<br/>layout + product + run context"]
    F["The right label,<br/>checked, on every pack"]

    A --> B --> C --> D --> E --> F

    style A fill:#dbeafe,stroke:#1e40af
    style D fill:#fef3c7,stroke:#92400e
    style E fill:#dcfce7,stroke:#166534
    style F fill:#e9d5ff,stroke:#6b21a8
```

---

## 5. Current situation versus target situation

The problem statement in one picture. Today there is no message telling BART
which label a run needs, and that gap is what this project closes.

```mermaid
flowchart TB
    subgraph NOW["BEFORE – current situation"]
        direction LR
        W1["World View<br/>knows the run"]
        G1["MESSAGE MISSING<br/>no automated link"]
        B1["BART<br/>does not know<br/>which label to use"]
        W1 --- G1 --- B1
    end

    subgraph FUTURE["AFTER – with the integration platform"]
        direction LR
        W2["World View<br/>knows the run"]
        I2["Integration Platform<br/>listener + request + database"]
        B2["BART<br/>receives the correct<br/>label definition"]
        W2 --> I2 --> B2
    end

    NOW ==> FUTURE

    style NOW fill:#fee2e2,stroke:#b91c1c,stroke-width:2px
    style FUTURE fill:#dcfce7,stroke:#166534,stroke-width:2px
    style G1 fill:#fca5a5,stroke:#b91c1c,stroke-width:2px,stroke-dasharray: 5 5
    style I2 fill:#86efac,stroke:#166534,stroke-width:2px
```

---

## Notes to keep with the diagrams

Open questions, all for the same conversation with IT:

1. **How do production events reach the Listener?** This is the main remaining
   blocker. The "port 8080 or 700" hint now looks like a mix-up with the
   camera's own 8082 visualiser and 9999 result upload, so the inbound
   transport is still genuinely unknown. Receiving is kept separate from
   parsing so it can be swapped when this is answered.
2. **Which side do we listen to?** The assignment says the Listener receives
   messages generated by World View, but every sample held so far is
   Omega-to-World View traffic. There is no sample of a message that World View
   itself produces, so the tap point is unconfirmed.
3. **Which weight does the label actually print?** The previous intern used
   `0,330`, which matches `Maximum Weight` / `T2 Over Weight`, not the
   `Nominal Weight` of `0,300`. Both are in the same message.
4. **Is the embedded `GuideImage` wanted downstream?** The database copy of
   `01O_90` carries a base64 JPEG preview of the label that the vision model's
   file does not have. It is most of the 25 KB. Strip it before delivery, or
   pass it on as a reference image for comparison?
5. **The vision model reads its label file only once, at startup.** In
   `model (1).py` the call to `parse_xml()` sits before the pipeline loop
   begins. Writing a new file mid-shift would therefore have no effect. A
   reload on run start is needed, or the model restarts per run. That is a
   change on the model side, not something solvable by delivering better XML.

6. **Which label formats beyond `01O_90` must validation cover?** `01O_90` is
   confirmed as a drop-in (see below), but `BOT103` has barcodes, a day code
   and a lot number, with field names the model does not recognise. If richer
   labels are in scope, that is a model change rather than an integration one.

7. **Which labeller slot applies** — `Labeller1` or `Labeller2`? And does the
   Label Database Service query World View's database, or is a separate one
   being designed to hold approved templates with revision history? The
   position drift below is the argument for holding revisions.

Settled points:

- **BART validates labels.** Confirmed from the previous intern's vision model:
  DepthAI camera, YOLO detection, PaddleOCR text recognition, comparison
  against expected values, and rejection over GPIO to the PLC.
- **The message format is already defined.** That model parses `<format>` and
  `<items>` out of `FormatData` natively — the same structure stored in
  `LabelFormat`. There is no format to invent.
- **It arrives as a file**, not over a port: `XML_map/XML_data.xml`. The
  "port 8080 or 700" hint appears to have been a mix-up with the camera's own
  8082 visualiser and its 9999 result upload.
- **The layout alone is not enough.** The `Text` properties in `01O_90` are
  placeholders — `99-99-9999` for the date, and `23,45` for *both* Unit Price
  and Price. That is why the intern hardcoded
  `['24-07-25', '0,330', '8,63', '2,85']`. The response must carry the run's
  real expected values, plus the order number and production line that are
  currently filled with `"W.I.P"`.
- Label templates are looked up by `LabelFormatName`, not `LabelFormatID`. One
  `LabelFormatID` in the database copy is shared by `BOT103` and `DHBBQTest`,
  and a duplicate check on the name returned no rows.
- **Pair expected values to fields by name, not by position.** The model
  compares positionally, which would silently mispair `Unit Price` and `Price`
  since both carry the same placeholder.
- **The expected values come from the Omega event, not a second database
  query.** The `write PLU` command carries `Unit Price` 6.49, `Nominal Weight`
  0.300, `Maximum Weight` / `T2 Over Weight` 0.330, a `Best Before Date`
  offset of 9 days with `Parameter1` = `dd-mm-yy`, `Packline` HFH13 and
  `Batch Number` abcd12345. The derivation checks out against the intern's
  hardcoded values: 0,330 × 8,63 = 2,8479, which rounds to the 2,85 he typed
  in. So one event plus one layout lookup is everything BART needs.
- **The database copy of `01O_90` is a drop-in replacement** for the file the
  vision model was fed. Compared with `src/inspect_label.py`: same five items,
  same field names, same order, same X positions. Nothing is missing and
  nothing extra needs handling.
- Building the AI vision model is not part of this assignment. Only the
  integration platform is.

### Measured finding: the label moved and BART never found out

Comparing the database copy of `01O_90` against the file the vision model
reads (`reference/XML_data.xml`), the X positions are identical but three of
the four Y positions are not:

| Field | Model's file | Database | Shift |
| --- | --- | --- | --- |
| Best Before Date | 1.95 | **19** | ~17 mm |
| Weight | 1.95 | 1.95 | none |
| Unit Price | 15.49 | **16.49** | 1 mm |
| Price | 28.32 | **30.32** | 2 mm |

The shifts are not uniform, so this is a genuine layout revision rather than a
change of coordinate system.

This matters because `xml_box()` in the vision model scales the label's
millimetre dimensions onto the label region it detected in the photograph, then
uses each field's X, Y, Width and Height to build the rectangles it OCRs. The
coordinates decide which patch of the image is read. On a 50 mm label, Best
Before Date is now roughly a third of the label away from where the model's
file places it.

This is the strongest justification for the project: a hand-copied file goes
stale silently. The label gets redesigned, nobody updates the copy on the
camera PC, and validation quietly degrades with no error raised anywhere.
Fetching the definition from the database at run start makes that impossible,
and it is also the concrete reason the assignment asks for revision
information — when a pack is rejected, you need to know which revision was in
force, because two labels can share a name and differ by 17 mm.

Reproduce with:

```
python src\get_label.py 01O_90
python src\inspect_label.py output\label_01O_90.xml reference\XML_data.xml
```

Care is needed with the run commands: `conveyorcontrol state="Run"` and
`state="Stop"` originate in **Omega**, not in World View. World View carries
them out. Earlier drafts of these diagrams had World View emitting the run
start and stop, which contradicted the sample files.
