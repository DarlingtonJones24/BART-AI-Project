#!/bin/sh
# BART on the camera: start | stop | restart | status | logs | verify
#   sh /data/bart/camera/bart.sh status
BASE=$(cd "$(dirname "$0")/.." && pwd)
DATA="$BASE/data"
LOG="$DATA/bart.log"
PIDFILE="$DATA/bart_loop.pid"
STOPFILE="$DATA/stop"
MAX_LOG_BYTES=52428800          # 50 MB: then the log is cut back to its last 5 MB
mkdir -p "$DATA"

# Stop every process whose command line contains $1. Reads /proc directly,
# so it works on any Linux (no pkill/ps differences).
kill_matching() {
    for dir in /proc/[0-9]*; do
        pid=${dir#/proc/}
        [ "$pid" = "$$" ] && continue
        cmd=$(tr '\0' ' ' < "$dir/cmdline" 2>/dev/null)
        case "$cmd" in
            *"$1"*) kill "$pid" 2>/dev/null && echo "stopped process $pid ($cmd)" ;;
        esac
    done
}

is_running() {
    [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE" 2>/dev/null)" 2>/dev/null
}

load_settings() {
    set -a
    . "$BASE/camera/bart.env"
    set +a
    export PYTHONPATH="$BASE/pylib:$BASE/src"
    export PYTHONUNBUFFERED=1
}

case "$1" in
  _loop)
    load_settings
    cd "$BASE" || exit 1
    # Keep the log small while BART runs (ends together with this loop).
    LOOP_PID=$$
    (
        while kill -0 "$LOOP_PID" 2>/dev/null; do
            sleep 30
            if [ -f "$LOG" ] && [ "$(wc -c < "$LOG")" -gt "$MAX_LOG_BYTES" ]; then
                tail -c 5000000 "$LOG" > "$LOG.tmp" && cat "$LOG.tmp" > "$LOG"
                rm -f "$LOG.tmp"
            fi
        done
    ) &
    # Restart BART automatically if it stops because of an error.
    while [ ! -f "$STOPFILE" ]; do
        echo "=== BART start $(date) ===" >> "$LOG"
        python3 -u "$BASE/src/BART_Software.py" >> "$LOG" 2>&1
        echo "=== BART stopped (exit code $?) $(date) ===" >> "$LOG"
        [ -f "$STOPFILE" ] && break
        sleep 3
    done
    rm -f "$PIDFILE"
    ;;
  start)
    if is_running; then
        echo "BART is already running (pid $(cat "$PIDFILE"))."
        exit 0
    fi
    rm -f "$STOPFILE"
    # The test listener would block port 7000.
    kill_matching listen7000.py > /dev/null
    sleep 1
    nohup sh "$BASE/camera/bart.sh" _loop > /dev/null 2>&1 &
    echo $! > "$PIDFILE"
    sleep 2
    echo "BART started (pid $(cat "$PIDFILE")). Log: $LOG"
    ;;
  stop)
    touch "$STOPFILE"
    kill_matching "$BASE/src/BART_Software.py" > /dev/null
    if is_running; then kill "$(cat "$PIDFILE" 2>/dev/null)" 2>/dev/null; fi
    rm -f "$PIDFILE"
    echo "BART stopped."
    ;;
  restart)
    sh "$BASE/camera/bart.sh" stop
    sleep 3
    sh "$BASE/camera/bart.sh" start
    ;;
  status)
    if is_running; then
        echo "BART is RUNNING (pid $(cat "$PIDFILE" 2>/dev/null))."
    else
        echo "BART is NOT running."
    fi
    [ -f "$LOG" ] && echo "--- last log lines ---" && tail -n 20 "$LOG"
    ;;
  free-port)
    kill_matching listen7000.py
    echo "Programs on port 7000 (should be empty or only BART):"
    netstat -tlnp 2>/dev/null | grep ":7000 " || echo "  (none)"
    ;;
  diag)
    echo "=== uptime ===";       cat /proc/uptime
    echo "=== memory (MB) ===";  free -m 2>/dev/null || grep -E "MemTotal|MemFree|MemAvailable|Cached|Shmem" /proc/meminfo
    echo "=== disk ===";         df -h /tmp /data 2>/dev/null
    echo "=== biggest items in /tmp ==="
    du -s /tmp/* /tmp/.[!.]* 2>/dev/null | sort -n | tail -n 8
    echo "=== programs using the most memory (RSS MB) ==="
    for dir in /proc/[0-9]*; do
        rss=$(grep VmRSS "$dir/status" 2>/dev/null | awk '{print int($2/1024)}')
        [ -n "$rss" ] && [ "$rss" -gt 20 ] && echo "$rss MB  pid ${dir#/proc/}  $(tr '\0' ' ' < "$dir/cmdline" 2>/dev/null | cut -c1-100)"
    done | sort -rn | head -n 12
    echo "=== did the system kill a program (out of memory)? ==="
    dmesg 2>/dev/null | grep -i -E "out of memory|killed process|oom" | tail -n 8 || echo "(dmesg not available)"
    echo "=== BART start/stop lines ==="
    grep -E "=== BART (start|stopped)|BART memory" "$LOG" 2>/dev/null | tail -n 12
    ;;
  logs)
    tail -n 60 -f "$LOG"
    ;;
  verify)
    load_settings
    cd "$BASE" && python3 "$BASE/camera/verify.py"
    ;;
  *)
    echo "usage: sh $0 start|stop|restart|status|logs|verify|free-port|diag"
    exit 1
    ;;
esac
