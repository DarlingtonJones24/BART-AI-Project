"""Summarise a label definition so it can be read by eye.

FormatData comes out of the database as one very long line, which no editor
will show usefully. This prints the label's size and its fields as a table.

    python src\\inspect_label.py output\\label_01O_90.xml

Give it two files to compare them, e.g. the database version against the one
the BART vision model was actually fed:

    python src\\inspect_label.py output\\label_01O_90.xml reference\\XML_data.xml
"""

import sys
import xml.etree.ElementTree as ET
from pathlib import Path

# Properties that hold embedded base64 images; too long to ever print
IMAGE_PROPERTIES = {"GuideImage", "Image"}


def read_properties(element) -> dict:
    """Collect the <property name=".." value=".."/> children of one element."""
    return {
        prop.get("name"): prop.get("value")
        for prop in element.findall("property")
    }


def describe(path: Path) -> dict:
    root = ET.parse(path).getroot()
    header = read_properties(root)

    items = []
    for item in root.findall("./items/item"):
        props = read_properties(item)
        items.append(
            {
                "node_type": item.get("node_type"),
                "id": props.get("ID", ""),
                "field": props.get("Field", ""),
                "text": props.get("Text", ""),
                "x": props.get("X", ""),
                "y": props.get("Y", ""),
            }
        )

    return {
        "path": path,
        "name": header.get("LabelName", "?"),
        "width": header.get("Width", "?"),
        "height": header.get("Height", "?"),
        "images": sorted(k for k in header if k in IMAGE_PROPERTIES),
        "items": items,
    }


def print_report(label: dict) -> None:
    print(f"\n{label['path']}")
    print(f"  LabelName : {label['name']}")
    print(f"  Size      : {label['width']} x {label['height']} mm")
    print(f"  Items     : {len(label['items'])}")
    if label["images"]:
        print(f"  Embedded  : {', '.join(label['images'])}")

    print(f"\n  {'ID':>3}  {'NODE TYPE':<14} {'FIELD':<22} {'TEXT':<14} {'X':>7} {'Y':>7}")
    print(f"  {'-' * 3}  {'-' * 14} {'-' * 22} {'-' * 14} {'-' * 7} {'-' * 7}")
    for item in label["items"]:
        print(
            f"  {item['id']:>3}  {item['node_type']:<14} {item['field']:<22} "
            f"{item['text']:<14} {item['x']:>7} {item['y']:>7}"
        )


def print_comparison(left: dict, right: dict) -> None:
    left_fields = {i["field"] for i in left["items"] if i["field"]}
    right_fields = {i["field"] for i in right["items"] if i["field"]}

    print("\n" + "=" * 78)
    print("COMPARISON")
    print("=" * 78)
    print(f"  left  : {left['path'].name}  ({len(left['items'])} items)")
    print(f"  right : {right['path'].name}  ({len(right['items'])} items)")

    for heading, fields in (
        ("in both", sorted(left_fields & right_fields)),
        ("only on the left", sorted(left_fields - right_fields)),
        ("only on the right", sorted(right_fields - left_fields)),
    ):
        print(f"\n  {heading} ({len(fields)}):")
        for field in fields:
            print(f"    {field}")
        if not fields:
            print("    -")


def main() -> int:
    paths = [Path(arg) for arg in sys.argv[1:]]

    if not paths:
        print(__doc__)
        return 1

    labels = []
    for path in paths:
        if not path.exists():
            print(f"Not found: {path}")
            return 1
        labels.append(describe(path))

    for label in labels:
        print_report(label)

    if len(labels) == 2:
        print_comparison(labels[0], labels[1])

    return 0


if __name__ == "__main__":
    sys.exit(main())
