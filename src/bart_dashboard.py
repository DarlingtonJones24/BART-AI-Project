"""BART operator screen: a small web server, separate from the checks.

BART reports what happens (message received, pack decided, photo of a
rejected pack). This module keeps that in memory and serves it to the
operator screen (web/dashboard.html) on http://<camera>:8080.

Rules, so the screen can never hurt the check:
  * every call from BART returns at once and never raises;
  * the photo thumbnail is made in a background thread;
  * if the server cannot start (port busy), BART simply runs without it;
  * the screen is read only: nothing here can change BART.

Turn it off with BART_DASHBOARD=0. Port: BART_DASHBOARD_PORT (default 8080).
Uses only the Python standard library (plus Pillow for the photo, if present).
"""

import atexit
import io
import json
import os
import threading
import time
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_DIR = Path(__file__).resolve().parent.parent / "web"
HISTORY_SIZE = 40
PHOTO_WIDTH = 640          # thumbnail width; about 30-50 kB per photo
PHOTOS_KEPT = 3            # only the newest few, in memory

# Shift changes at Hilton Foods Holland (06-14, 14-22, 22-06).
SHIFT_STARTS = (6, 14, 22)


def shift_of(moment):
    """(shift key, "06:00–14:00") for a datetime; counters reset when the key changes."""
    hour = moment.hour
    starts = sorted(SHIFT_STARTS)
    current = max((h for h in starts if h <= hour), default=starts[-1])
    day = moment.date()
    if hour < starts[0]:            # night shift that started yesterday
        day = datetime.fromordinal(moment.toordinal() - 1).date()
    following = starts[(starts.index(current) + 1) % len(starts)]
    return f"{day}_{current:02d}", f"{current:02d}:00–{following:02d}:00"


def _safe(method):
    """Never let a screen problem reach BART."""
    def wrapper(self, *args, **kwargs):
        try:
            return method(self, *args, **kwargs)
        except Exception as error:   # pragma: no cover - logged, never raised
            try:
                print(f"[screen] ignored error in {method.__name__}: {error}")
            except Exception:
                pass
            return None
    wrapper.__name__ = method.__name__
    return wrapper


class OperatorScreen:
    def __init__(self):
        self._lock = threading.Lock()
        self.line = os.environ.get("BART_LINE_NAME", "").strip()
        self.test_mode = False
        self.trigger_mode = "message"
        self.started = time.monotonic()
        self.camera_ok = None
        self.last_message_at = None
        self.counts = {"approved": 0, "rejected": 0}
        self.shift_key, self.shift_name = shift_of(datetime.now())
        self.last = None
        self.last_reject = None
        self.history = deque(maxlen=HISTORY_SIZE)
        self.alarms = {}              # code -> {"level", "code", "text", "until"}
        self.photos = {}              # photo id -> jpeg bytes
        self._photo_counter = 0
        self._result_counter = 0
        self.server = None

    # ------------------------------------------------------------ from BART
    @_safe
    def configure(self, test_mode=None, trigger_mode=None, line=None):
        with self._lock:
            if test_mode is not None:
                self.test_mode = bool(test_mode)
            if trigger_mode:
                self.trigger_mode = str(trigger_mode)
            if line:
                self.line = str(line)

    @_safe
    def camera(self, ok):
        with self._lock:
            self.camera_ok = bool(ok)

    @_safe
    def message_received(self):
        with self._lock:
            self.last_message_at = time.monotonic()

    @_safe
    def result(self, verdict, status, fields=None, plu="", product="", label="",
               photo_nr=None, duration_ms=None, reason=""):
        """One pack decided. verdict: "APPROVED" or "REJECTED"."""
        now = datetime.now()
        entry = {
            "id": None,
            "time": now.strftime("%H:%M:%S"),
            "photo_nr": photo_nr,
            "verdict": "APPROVED" if verdict == "APPROVED" else "REJECTED",
            "status": str(status or ""),
            "reason": str(reason or "")[:200],
            "plu": str(plu or ""),
            "product": str(product or ""),
            "label": str(label or ""),
            "duration_ms": None if duration_ms is None else round(float(duration_ms)),
            "fields": [self._field(f) for f in (fields or [])],
            "photo_url": None,
            "_at": time.monotonic(),
        }
        with self._lock:
            self._roll_shift(now)
            self._result_counter += 1
            entry["id"] = self._result_counter
            self.last = entry
            self.history.append({"time": entry["time"], "plu": entry["plu"], "verdict": entry["verdict"]})
            if entry["verdict"] == "APPROVED":
                self.counts["approved"] += 1
            else:
                self.counts["rejected"] += 1
                self.last_reject = entry
        self._save_counts()

    @_safe
    def reject_photo(self, frame):
        """Photo of the pack that was just rejected (BGR numpy frame or PIL image).

        It is only attached to the NEWEST result, and only when that result is
        a reject without a photo, decided in the last 10 s. Otherwise it is
        dropped: no photo is better than the photo of another pack.
        """
        with self._lock:
            target = self.last
            if (target is None or target["verdict"] != "REJECTED" or target.get("photo_url")
                    or target.get("_photo_pending") or time.monotonic() - target["_at"] > 10):
                return
            target["_photo_pending"] = True
        threading.Thread(target=self._make_photo, args=(frame, target), daemon=True).start()

    @_safe
    def alarm(self, code, text, seconds=None, level="red"):
        with self._lock:
            self.alarms[code] = {
                "level": level, "code": code, "text": text,
                "until": None if seconds is None else time.monotonic() + seconds,
            }

    @_safe
    def clear_alarm(self, code):
        with self._lock:
            self.alarms.pop(code, None)

    # ------------------------------------------------------------ internals
    @staticmethod
    def _field(field):
        expected = field.get("expected")
        read = field.get("read")
        ok = field.get("ok")
        if expected in (None, ""):
            ok = None
        return {
            "name": str(field.get("name", "")),
            "expected": "" if expected is None else str(expected),
            "read": "" if read is None else str(read),
            "ok": None if ok is None else bool(ok),
        }

    # Shift counts survive a BART restart (e.g. the low-memory restart).
    # Saved at most every 30 s, so the camera's storage is not worn.
    def _counts_file(self):
        base = os.environ.get("BART_DATA_DIR", "").strip()
        return Path(base) / "test_results" / "screen_counts.json" if base else None

    def load_counts(self):
        path = self._counts_file()
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path and path.exists() else None
        except (OSError, ValueError):
            data = None
        if data and data.get("shift") == self.shift_key:
            with self._lock:
                self.counts = {"approved": int(data.get("approved", 0)),
                               "rejected": int(data.get("rejected", 0))}

    def _save_counts(self, force=False):
        path = self._counts_file()
        now = time.monotonic()
        if path is None or (not force and now - getattr(self, "_saved_at", -1e9) < 30):
            return
        self._saved_at = now
        with self._lock:
            data = {"shift": self.shift_key, **self.counts}
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(".tmp")
            temporary.write_text(json.dumps(data), encoding="utf-8")
            os.replace(temporary, path)
        except OSError:
            pass

    def _roll_shift(self, now):
        key, name = shift_of(now)
        if key != self.shift_key:
            self.shift_key, self.shift_name = key, name
            self.counts = {"approved": 0, "rejected": 0}

    def _make_photo(self, frame, target):
        try:
            from PIL import Image
        except ImportError:
            return
        try:
            if isinstance(frame, Image.Image):
                image = frame.convert("RGB")
            else:
                image = Image.fromarray(frame[:, :, ::-1])     # BGR -> RGB
            if image.width > PHOTO_WIDTH:
                image = image.resize((PHOTO_WIDTH, round(image.height * PHOTO_WIDTH / image.width)))
            buffer = io.BytesIO()
            image.save(buffer, "JPEG", quality=75)
        except Exception as error:
            print(f"[screen] photo not made: {error}")
            target.pop("_photo_pending", None)
            return
        with self._lock:
            self._photo_counter += 1
            photo_id = self._photo_counter
            self.photos[photo_id] = buffer.getvalue()
            for old in sorted(self.photos)[:-PHOTOS_KEPT]:
                del self.photos[old]
            target["photo_url"] = f"/photo/{photo_id}.jpg"
            target.pop("_photo_pending", None)

    def status(self):
        now = time.monotonic()
        with self._lock:
            self._roll_shift(datetime.now())
            for code in [c for c, a in self.alarms.items() if a["until"] and a["until"] < now]:
                del self.alarms[code]
            return {
                "line": self.line,
                "bart": {
                    "running": True,
                    "test_mode": self.test_mode,
                    "trigger_mode": self.trigger_mode,
                    "uptime_s": round(now - self.started),
                },
                "camera": {"ok": self.camera_ok},
                "digi": {"last_message_age_s": None if self.last_message_at is None
                         else round(now - self.last_message_at)},
                "shift": self.shift_name,
                "counts": dict(self.counts),
                "last": self._public(self.last),
                "last_reject": self.last_reject and {
                    "photo_url": self.last_reject.get("photo_url"),
                    "time": self.last_reject["time"],
                    "reason_code": self.last_reject["status"],
                },
                "history": list(self.history)[-20:],
                "alarms": [{k: a[k] for k in ("level", "code", "text")} for a in self.alarms.values()],
            }

    @staticmethod
    def _public(entry):
        return None if entry is None else {k: v for k, v in entry.items() if not k.startswith("_")}

    def photo(self, photo_id):
        with self._lock:
            return self.photos.get(photo_id)

    # ------------------------------------------------------------ web server
    def start(self, port=None, host="0.0.0.0"):
        """Start the screen server in the background. Returns True when it runs."""
        if os.environ.get("BART_DASHBOARD", "1") == "0":
            print("Operator screen: off (BART_DASHBOARD=0)")
            return False
        port = int(port or os.environ.get("BART_DASHBOARD_PORT", "8080"))
        screen = self
        page_path = WEB_DIR / "dashboard.html"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):        # keep BART's console clean
                pass

            def _send(self, code, body, kind, cache="no-store"):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", cache)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?", 1)[0]
                try:
                    if path in ("/", "/index.html", "/dashboard.html"):
                        self._send(200, page_path.read_bytes(), "text/html; charset=utf-8")
                    elif path == "/api/status":
                        body = json.dumps(screen.status(), ensure_ascii=False).encode("utf-8")
                        self._send(200, body, "application/json; charset=utf-8")
                    elif path.startswith("/photo/") and path.endswith(".jpg"):
                        data = screen.photo(int(path[7:-4]))
                        if data is None:
                            self._send(404, b"gone", "text/plain")
                        else:
                            self._send(200, data, "image/jpeg", cache="max-age=3600")
                    else:
                        self._send(404, b"not found", "text/plain")
                except (BrokenPipeError, ConnectionResetError):
                    pass
                except Exception as error:
                    try:
                        self._send(500, str(error).encode(), "text/plain")
                    except Exception:
                        pass

        try:
            self.server = ThreadingHTTPServer((host, port), Handler)
        except OSError as error:
            print(f"Operator screen NOT started: port {port} is busy ({error}). BART keeps running.")
            return False
        self.server.daemon_threads = True
        self.load_counts()
        threading.Thread(target=self._save_loop, daemon=True).start()
        atexit.register(self._save_counts, True)       # also on a restart (SystemExit)
        threading.Thread(target=self.server.serve_forever, name="operator-screen", daemon=True).start()
        print(f"Operator screen: http://<camera-ip>:{port}  (e.g. http://172.16.193.243:{port})")
        return True


    def _save_loop(self):
        while True:
            time.sleep(30)
            self._save_counts(force=True)


# One screen per BART process.
screen = OperatorScreen()
