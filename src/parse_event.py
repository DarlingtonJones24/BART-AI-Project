"""Read Labeller1 and Labeller2 from an Omega XML file.

    python src\\parse_event.py Samples\\omega_worldview\\04_write_plu.xml
"""

import sys
from pathlib import Path
import xml.etree.ElementTree as ET


def clean_name(name):
    """NewPrivateRegulier[E][REV] -> NewPrivateRegulier"""
    if "[" in name:
        name = name[: name.find("[")]
    return name.strip()


def message_kind(xml_text):
    """What kind of message is this? Omega command or Digi pack event."""
    root = ET.fromstring(xml_text)
    tag = root.tag.split("}")[-1]
    if tag == "data" or root.get("Quick_Send_Event") is not None:
        return "pack"
    if root.find(".//write") is not None:
        return "write_plu"
    if root.find(".//selectplu") is not None:
        return "selectplu"
    if root.find(".//conveyorcontrol") is not None:
        state = root.find(".//state")
        text = (state.text or "").strip().lower() if state is not None else ""
        if text == "run":
            return "run"
        return "stop"
    if root.find(".//deselectplu") is not None:
        return "deselectplu"
    return "other"


def read_digi_pack(xml_text):
    """Read Plu_Number, weight, price, etc. from a Digi <data .../> message."""
    root = ET.fromstring(xml_text)
    if root.tag.split("}")[-1] != "data":
        el = root.find(".//data")
        if el is None:
            return {}
        root = el
    return dict(root.attrib)


def selectplu_id(xml_text):
    root = ET.fromstring(xml_text)
    el = root.find(".//selectplu")
    if el is None:
        return ""
    return (el.text or "").strip()


def read_fields(xml_text):
    """Build a dict of FieldName -> FieldData (and header fields like PLUID)."""
    root = ET.fromstring(xml_text)
    fields = {}

    header = root.find(".//header")
    if header is not None:
        for field in header.findall("field"):
            fields[field.get("name")] = (field.text or "").strip()

    for datum in root.findall(".//datum"):
        name = ""
        data = ""
        for field in datum.findall("field"):
            if field.get("name") == "FieldName":
                name = (field.text or "").strip()
            if field.get("name") == "FieldData":
                data = (field.text or "").strip()
        if name:
            fields[name] = data

    return fields


def main():
    if len(sys.argv) < 2:
        print("Usage: python src\\parse_event.py <xml_file>")
        return 1

    path = Path(sys.argv[1])
    fields = read_fields(path.read_text(encoding="utf-8"))

    labeller1 = clean_name(fields.get("Labeller1", ""))
    labeller2 = clean_name(fields.get("Labeller2", ""))

    print("PLUID:    ", fields.get("PLUID", ""))
    print("Labeller1:", labeller1)
    print("Labeller2:", labeller2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
