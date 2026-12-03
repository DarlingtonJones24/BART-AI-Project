"""Product data per PLU number, to complete the Digi's pack message.

The Digi's message gives the PLU number, the price and the weight, but not
which label layout is printed or the best-before date. World View keeps those
per product in the PLUData table (written there by Omega's "write PLU"):

    Labeller1 / Labeller2   label name, e.g. "NewPrivateRegulier[E][REV]"
    Best Before Date        days after the pack date, e.g. "9"
    Use By Date             days after the pack date
    Unit Price              price per kg, e.g. "6.49"

Two sources, the same as for label layouts (see get_label.py):

* BART_CATALOG_DIR not set -> World View database (PC with SQL Server)
* BART_CATALOG_DIR set     -> <folder>/products.json, made by
                              tools/export_catalog.py (used on the camera)

Rules that keep this safe:

* A value that is in the Digi's message is never replaced.
* A best-before date is only calculated from the message's own Pack_Date,
  never from today's date, so a delayed message cannot shift the date.
* Anything that cannot be worked out is left out. BART then reports the
  field as missing and rejects the pack ("when in doubt, reject").
"""

import json
from datetime import datetime, timedelta

from get_label import catalog_dir, connect_sql

# Catalog field name -> message attribute BART understands.
DATE_FIELDS = (("Best Before Date", "Best_Before_Date"), ("Use By Date", "Use_By_Date"))
LABELLER_FIELDS = ("Labeller1", "Labeller2")


def clean_label_name(name):
    """NewPrivateRegulier[E][REV] -> NewPrivateRegulier (World View label name)."""
    text = str(name or "")
    if "[" in text:
        text = text[: text.find("[")]
    return text.strip()


def normalize_plu(value):
    """'071380' and '71380' are the same product."""
    text = str(value or "").strip()
    return text.lstrip("0") or text


# ----------------------------------------------------------------- SQL source

def plu_data_columns(cursor):
    """Find the PLUData column names (the World View schema is not documented)."""
    cursor.execute(
        "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'PLUData'"
    )
    columns = [row[0] for row in cursor.fetchall()]
    by_key = {column.lower(): column for column in columns}
    needed = {"pluid", "fieldname", "fielddata"}
    if not needed.issubset(by_key):
        raise LookupError(
            "The PLUData table does not have the expected columns PLUID, FieldName "
            "and FieldData. Columns found: " + (", ".join(columns) or "(no PLUData table)")
            + ". Run: python tools\\export_catalog.py --inspect"
        )
    return by_key


def read_products_sql(plu_numbers=None, connection=None):
    """{plu: {"fields": {FieldName: {"data": .., "format": ..}}}} from World View."""
    conn = connection or connect_sql()
    try:
        cursor = conn.cursor()
        cols = plu_data_columns(cursor)
        select = [cols["pluid"], cols["fieldname"], cols["fielddata"]]
        has_parameter = "parameter1" in cols
        if has_parameter:
            select.append(cols["parameter1"])
        # World View uses column types the ODBC driver cannot read directly
        # (e.g. sql_variant, "ODBC SQL type -16"), so SQL Server converts
        # every column to plain text first.
        sql = (
            "SELECT "
            + ", ".join(f"CAST([{c}] AS NVARCHAR(MAX))" for c in select)
            + " FROM dbo.PLUData"
        )
        params = []
        if plu_numbers:
            wanted = sorted({normalize_plu(p) for p in plu_numbers})
            sql += f" WHERE [{cols['pluid']}] IN (" + ", ".join("?" for _ in wanted) + ")"
            params = wanted
        cursor.execute(sql, *params)
        products = {}
        for row in cursor.fetchall():
            plu = normalize_plu(row[0])
            name = str(row[1] or "").strip()
            if not name:
                continue
            entry = products.setdefault(plu, {"fields": {}})
            entry["fields"][name] = {
                "data": "" if row[2] is None else str(row[2]).strip(),
                "format": (str(row[3] or "").strip() if has_parameter else ""),
            }

        # Product names are handy in logs; the PLU table layout may differ.
        try:
            cursor.execute(
                "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS WHERE TABLE_NAME = 'PLU'"
            )
            plu_cols = {row[0].lower(): row[0] for row in cursor.fetchall()}
            if {"pluid", "pluname"}.issubset(plu_cols) and products:
                keys = sorted(products)
                cursor.execute(
                    f"SELECT CAST([{plu_cols['pluid']}] AS NVARCHAR(MAX)), "
                    f"CAST([{plu_cols['pluname']}] AS NVARCHAR(MAX)) FROM dbo.PLU "
                    f"WHERE [{plu_cols['pluid']}] IN (" + ", ".join("?" for _ in keys) + ")",
                    *keys,
                )
                for plu, name in cursor.fetchall():
                    entry = products.get(normalize_plu(plu))
                    if entry is not None:
                        entry["name"] = str(name or "").strip()
        except Exception:
            pass
        return products
    finally:
        if connection is None:
            conn.close()


# ---------------------------------------------------------------- file source

_file_cache = {"path": None, "mtime": None, "products": None}


def read_products_file():
    """products.json from the exported catalog; reloaded when the file changes."""
    path = catalog_dir() / "products.json"
    if not path.is_file():
        raise LookupError(
            f"Product catalog not found: {path}. "
            "Export it on the PC: python tools\\export_catalog.py"
        )
    mtime = path.stat().st_mtime
    if _file_cache["path"] != path or _file_cache["mtime"] != mtime:
        data = json.loads(path.read_text(encoding="utf-8"))
        products = data.get("products", data)
        _file_cache.update(
            path=path,
            mtime=mtime,
            products={normalize_plu(k): v for k, v in products.items()},
        )
    return _file_cache["products"]


def lookup_product(plu_number):
    """Catalog entry for one PLU, or None when the product is unknown."""
    plu = normalize_plu(plu_number)
    if not plu:
        return None
    if catalog_dir() is not None:
        return read_products_file().get(plu)
    return read_products_sql([plu]).get(plu)


# ----------------------------------------------------------------- enrichment

def parse_pack_date(value):
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d", "%d-%m-%Y %H:%M:%S", "%d-%m-%Y"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def format_label_date(when, fmt):
    """World View date format (Parameter1) -> text as printed on the label."""
    pattern = (fmt or "dd-mm-yy").strip().lower()
    if pattern == "dd-mm-yyyy":
        return when.strftime("%d-%m-%Y")
    if pattern == "dd-mm-yy":
        return when.strftime("%d-%m-%y")
    if pattern == "dd/mm/yy":
        return when.strftime("%d/%m/%y")
    if pattern == "dd/mm/yyyy":
        return when.strftime("%d/%m/%Y")
    if pattern == "dd.mm.yy":
        return when.strftime("%d.%m.%y")
    return when.strftime("%d-%m-%y")


def has_value(fields, name):
    return bool(str(fields.get(name, "")).strip())


def enrich_message_fields(fields, product=None):
    """Return (fields completed from the catalog, list of notes).

    `product` can be given directly (for tests); otherwise it is looked up
    by the message's Plu_Number.
    """
    result = dict(fields)
    notes = []
    plu = result.get("Plu_Number", "")
    if product is None:
        product = lookup_product(plu)
    if product is None:
        notes.append(f"PLU {plu or '(none)'} is not in the product catalog")
        return result, notes

    catalog = product.get("fields", {})

    def catalog_value(name):
        entry = catalog.get(name) or {}
        return str(entry.get("data", "")).strip(), str(entry.get("format", "")).strip()

    # Label names. Only fill them when the message has no label reference at
    # all, so a label sent by the Digi is never mixed with catalog labels.
    if not any(
        str(key).lower().startswith("labeller") and str(value).strip()
        for key, value in result.items()
    ):
        for name in LABELLER_FIELDS:
            value, _ = catalog_value(name)
            # World View label names include the [E][REV] part: keep it exact.
            label = str(value or "").strip()
            if label and label not in ("-1", "0"):
                result[name] = label
                notes.append(f"{name}={label} from catalog")

    # Dates: days after the pack date in the message.
    pack_date = parse_pack_date(result.get("Pack_Date"))
    for catalog_name, attribute in DATE_FIELDS:
        if has_value(result, attribute):
            continue
        value, fmt = catalog_value(catalog_name)
        if not value:
            continue
        try:
            days = int(value)
        except ValueError:
            notes.append(f"{catalog_name} in catalog is not a number of days ({value!r}); not used")
            continue
        if pack_date is None:
            notes.append(f"{catalog_name} not calculated: message has no valid Pack_Date")
            continue
        when = pack_date + timedelta(days=days)
        result[attribute] = format_label_date(when, fmt)
        notes.append(f"{attribute}={result[attribute]} (Pack_Date + {days} days)")

    # Price per kg, only when the Digi did not send it.
    if not has_value(result, "Unit_Price"):
        value, _ = catalog_value("Unit Price")
        if value:
            result["Unit_Price"] = value
            notes.append(f"Unit_Price={value} from catalog")

    return result, notes
