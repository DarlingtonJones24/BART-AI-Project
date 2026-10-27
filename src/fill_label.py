"""Fill a label layout with real values from an Omega write PLU.

Uses field names (Best Before Date, Weight, …), not position.

    python src\\fill_label.py reference\\XML_data.xml Samples\\omega_worldview\\04_write_plu.xml
"""

from datetime import date, timedelta
from pathlib import Path
import sys
import xml.etree.ElementTree as ET

from parse_event import read_fields


def euro_number(value):
    """6.49 -> 6,49  (how Dutch labels print decimals)."""
    text = str(value).strip()
    if not text:
        return ""
    return text.replace(".", ",")


def best_before_text(fields):
    raw = (fields.get("Best Before Date") or "").strip()
    if not raw:
        return ""
    try:
        days = int(raw)
    except ValueError:
        return raw

    when = date.today() + timedelta(days=days)
    fmt = (fields.get("Best Before Date.Parameter1") or "dd-mm-yy").lower()
    if fmt == "dd-mm-yyyy":
        return when.strftime("%d-%m-%Y")
    return when.strftime("%d-%m-%y")


def pack_total(weight, unit):
    try:
        return f"{round(float(weight) * float(unit), 2):.2f}"
    except ValueError:
        return ""


def expected_values(fields):
    """Map label Field names to the text BART should expect."""
    unit = (fields.get("Unit Price") or "").strip()
    pack = (fields.get("Pack Price") or "").strip()
    weight = (
        (fields.get("Maximum Weight") or "").strip()
        or (fields.get("T2 Over Weight") or "").strip()
        or (fields.get("Nominal Weight") or "").strip()
    )
    total = pack_total(weight, unit) if weight and unit else pack

    values = {}
    date_text = best_before_text(fields)
    if date_text:
        values["Best Before Date"] = date_text
        values["Use By Date"] = date_text
    if weight:
        values["Weight"] = euro_number(weight)
    if unit:
        values["Unit Price"] = euro_number(unit)
        values["HFH UP Emark"] = euro_number(unit)
    if total:
        values["Price"] = euro_number(total)
    if pack:
        values["Pack Price"] = euro_number(pack)
    elif total:
        values["Pack Price"] = euro_number(total)
    return values


def fill_format_xml(xml_text, fields):
    """Return (new_xml, list of 'Field=value' that were written)."""
    values = expected_values(fields)
    root = ET.fromstring(xml_text)
    filled = []

    for item in root.findall("./items/item"):
        props = {prop.get("name"): prop for prop in item.findall("property")}
        field_el = props.get("Field")
        if field_el is None:
            continue
        field_name = field_el.get("value") or ""
        if field_name not in values:
            continue
        new_text = values[field_name]
        for key in ("Text", "DesignValue"):
            if key in props:
                props[key].set("value", new_text)
        filled.append(field_name + "=" + new_text)

    new_xml = '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(
        root, encoding="unicode"
    )
    return new_xml, filled


def main():
    if len(sys.argv) < 3:
        print("Usage: python src\\fill_label.py <layout.xml> <write_plu.xml>")
        return 1

    layout_path = Path(sys.argv[1])
    event_path = Path(sys.argv[2])
    fields = read_fields(event_path.read_text(encoding="utf-8"))
    new_xml, filled = fill_format_xml(layout_path.read_text(encoding="utf-8"), fields)
    out_path = Path(__file__).resolve().parents[1] / "output" / "XML_data.xml"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(new_xml, encoding="utf-8")
    print("Filled", len(filled), "fields ->", out_path)
    for line in filled:
        print(" ", line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
