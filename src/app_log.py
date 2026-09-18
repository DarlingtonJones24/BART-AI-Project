"""Write a line to the screen and to logs/listener.log."""

from datetime import datetime
from pathlib import Path

LOG_FILE = Path(__file__).resolve().parents[1] / "logs" / "listener.log"


def log(message):
    line = datetime.now().strftime("%Y-%m-%d %H:%M:%S") + "  " + message
    print(line)
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8") as f:
        f.write(line + "\n")
