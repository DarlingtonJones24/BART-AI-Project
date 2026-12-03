"""Get label layouts, from the World View database or from exported files.

Two sources, chosen with the BART_CATALOG_DIR setting:

* not set   -> SQL Server (World View database). Used on a PC that has the
               database, such as the laptop with localhost\\SQLEXPRESS.
* set       -> files in <BART_CATALOG_DIR>/labels/<label name>.xml. Used on
               the camera, which cannot reach the database. Create the files
               on the PC with:  python tools\\export_catalog.py

    ..\\.venv\\Scripts\\python.exe src\\get_label.py BOT103
"""

import os
import sys
from pathlib import Path

from app_log import log
from fill_label import fill_format_xml

SERVER = os.environ.get("BART_SQL_SERVER", r"localhost\SQLEXPRESS")
DATABASE = os.environ.get("BART_SQL_DATABASE", "WorldView")
ODBC_DRIVER = os.environ.get("BART_SQL_DRIVER", "ODBC Driver 17 for SQL Server")
OUTPUT_DIR = Path(__file__).resolve().parents[1] / "output"
BART_FILENAME = "XML_data.xml"


def connection_string():
    return (
        f"Driver={{{ODBC_DRIVER}}};"
        f"Server={SERVER};"
        f"Database={DATABASE};"
        "Trusted_Connection=yes;"
        "TrustServerCertificate=yes;"
    )


def connect_sql():
    """Open a World View connection. pyodbc is only needed on the PC."""
    try:
        import pyodbc
    except ImportError as error:
        raise LookupError(
            "pyodbc is not installed, so the World View database cannot be used. "
            "On the camera, set BART_CATALOG_DIR to the exported catalog folder."
        ) from error
    return pyodbc.connect(connection_string(), timeout=5)


def catalog_dir():
    """The exported catalog folder, or None when the database is used."""
    value = os.environ.get("BART_CATALOG_DIR", "").strip()
    return Path(value) if value else None


def safe_file_name(name):
    """Label name -> file name. Same rule for export and lookup."""
    safe = "".join(
        character if character.isalnum() or character in "-_." else "_"
        for character in str(name)
    ).strip("._")
    if not safe:
        raise ValueError("The label name cannot be used as a filename: " + repr(name))
    return safe


def is_label_id(reference):
    """The Digi sends the label's ID (Label.LabelID, e.g. "124"), not its name.

    BART_LABEL_REFERENCE=name turns this off (references are names only).
    """
    text = str(reference).strip()
    return text.isdigit() and os.environ.get("BART_LABEL_REFERENCE", "id").lower() != "name"


def base_label_name(name):
    """NewPrivateRegulier[E][REV] -> NewPrivateRegulier (fallback only)."""
    text = str(name or "")
    return text[: text.find("[")].strip() if "[" in text else text.strip()


LAYOUT_BY_ID_SQL = """
    SELECT LabelFormat.FormatData
    FROM dbo.Label
    INNER JOIN dbo.LabelFormat
        ON dbo.LabelFormat.LabelFormatName = dbo.Label.LabelFormat
    WHERE dbo.Label.LabelID = ?
      AND dbo.Label.Enabled = 1
"""

LAYOUT_BY_NAME_SQL = """
    SELECT LabelFormat.FormatData
    FROM dbo.Label
    INNER JOIN dbo.LabelFormat
        ON dbo.LabelFormat.LabelFormatName = dbo.Label.LabelFormat
    WHERE dbo.Label.LabelName = ?
      AND dbo.Label.Enabled = 1
"""


def fetch_layouts(names, connection=None):
    """Read layouts from SQL with one connection for every unique reference.

    Order: label ID (what the Digi sends) -> exact label name -> name without
    [..] suffix -> label format name. A name that matches more than one label
    is refused, because BART cannot know which layout is printed.
    """
    wanted = []
    for name in names:
        if name and name not in wanted:
            wanted.append(name)

    layouts = {}
    if not wanted:
        return layouts

    conn = connection or connect_sql()
    try:
        cursor = conn.cursor()
        for name in wanted:
            rows = []
            if is_label_id(name):
                cursor.execute(LAYOUT_BY_ID_SQL, int(name))
                rows = cursor.fetchall()
            if not rows:
                cursor.execute(LAYOUT_BY_NAME_SQL, name)
                rows = cursor.fetchall()
            if not rows and base_label_name(name) != name:
                cursor.execute(LAYOUT_BY_NAME_SQL, base_label_name(name))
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
        if connection is None:
            conn.close()
    return layouts


def layout_file_candidates(label_name):
    """Catalog files to try, in the same order as the database lookup."""
    labels = catalog_dir() / "labels"
    candidates = []
    if is_label_id(label_name):
        candidates.append(labels / "by_id" / (str(label_name).strip() + ".xml"))
    candidates.append(labels / (safe_file_name(label_name) + ".xml"))
    if base_label_name(label_name) and base_label_name(label_name) != str(label_name).strip():
        candidates.append(labels / (safe_file_name(base_label_name(label_name)) + ".xml"))
    return candidates


def read_layout_file(label_name):
    for path in layout_file_candidates(label_name):
        if path.is_file():
            return path.read_text(encoding="utf-8")
    raise LookupError(
        f"No label {label_name} in the catalog (looked for "
        + ", ".join(p.name if p.parent.name == "labels" else "by_id/" + p.name
                    for p in layout_file_candidates(label_name))
        + "). Export the catalog again on the PC: python tools\\export_catalog.py"
    )


# Layouts are read once and remembered, so a run of the same product does
# not ask the database (or the disk) again for every pack.
#   catalog files : reloaded automatically when the file changes
#   database      : reloaded after BART_LABEL_CACHE_SECONDS (default 300)
_layout_cache = {}


def get_label_xml(label_name):
    import time
    if catalog_dir() is not None:
        stamp = None
        for path in layout_file_candidates(label_name):
            if path.is_file():
                stamp = (str(path), path.stat().st_mtime)
                break
        cached = _layout_cache.get(("file", label_name))
        if cached and stamp is not None and cached[0] == stamp:
            return cached[1]
        xml_text = read_layout_file(label_name)
        _layout_cache[("file", label_name)] = (stamp, xml_text)
        return xml_text

    max_age = float(os.environ.get("BART_LABEL_CACHE_SECONDS", "300"))
    cached = _layout_cache.get(("sql", label_name))
    if cached and time.monotonic() - cached[0] < max_age:
        return cached[1]
    layouts = fetch_layouts([label_name])
    if label_name not in layouts:
        raise LookupError("No label named " + label_name)
    _layout_cache[("sql", label_name)] = (time.monotonic(), layouts[label_name])
    return layouts[label_name]


def save_label_xml(label_name, xml_text=None, output_dir=None):
    if xml_text is None:
        xml_text = get_label_xml(label_name)
    folder = Path(output_dir) if output_dir else OUTPUT_DIR
    folder.mkdir(parents=True, exist_ok=True)
    out_file = folder / ("label_" + safe_file_name(label_name) + ".xml")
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
