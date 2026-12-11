#!/usr/bin/env bash
# Start, stop or check the yt-mp3 server in the background.
# It keeps running after you close the terminal. macOS and Linux only.
#
# Usage: ./run.sh [start|stop|restart|status]
set -euo pipefail
cd "$(dirname "$0")"

umask 077  # the log holds the access token, so keep it and the pid file private
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

PID_FILE=".server.pid"
LOG_FILE="server.log"

if [ -x .venv/bin/python ]; then PY=.venv/bin/python; else PY=python3; fi

# Prints the pid when our server is running; removes a stale pid file otherwise.
running_pid() {
  [ -f "$PID_FILE" ] || return 1
  local pid
  pid=$(cat "$PID_FILE")
  if ps -p "$pid" -o command= 2>/dev/null | grep -q "server.py"; then
    echo "$pid"
  else
    rm -f "$PID_FILE"
    return 1
  fi
}

link() {
  grep -o 'http://127.0.0.1:[0-9]*/?k=[A-Za-z0-9_-]*' "$LOG_FILE" 2>/dev/null | tail -1 || true
}

start() {
  local pid
  if pid=$(running_pid); then
    echo "Already running (pid $pid)."
    echo "Open: $(link)"
    return 0
  fi
  "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
    { echo "Python 3.11 or later is required." >&2; exit 1; }
  "$PY" -c 'import yt_dlp' 2>/dev/null ||
    { echo "yt-dlp is missing. Run: python3 -m venv .venv && .venv/bin/pip install -r requirements.txt" >&2; exit 1; }
  command -v ffmpeg >/dev/null ||
    { echo "ffmpeg is missing. Install it first (macOS: brew install ffmpeg)." >&2; exit 1; }

  # setsid() puts the server in its own session, so closing the terminal or a signal sent
  # to the terminal's process group can't reach it. exec keeps the same pid.
  nohup "$PY" -c 'import os, sys; os.setsid(); os.execv(sys.executable, [sys.executable, "server.py"])' \
    >"$LOG_FILE" 2>&1 </dev/null &
  echo $! >"$PID_FILE"

  for _ in $(seq 1 50); do
    [ -n "$(link)" ] && break
    if ! kill -0 "$(cat "$PID_FILE")" 2>/dev/null; then
      echo "The server failed to start:" >&2
      tail -n 20 "$LOG_FILE" >&2
      rm -f "$PID_FILE"
      exit 1
    fi
    sleep 0.2
  done
  echo "Started (pid $(cat "$PID_FILE")). It keeps running if you close this terminal."
  echo "Open: $(link)"
  echo "Stop it with: ./run.sh stop"
}

stop() {
  local pid
  if ! pid=$(running_pid); then
    echo "Not running."
    return 0
  fi
  kill -TERM "$pid"
  for _ in $(seq 1 50); do
    kill -0 "$pid" 2>/dev/null || break
    sleep 0.1
  done
  if kill -0 "$pid" 2>/dev/null; then kill -KILL "$pid"; fi
  rm -f "$PID_FILE"
  echo "Stopped."
}

status() {
  local pid
  if pid=$(running_pid); then
    echo "Running (pid $pid)."
    echo "Open: $(link)"
  else
    echo "Not running."
  fi
}

case "${1:-start}" in
  start) start ;;
  stop) stop ;;
  restart) stop; start ;;
  status) status ;;
  *) echo "Usage: $0 [start|stop|restart|status]" >&2; exit 2 ;;
esac
