# BART operator interface — manager discussion plan

Author: Darlington Jones  
Purpose: discuss UI ideas when the manager returns from vacation  
Status: proposal (stretch on top of Label Integration — not a replacement for the core loop)

## Goal

Replace PowerShell commands with a clear **BART** operator screen that shows label data, errors, and run progress. Phone (Android) comes after a solid PC version.

Paper sketch elements mapped: main panel, BART branding, Start / Exit / Send / Edit / Import, Connect camera, progress, pack counters, “no data / continue”.

## Five requirements

| # | Requirement | Proposed answer |
| --- | --- | --- |
| 1 | Adaptive / responsive | One web UI: line PC wide layout, phone narrow layout |
| 2 | See label information | Show PLU, labeller names, Best Before / Weight / prices from filled `XML_data.xml` |
| 3 | Error messages | Clear banners (SQL down, bad XML, no Digi, file not written) + what to do |
| 4 | Total product on the run | Planned / OK / Rejected / Remaining — **source must be confirmed** (Digi / Omega / World View) |
| 5 | Android phones | Same web app in Chrome first; PWA later if needed |

## Screen layout (MVP)

1. **Header** — BART brand + connection status (WorldView / Digi / output file)  
2. **Main** — current PLU + expected label fields table  
3. **Run strip** — counters + progress (when data exists)  
4. **Actions** — Start listen, Send to BART (write file); Edit/Import later  
5. **Alerts** — errors and empty states (“no data / continue”)

Connect camera stays optional (side track). Do not put it in MVP.

## Problems to raise

1. Live path for write PLU / Run / Stop still unconfirmed (IT).  
2. Vision model reads `XML_data.xml` only at startup — need reload on Run.  
3. Where do daily pack totals come from?  
4. Are phones allowed on the factory network?  
5. Who is the user: operator, quality, or IT?  
6. Is UI in internship scope or a follow-on project?

## Phases

| Phase | Deliverable | Depends on |
| --- | --- | --- |
| **A — PC MVP** | Responsive web: show filled label, start listener, show errors, confirm file write | Existing Python integration |
| **B — Run visibility** | Pack counters, progress, OK/reject if available | Confirmed KPI data source |
| **C — Android** | Same UI in phone browser (read-only recommended) | IT network / device policy |

## Suggested approach

- Keep current Python backend (listener, SQL, fill, TCP).  
- Add a small local API the UI calls for status / actions.  
- Front end: responsive web (not a full native Android app in v1).

## Ask of the manager

Approve **Phase A** as a stretch goal after the core integration is accepted. Confirm data sources and phone access before B and C.

## Questions for the meeting

1. UI in this internship or later?  
2. Primary floor user?  
3. Start/Send = control, or status only?  
4. Source for “total product that day”?  
5. Phones on production network?  
6. Who owns BART XML reload on run start?  
7. Official product name / branding?
