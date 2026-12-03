"""Live demo of the BART operator screen, on your laptop.

Runs the REAL screen server (src/bart_dashboard.py, the same code BART runs on
the camera) and feeds it a simulated packing line: Digi messages, approved
packs, wrong labels, unreadable labels and alarms, at line speed.
Only the packs are simulated; the server, the page and the data are the real
ones.

    python tools\\screen_demo.py            (test mode, as on the line now)
    python tools\\screen_demo.py --live     (reject signal ON)

Then watch http://localhost:8080 (opens by itself).
Press Ctrl+C to stop: the screen then shows "GEEN VERBINDING MET BART",
exactly what operators see when BART stops.
"""

import argparse
import random
import sys
import threading
import time
import webbrowser
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
from bart_dashboard import screen  # noqa: E402

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:          # the screen still works, only without photos
    Image = None

PRODUCTS = [
    {"plu": "71380", "name": "Shoarmareepjes 250g BL1", "label": "124", "per_kg": 11.96, "grams": 250},
    {"plu": "71350", "name": "Pittige varkens shoarma reepjes BL1", "label": "124", "per_kg": 13.16, "grams": 400},
    {"plu": "72090", "name": "Excellent Entrecote", "label": "83", "per_kg": 34.30, "grams": 300},
]


def nl(number, decimals):
    return f"{number:.{decimals}f}".replace(".", ",")


def font(size):
    for name in ("arialbd.ttf", "arial.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def pack_photo(product, values, wrong=(), unreadable=False):
    """A simple drawing of the pack under the camera (stands in for the real photo)."""
    if Image is None:
        return None
    image = Image.new("RGB", (960, 720), (38, 46, 40))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((170, 90, 790, 630), 36, fill=(201, 160, 138))
    draw.rounded_rectangle((210, 130, 750, 590), 26, fill=(178, 74, 52))
    label = Image.new("RGBA", (360, 260), (250, 250, 244, 255))
    ldraw = ImageDraw.Draw(label)
    ldraw.text((18, 16), product["name"][:26], fill=(20, 20, 20), font=font(22))
    rows = [("Weight", values["Weight"] + " kg"), ("Pack Price", "€ " + values["Pack Price"]),
            ("Best Before Date", "THT " + values["Best Before Date"])]
    for row, (field, text) in enumerate(rows):
        y = 64 + row * 60
        ldraw.text((18, y), text, fill=(15, 15, 15), font=font(36))
        if field in wrong:
            ldraw.rectangle((10, y - 6, 300, y + 46), outline=(230, 40, 30), width=5)
    angle = random.uniform(-6, 6)
    if unreadable:
        label = label.crop((0, 0, 360, 120))          # label half folded away
        angle = 38
    label = label.rotate(angle, expand=True)
    image.paste(label, (300, 230), label)
    if unreadable:
        draw.rectangle((0, 0, 960, 720), outline=(230, 40, 30), width=8)
    return image


def one_pack(kind):
    product = random.choice(PRODUCTS[:2]) if kind != "entrecote" else PRODUCTS[2]
    weight = product["grams"] / 1000 + random.uniform(-0.012, 0.012)
    price = weight * product["per_kg"]
    expected = {
        "Weight": nl(weight, 3),
        "Pack Price": nl(price, 2),
        "Best Before Date": (date.today() + timedelta(days=10)).strftime("%d-%m-%y"),
    }
    screen.message_received()
    time.sleep(random.uniform(0.38, 0.46))                     # photo + OCR + decision

    if kind == "no_label":       # Digi sent Labeller1="" -> rejected before any photo
        screen.result("REJECTED", "REJECTED_UNVERIFIABLE_MESSAGE", plu=product["plu"],
                      product=product["name"], reason="no label reference in the Digi message")
        return
    if kind == "unreadable":
        screen.result("REJECTED", "REJECTED_NO_USABLE_FRAME", plu=product["plu"], product=product["name"],
                      label=product["label"], photo_nr=next_photo())
        screen.reject_photo(pack_photo(product, expected, unreadable=True))
        return

    read = dict(expected)
    wrong = []
    if kind == "wrong_weight":
        read["Weight"] = nl(weight + 0.152, 3)
        read["Pack Price"] = nl((weight + 0.152) * product["per_kg"], 2)
        wrong = ["Weight", "Pack Price"]
    elif kind == "wrong_date":
        read["Best Before Date"] = (date.today() + timedelta(days=3)).strftime("%d-%m-%y")
        wrong = ["Best Before Date"]
    fields = [{"name": name, "expected": expected[name], "read": read[name], "ok": name not in wrong}
              for name in ("Weight", "Pack Price", "Best Before Date")]
    approved = not wrong
    screen.result("APPROVED" if approved else "REJECTED", "VERIFIED" if approved else "VERIFICATION_FAILED",
                  fields=fields, plu=product["plu"], product=product["name"], label=product["label"],
                  photo_nr=next_photo(), duration_ms=random.uniform(380, 460))
    if not approved:
        screen.reject_photo(pack_photo(product, read, wrong=wrong))


photo_counter = [0]


def next_photo():
    photo_counter[0] += 1
    return photo_counter[0]


# One "shift minute" of the line, repeated. Mostly good packs, with each
# situation an operator can meet.
SCRIPT = (["ok"] * 8 + ["wrong_weight"] + ["ok"] * 6 + ["unreadable"] + ["ok"] * 7
          + ["wrong_date"] + ["ok"] * 5 + ["no_label"] + ["ok"] * 6
          + ["alarm_no_pack"] + ["ok"] * 5
          + ["wrong_weight", "wrong_weight", "wrong_weight"]          # 3 in a row -> alarm
          + ["ok"] * 6 + ["pause"])


def run_line(seconds_per_pack):
    while True:
        for step in SCRIPT:
            if step == "pause":
                print("  line paused 20 s (Digi light shows the time since the last message)")
                time.sleep(20)
                continue
            if step == "alarm_no_pack":
                screen.message_received()
                screen.alarm("MESSAGE_WITHOUT_PACK", "Digi-bericht zonder pak onder de camera.", seconds=8)
                print("  alarm: Digi message without a pack")
                time.sleep(seconds_per_pack)
                continue
            one_pack(step)
            if step != "ok":
                print(f"  reject: {step}")
            time.sleep(max(0.1, seconds_per_pack - 0.42))


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--live", action="store_true", help="show the screen with the reject signal ON")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--speed", type=float, default=1.2, help="seconds per pack (default 1.2)")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()

    screen.configure(test_mode=not args.live, trigger_mode="message", line="Demo")
    if not screen.start(port=args.port, host="127.0.0.1"):
        sys.exit(f"Port {args.port} is busy. Try: python tools\\screen_demo.py --port 8090")
    time.sleep(2)                       # "connecting to the camera"
    screen.camera(True)
    url = f"http://localhost:{args.port}"
    print(f"\nBART screen demo running: {url}")
    print("Press Ctrl+C to stop (the screen then shows what operators see when BART stops).\n")
    if not args.no_browser:
        webbrowser.open(url)
    threading.Thread(target=run_line, args=(args.speed,), daemon=True).start()
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("Demo stopped.")


if __name__ == "__main__":
    main()
