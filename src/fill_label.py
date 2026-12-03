"""Fill a label layout with real values from an Omega write PLU.

Uses field names (Best Before Date, Weight, …), not position.

    python src\\fill_label.py reference\\XML_data.xml Samples\\omega_worldview\\04_write_plu.xml
"""

from datetime import date, datetime, timedelta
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



def production_expected_values(fields, label_fields):
    """Map live port-7000 attributes to named OCR fields.

    Database template text is intentionally never used as a fallback: it is
    layout/sample text, not the current product's production data.
    """
    def key_name(value):
        return "".join(character for character in str(value).casefold() if character.isalnum())

    normalized = {key_name(key): str(value).strip() for key, value in fields.items()}

    def supplied(*names):
        for name in names:
            value = normalized.get(key_name(name), "")
            if value:
                return value
        return ""

    def format_date(value):
        text = str(value).strip()
        for fmt in ("%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y", "%d-%m-%y"):
            try:
                return datetime.strptime(text, fmt).strftime("%d-%m-%y")
            except ValueError:
                continue
        # Some production messages provide a day offset instead of a date.
        try:
            return (date.today() + timedelta(days=int(text))).strftime("%d-%m-%y")
        except ValueError:
            return text

    live = {}
    missing = []
    for label_field in label_fields:
        name = key_name(label_field)
        value = ""
        if "date" in name or "datum" in name:
            value = supplied("Best_Before_Date", "Best Before Date", "Use_By_Date")
            offset = supplied("Best_Before_Offset")
            if offset:
                value = offset
            if value:
                value = format_date(value)
        elif "weight" in name or "gewicht" in name:
            if "nominal" in name:
                value = supplied("Nominal_Weight", "Nominal Weight")
            else:
                # Measured Weight and fixed Nominal Weight are distinct
                # production fields; never substitute one for the other.
                value = supplied("Weight")
            if value:
                value = euro_number(value)
        elif "emark" in name or "unitprice" in name or "pricekg" in name or "priceperkg" in name or "prijskg" in name:
            value = supplied("Unit_Price", "Unit Price", "Price_Per_Kg")
            if value:
                value = euro_number(value)
        elif "packprice" in name:
            value = supplied("Pack_Price", "Pack Price")
            if value:
                value = euro_number(value)
        elif name in {"price", "prijs", "calculatedprice"}:
            value = supplied("Price", "Calculated_Price")
            if value:
                value = euro_number(value)

        live[label_field] = value
        if not value:
            missing.append(str(label_field))
    return live, missing


def non_applicable_label_fields(fields, label_fields):
    """Resolve OCR fields this product's production message says to skip.

    The production contract says Unit_Price is sent only when a per-kilogram
    price applies. If none of its aliases is present in the message, the
    matching Unit Price field is not applicable for this capture. An
    explicitly present but empty value remains missing live data.

    OCR_Not_Applicable="Field A;Field B" remains available for other fields.
    Names must match the selected database layout; unknown names fail closed.
    """
    requested = [
        part.strip()
        for part in str(fields.get("OCR_Not_Applicable", "")).split(";")
        if part.strip()
    ]

    def key_name(value):
        return "".join(character for character in str(value).casefold() if character.isalnum())

    available = {key_name(name): str(name) for name in label_fields}
    unit_price_aliases = ("Unit_Price", "Unit Price", "Price_Per_Kg")
    message_keys = {key_name(name) for name in fields}
    unit_price_was_supplied = any(key_name(alias) in message_keys for alias in unit_price_aliases)
    unit_price_label_keys = {"hfhupemark", "unitprice", "pricekg", "priceperkg", "prijskg"}
    if not unit_price_was_supplied:
        requested.extend(
            field_name for field_key, field_name in available.items()
            if field_key in unit_price_label_keys
        )

    unknown = [name for name in requested if key_name(name) not in available]
    if unknown:
        raise ValueError(
            "OCR_Not_Applicable contains field(s) not present in the selected "
            "database label format: " + ", ".join(unknown)
        )
    return list(dict.fromkeys(available[key_name(name)] for name in requested))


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
