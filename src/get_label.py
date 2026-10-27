"""Get label layouts from the World View database.

    ..\\.venv\\Scripts\\python.exe src\\get_label.py BOT103
"""

import sys
from pathlib import Path

import pyodbc

from app_log import log
from fill_label import fill_format_xml

SERVER = r"localhost\SQLEXPRESS"
DATABASE = "WorldView"
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
BART_FILENAME = "XML_data.xml"
CONN = (
    "Driver={ODBC Driver 17 for SQL Server};"
    f"Server={SERVER};"
    f"Database={DATABASE};"
    "Trusted_Connection=yes;"
    "TrustServerCertificate=yes;"
)


def fetch_layouts(names):
    """One SQL connection for every unique non-empty name."""
    wanted = []
    for name in names:
        if name and name not in wanted:
            wanted.append(name)

    layouts = {}
    if not wanted:
        return layouts

    conn = pyodbc.connect(CONN)
    try:
        cursor = conn.cursor()
        for name in wanted:
            cursor.execute(
                """
                SELECT LabelFormat.FormatData
                FROM dbo.Label
                INNER JOIN dbo.LabelFormat
                    ON dbo.LabelFormat.LabelFormatName = dbo.Label.LabelFormat
                WHERE dbo.Label.LabelName = ?
                  AND dbo.Label.Enabled = 1
                """,
                name,
            )
            rows = cursor.fetchall()
            if not rows:
                # Also allow callers to supply the exact format name directly.
                cursor.execute(
                    "SELECT FormatData FROM dbo.LabelFormat WHERE LabelFormatName = ?",
                    name,
                )
                rows = cursor.fetchall()
            if len(rows) == 0:
                log("FAIL No label named " + name)
                continue
            if len(rows) > 1:
                log("FAIL More than one label named " + name)
                continue
            if rows[0][0] is None:
                log("FAIL Label has no FormatData: " + name)
                continue
            layouts[name] = str(rows[0][0])
    finally:
        conn.close()
    return layouts


def get_label_xml(label_name):
    layouts = fetch_layouts([label_name])
    if label_name not in layouts:
        raise LookupError("No label named " + label_name)
    return layouts[label_name]


def save_label_xml(label_name, xml_text=None):
    if xml_text is None:
        xml_text = get_label_xml(label_name)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = "".join(
        character if character.isalnum() or character in "-_." else "_"
        for character in str(label_name)
    ).strip("._")
    if not safe_name:
        raise ValueError("The label name cannot be used as a filename")
    out_file = OUTPUT_DIR / ("label_" + safe_name + ".xml")
    out_file.write_text(xml_text, encoding="utf-8")
    return out_file


def write_bart_xml(xml_text):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    out_file = OUTPUT_DIR / BART_FILENAME
    out_file.write_text(xml_text, encoding="utf-8")
    return out_file


def deliver_bart_label(label_name, fields=None):
    xml_text = get_label_xml(label_name)
    if fields:
        xml_text, filled = fill_format_xml(xml_text, fields)
        if filled:
            log("filled " + ", ".join(filled))
        else:
            log("no label fields matched Omega values")
    return write_bart_xml(xml_text)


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
