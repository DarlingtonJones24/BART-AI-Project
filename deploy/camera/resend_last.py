"""Send a real Digi pack message to BART again, from the camera itself.

Use this to test BART without the Digi: it takes the last FULL pack message
the Digi sent earlier (from messages_log.txt) and sends it to BART on this
camera (127.0.0.1:7000), as if Quick Send was pressed.

On the camera:
    python3 /data/bart/camera/resend_last.py          # send it once
    python3 /data/bart/camera/resend_last.py 5        # 5 times, 4 s apart
    python3 /data/bart/camera/resend_last.py list     # show the messages it can use
    python3 /data/bart/camera/resend_last.py 3 70010  # 3 times, last message of PLU 70010
"""
import socket
import sys
import time
import xml.etree.ElementTree as ET

LOG = "/data/bart/data/test_results/messages_log.txt"
PACK_FIELDS = ("pack_price", "nominal_weight", "weight", "weightnet", "best_before_date")


def full_messages():
    found = []
    try:
        lines = open(LOG, encoding="utf-8", errors="replace").read().splitlines()
    except OSError:
        sys.exit(f"No message log yet: {LOG}")
    for line in lines:
        parts = line.split(" | ", 2)
        if len(parts) != 3:
            continue
        try:
            root = ET.fromstring(parts[2])
        except ET.ParseError:
            continue
        fields = {k.lower(): v for k, v in root.attrib.items()}
        if fields.get("plu_number") and any(fields.get(name) for name in PACK_FIELDS):
            found.append((parts[0], parts[2], root.attrib))
    return found


messages = full_messages()
if not messages:
    sys.exit("No full pack message (with Plu_Number and values) found in the message log.")

if sys.argv[1:] == ["list"]:
    for stamp, _, fields in messages[-10:]:
        print(stamp, fields.get("Plu_Number"), fields.get("Plu_Name", ""), fields.get("Pack_Price", ""))
    sys.exit(0)

count = int(sys.argv[1]) if sys.argv[1:] else 1
if len(sys.argv) > 2:
    messages = [m for m in messages if m[2].get("Plu_Number") == sys.argv[2]]
    if not messages:
        sys.exit(f"No full message for PLU {sys.argv[2]} in the log (see: resend_last.py list).")
stamp, xml_text, fields = messages[-1]
print(f"Sending the message of {stamp}: PLU {fields.get('Plu_Number')} {fields.get('Plu_Name', '')}")
for number in range(count):
    with socket.create_connection(("127.0.0.1", 7000), timeout=5) as connection:
        connection.sendall(xml_text.encode("utf-8"))
    print(f"  sent {number + 1}/{count}")
    if number + 1 < count:
        time.sleep(4)
print("Done. The result appears in the sync / logs window.")
