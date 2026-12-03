"""Find which World View label a Digi label reference (e.g. "124") points to.

The Digi sends Labeller1="124", but "124" is not a label NAME in World View.
This searches every column of the label tables for the value and shows the
matching labels, so BART can be told which column the Digi uses.

    ..\\.venv\\Scripts\\python.exe tools\\find_label.py 124 83
"""

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
os.environ.pop("BART_CATALOG_DIR", None)

from get_label import connect_sql  # noqa: E402


def columns(cursor, table):
    cursor.execute(
        "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
        "WHERE TABLE_NAME = ? ORDER BY ORDINAL_POSITION",
        table,
    )
    return [(row[0], row[1]) for row in cursor.fetchall()]


TEXT_TYPES_SKIP = {"image", "varbinary", "binary", "timestamp", "xml"}


def search(cursor, table, value, show):
    found = 0
    table_columns = columns(cursor, table)
    names = {name.lower(): name for name, _ in table_columns}
    shown = [names[c.lower()] for c in show if c.lower() in names]
    for name, data_type in table_columns:
        if data_type.lower() in TEXT_TYPES_SKIP or data_type.lower() in ("ntext", "text"):
            continue
        select = ", ".join(f"CAST([{c}] AS NVARCHAR(200))" for c in shown) or "1"
        try:
            cursor.execute(
                f"SELECT TOP 5 {select} FROM dbo.[{table}] "
                f"WHERE CAST([{name}] AS NVARCHAR(200)) = ?",
                value,
            )
            rows = cursor.fetchall()
        except Exception:
            continue
        for row in rows:
            found += 1
            details = ", ".join(f"{c}={v}" for c, v in zip(shown, row))
            print(f"  {table}.{name} = {value}  ->  {details}")
    return found


def main():
    values = sys.argv[1:] or ["124"]
    connection = connect_sql()
    try:
        cursor = connection.cursor()
        for table in ("Label", "LabelFormat"):
            print(f"{table} columns: " + ", ".join(f"{n} ({t})" for n, t in columns(cursor, table)))
        for value in values:
            print(f"\nSearching for {value!r}:")
            found = search(cursor, "Label", value, ["LabelName", "LabelFormat", "Enabled"])
            found += search(cursor, "LabelFormat", value, ["LabelFormatName"])
            if not found:
                print("  not found in Label or LabelFormat")
    finally:
        connection.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
