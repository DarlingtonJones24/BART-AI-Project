"""Get one label layout from the World View database by name.

    python src\\get_label.py BOT103
"""

import sys
from pathlib import Path

import pyodbc

SERVER = r"localhost\SQLEXPRESS01"
DATABASE = "WorldView"
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
BART_FILENAME = "XML_data.xml"


def get_label_xml(label_name):
    conn = pyodbc.connect(
        "Driver={ODBC Driver 17 for SQL Server};"
        f"Server={SERVER};"
        f"Database={DATABASE};"
        "Trusted_Connection=yes;"
    )
    cursor = conn.cursor()
    cursor.execute(
        "SELECT FormatData FROM dbo.LabelFormat WHERE LabelFormatName = ?",
        label_name,
    )
    rows = cursor.fetchall()
    conn.close()

    if len(rows) == 0:
        raise LookupError("No label named " + label_name)
    if len(rows) > 1:
        raise LookupError("More than one label named " + label_name)
    if rows[0][0] is None:
        raise ValueError("Label has no FormatData: " + label_name)

    return str(rows[0][0])


def save_label_xml(label_name):
    xml_text = get_label_xml(label_name)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUTPUT_DIR / ("label_" + label_name + ".xml")
    out_file.write_text(xml_text, encoding="utf-8")
    return out_file


def deliver_bart_label(label_name):
    """Write the layout BART reads (same FormatData, fixed filename)."""
    xml_text = get_label_xml(label_name)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUTPUT_DIR / BART_FILENAME
    out_file.write_text(xml_text, encoding="utf-8")
    return out_file


def main():
    label_name = sys.argv[1] if len(sys.argv) > 1 else "BOT103"
    try:
        out_file = save_label_xml(label_name)
    except (LookupError, ValueError) as err:
        print("Failed:", err)
        return 1
    print("Saved", label_name, "to", out_file)
    return 0


if __name__ == "__main__":
    sys.exit(main())
