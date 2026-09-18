"""Stage 1 Listener: read Omega XML files from a folder, in name order.

Remembers the last write PLU (product + both labeller names).
On Run  -> fetch both labels.
On Stop -> log that the run ended.

Bad XML is logged and skipped; the next file still runs.

    python src\\listener.py
    python src\\listener.py Samples\\omega_worldview
"""

import sys
from pathlib import Path
import xml.etree.ElementTree as ET

from app_log import log
from fetch_from_event import fetch_labels
from parse_event import clean_name, message_kind, read_digi_pack, read_fields, selectplu_id

SAMPLE_FOLDER = (
    Path(__file__).resolve().parents[1] / "Samples" / "omega_worldview"
)

# Remembered between messages (one product at a time)
plu_id = ""
labeller1 = ""
labeller2 = ""


def handle_file(path):
    global plu_id, labeller1, labeller2

    try:
        xml_text = path.read_text(encoding="utf-8")
        kind = message_kind(xml_text)
        log(path.name + " -> " + kind)

        if kind == "write_plu":
            fields = read_fields(xml_text)
            plu_id = fields.get("PLUID", "")
            labeller1 = clean_name(fields.get("Labeller1", ""))
            labeller2 = clean_name(fields.get("Labeller2", ""))
            log("remembered PLU " + plu_id + " " + labeller1 + " " + labeller2)

        elif kind == "selectplu":
            log("selected PLU " + selectplu_id(xml_text))

        elif kind == "run":
            log("RUN STARTED - fetching labels for PLU " + plu_id)
            if labeller1 == "" and labeller2 == "":
                log("no labeller names remembered - skip fetch")
            else:
                fetch_labels(labeller1, labeller2)

        elif kind == "stop":
            log("RUN ENDED for PLU " + plu_id)

        elif kind == "pack":
            pack = read_digi_pack(xml_text)
            log(
                "pack PLU "
                + pack.get("Plu_Number", "")
                + " "
                + pack.get("Plu_Name", "")
                + " weight="
                + pack.get("Weightnet", "")
                + " price="
                + pack.get("Pack_Price", "")
            )

        elif kind == "deselectplu":
            log("cleared product")
            plu_id = ""
            labeller1 = ""
            labeller2 = ""

        else:
            log("ignored: " + path.name)

    except ET.ParseError as err:
        log("INVALID XML: " + path.name + " - " + str(err))
    except Exception as err:
        log("ERROR: " + path.name + " - " + str(err))


def main():
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else SAMPLE_FOLDER
    files = sorted(folder.glob("*.xml"))
    if not files:
        log("No XML files in " + str(folder))
        return 1

    log("Reading " + str(folder))
    for path in files:
        handle_file(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
