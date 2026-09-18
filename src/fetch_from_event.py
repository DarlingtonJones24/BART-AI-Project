"""Look up both labels from an Omega XML file.

    python src\\fetch_from_event.py Samples\\omega_worldview\\04_write_plu.xml
"""

import os
import sys
from pathlib import Path

from get_label import deliver_bart_label, save_label_xml
from parse_event import clean_name, read_fields
from app_log import log

# Which labeller BART uses: 1 or 2 (default Labeller1)
BART_SLOT = int(os.environ.get("LABELLER_SLOT", "1"))

SAMPLE = (
    Path(__file__).resolve().parents[1]
    / "Samples"
    / "omega_worldview"
    / "04_write_plu.xml"
)


def fetch_labels(labeller1, labeller2):
    """Look up both label names; write BART file from configured slot."""
    for name in (labeller1, labeller2):
        if name == "":
            log("Empty labeller slot - skipped")
            continue
        try:
            out_file = save_label_xml(name)
            log("OK  " + name + " -> " + str(out_file))
        except (LookupError, ValueError) as err:
            log("FAIL " + name + " -> " + str(err))

    bart_name = labeller1 if BART_SLOT == 1 else labeller2
    if bart_name == "":
        log("BART skipped - labeller slot " + str(BART_SLOT) + " is empty")
        return
    try:
        bart_file = deliver_bart_label(bart_name)
        log("BART layout (slot " + str(BART_SLOT) + ") -> " + str(bart_file))
    except (LookupError, ValueError) as err:
        log("BART FAIL -> " + str(err))


def main():
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else SAMPLE
    fields = read_fields(path.read_text(encoding="utf-8"))
    print("PLUID:", fields.get("PLUID", ""))
    fetch_labels(
        clean_name(fields.get("Labeller1", "")),
        clean_name(fields.get("Labeller2", "")),
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
