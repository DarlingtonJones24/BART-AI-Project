"""Export products and label layouts from World View into a catalog folder.

The camera cannot reach the World View database, so BART on the camera reads
this folder instead (setting BART_CATALOG_DIR). Run this on the PC that has
the database, then copy the folder to the camera with the app.

    ..\\.venv\\Scripts\\python.exe tools\\export_catalog.py
    ..\\.venv\\Scripts\\python.exe tools\\export_catalog.py --plu 71380 --plu 73700
    ..\\.venv\\Scripts\\python.exe tools\\export_catalog.py --inspect --plu 71380

Output (default folder: catalog\\):

    catalog\\products.json     per PLU: name and fields (Labeller1/2, dates, prices)
    catalog\\labels\\*.xml      one label layout per label name
    catalog\\manifest.json     when it was exported and what is in it

Export again whenever products or labels change in World View; BART on the
camera only knows what is in the catalog. A product that is missing from the
catalog is always rejected.
"""

import argparse
import json
import shutil
import os
import sys
from datetime import datetime
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIR / "src"))

# Always read from the database here, even if BART_CATALOG_DIR is set.
os.environ.pop("BART_CATALOG_DIR", None)

from get_label import connect_sql, safe_file_name  # noqa: E402
from product_catalog import LABELLER_FIELDS, read_products_sql  # noqa: E402


def read_all_labels(connection):
    """(ID, name, layout XML) of every enabled label, in one query."""
    cursor = connection.cursor()
    cursor.execute(
        """
        SELECT CAST(Label.LabelID AS NVARCHAR(50)),
               CAST(Label.LabelName AS NVARCHAR(MAX)),
               CAST(LabelFormat.FormatData AS NVARCHAR(MAX))
        FROM dbo.Label
        INNER JOIN dbo.LabelFormat
            ON dbo.LabelFormat.LabelFormatName = dbo.Label.LabelFormat
        WHERE dbo.Label.Enabled = 1
        """
    )
    labels = []
    for label_id, name, xml_text in cursor.fetchall():
        if label_id is None or xml_text is None:
            continue
        labels.append((str(label_id).strip(), str(name or "").strip(), str(xml_text)))
    return labels


def inspect(connection, plu_numbers):
    """Print the tables BART relies on, to check the database layout."""
    cursor = connection.cursor()
    for table in ("PLU", "PLUData", "Label", "LabelFormat"):
        cursor.execute(
            "SELECT COLUMN_NAME, DATA_TYPE FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_NAME = ? ORDER BY ORDINAL_POSITION",
            table,
        )
        rows = cursor.fetchall()
        print(f"\n{table}: " + (", ".join(f"{r[0]} ({r[1]})" for r in rows) or "TABLE NOT FOUND"))
    if plu_numbers:
        products = read_products_sql(plu_numbers, connection=connection)
        for plu in plu_numbers:
            entry = products.get(str(plu).lstrip("0"))
            print(f"\nPLU {plu}: " + ("NOT FOUND" if entry is None else entry.get("name", "")))
            if entry:
                for name, value in entry["fields"].items():
                    if value["data"] or value["format"]:
                        print(f"  {name} = {value['data']!r}  (format {value['format']!r})")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default=str(PROJECT_DIR / "catalog"), help="catalog folder")
    parser.add_argument("--plu", action="append", default=[], help="export only these PLU numbers")
    parser.add_argument("--inspect", action="store_true", help="only show the database layout")
    args = parser.parse_args()

    connection = connect_sql()
    try:
        if args.inspect:
            inspect(connection, args.plu)
            return 0

        products = read_products_sql(args.plu or None, connection=connection)
        if not products:
            print("No products found in PLUData." + (" Check the --plu numbers." if args.plu else ""))
            return 1

        labels = read_all_labels(connection)
    finally:
        connection.close()

    # Label names the products refer to (exact, including [E][REV]).
    used_by_products = {
        str(entry["fields"].get(field, {}).get("data", "")).strip()
        for entry in products.values()
        for field in LABELLER_FIELDS
    } - {"", "-1", "0"}


    out_dir = Path(args.out)
    labels_dir = out_dir / "labels"
    by_id_dir = labels_dir / "by_id"
    if labels_dir.exists():
        shutil.rmtree(labels_dir)
    by_id_dir.mkdir(parents=True)

    # Every layout under its ID (what the Digi sends, always unique) ...
    name_count = {}
    for label_id, name, _ in labels:
        name_count[name] = name_count.get(name, 0) + 1
    for label_id, name, xml_text in labels:
        (by_id_dir / f"{label_id}.xml").write_text(xml_text, encoding="utf-8")
    # ... and under its full name when that name is unique.
    duplicates = sorted(name for name, count in name_count.items() if count > 1)
    for label_id, name, xml_text in labels:
        if name_count[name] == 1:
            (labels_dir / (safe_file_name(name) + ".xml")).write_text(xml_text, encoding="utf-8")

    ids = {label_id for label_id, _, _ in labels}
    names = {name for _, name, _ in labels if name_count[name] == 1}
    missing = sorted(
        ref for ref in used_by_products
        if ref not in names and not (ref.isdigit() and ref in ids)
    )
    (out_dir / "products.json").write_text(
        json.dumps({"products": products}, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    manifest = {
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "source": "World View database",
        "products": len(products),
        "labels": len(labels),
        "duplicate_label_names": duplicates,
        "labels_missing": missing,
    }
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")

    print(f"Exported {len(products)} products and {len(labels)} label layouts to {out_dir}")
    by_id = {label_id: name for label_id, name, _ in labels}
    for wanted in ("124", "83"):
        print(f"  label ID {wanted}: " + (f"OK ({by_id[wanted]})" if wanted in by_id else "NOT FOUND in World View"))
    if duplicates:
        print(f"  {len(duplicates)} label names are used by more than one label; "
              "those are only found by their ID (which the Digi sends).")
    if missing:
        print("WARNING: products refer to these labels, which have no layout: " + ", ".join(missing))
    return 0


if __name__ == "__main__":
    sys.exit(main())
