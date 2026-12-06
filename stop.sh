#!/usr/bin/env bash
# stop.sh - stop the background server started by start.sh.
# Only the process recorded in .run/server.pid is stopped, and only if it is
# still this project's uvicorn process; other programs and ports are untouched.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

RUN_DIR=".run"
PID_FILE="$RUN_DIR/server.pid"
PORT_FILE="$RUN_DIR/server.port"
STOP_TIMEOUT=10   # seconds to wait for a graceful stop before forcing it

is_ours() {  # true if PID $1 is this project's uvicorn process (guards against PID reuse)
  local cmd
  cmd="$(ps -p "$1" -o command= 2>/dev/null || true)"
  [[ "$cmd" == *uvicorn* && "$cmd" == *main:app* ]]
}
cleanup() { rm -f "$PID_FILE" "$PORT_FILE"; }

if [[ ! -f "$PID_FILE" ]]; then
  echo "Server is not running (no PID file)."
  rm -f "$PORT_FILE"
  exit 0
fi

PID="$(cat "$PID_FILE" 2>/dev/null || true)"
if ! [[ "$PID" =~ ^[0-9]+$ ]]; then
  echo "PID file is invalid; removed."
  cleanup
  exit 0
fi
if ! kill -0 "$PID" 2>/dev/null; then
  echo "Server is not running (stale PID file removed)."
  cleanup
  exit 0
fi
if ! is_ours "$PID"; then
  echo "PID $PID is no longer the digital twin server (the PID was reused); not touching it."
  cleanup
  exit 0
fi

PORT="$(cat "$PORT_FILE" 2>/dev/null || echo '?')"
echo "Stopping server (PID $PID, port $PORT)..."
kill -TERM "$PID" 2>/dev/null || true

for _ in $(seq 1 $(( STOP_TIMEOUT * 2 ))); do
  kill -0 "$PID" 2>/dev/null || break
  sleep 0.5
done

if kill -0 "$PID" 2>/dev/null; then
  echo "Still running after ${STOP_TIMEOUT}s (a simulation may be in progress); forcing stop."
  kill -KILL "$PID" 2>/dev/null || true
  sleep 0.5
fi

cleanup
echo "Stopped."