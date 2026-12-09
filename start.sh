#!/usr/bin/env bash
# start.sh - start the Human-Prosthetic Digital Twin server in the background.
# Place in the project root (next to main.py), then: chmod +x start.sh stop.sh
# State files (PID, port, log) are kept in ./.run/
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

HOST="127.0.0.1"          # localhost only: not reachable from other machines
PREFERRED_PORT=8000       # first port to try; the next free one is used if busy
PORT_SCAN_RANGE=200       # how many ports above the preferred one to try
STARTUP_TIMEOUT=60        # seconds to wait for the server to answer
RUN_DIR=".run"
PID_FILE="$RUN_DIR/server.pid"
PORT_FILE="$RUN_DIR/server.port"
LOG_FILE="$RUN_DIR/server.log"
OPEN_BROWSER=0

die() { echo "ERROR: $*" >&2; exit 1; }

usage() {
  cat <<'EOF'
Usage: ./start.sh [--port N] [--open]
  --port N   preferred first port (default 8000); if busy, the next free port is used
  --open     open the dashboard in the default browser when the server is ready
The server keeps running after the terminal is closed. Stop it with ./stop.sh
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --port)
      [[ $# -ge 2 ]] || die "--port needs a value"
      PREFERRED_PORT="$2"; shift 2 ;;
    --open) OPEN_BROWSER=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; die "unknown option: $1" ;;
  esac
done

if ! [[ "$PREFERRED_PORT" =~ ^[0-9]+$ ]] || (( PREFERRED_PORT < 1024 || PREFERRED_PORT > 65000 )); then
  die "port must be a number between 1024 and 65000"
fi
END_PORT=$(( PREFERRED_PORT + PORT_SCAN_RANGE ))
(( END_PORT > 65535 )) && END_PORT=65535

# ---------------------------------------------------------------- environment checks
PY=""
for d in .venv venv; do
  if [[ -x "$PWD/$d/bin/python" ]]; then PY="$PWD/$d/bin/python"; break; fi
done
[[ -n "$PY" ]] || die "virtual environment not found (.venv or venv). Create it first:
  python3.12 -m venv .venv && source .venv/bin/activate && pip install -r requirements.txt"
[[ -f main.py ]] || die "main.py not found in $PWD"
"$PY" -c "import uvicorn, fastapi, numpy, scipy" >/dev/null 2>&1 \
  || die "missing packages in .venv. Run: .venv/bin/pip install -r requirements.txt"

# ---------------------------------------------------------------- helpers
is_ours() {  # true if PID $1 is this project's uvicorn process (guards against PID reuse)
  local cmd
  cmd="$(ps -p "$1" -o command= 2>/dev/null || true)"
  [[ "$cmd" == *uvicorn* && "$cmd" == *main:app* ]]
}

health_ok() {  # $1 = port
  if command -v curl >/dev/null 2>&1; then
    curl -fsS -m 2 "http://$HOST:$1/api/health" >/dev/null 2>&1
  else
    "$PY" -c "import urllib.request; urllib.request.urlopen('http://$HOST:$1/api/health', timeout=2)" >/dev/null 2>&1
  fi
}

find_free_port() {  # $1 = first port, $2 = last port; falls back to an OS-assigned port
  "$PY" - "$1" "$2" <<'PYEOF'
import socket, sys

def is_free(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()

first, last = int(sys.argv[1]), int(sys.argv[2])
for p in range(first, last + 1):
    if is_free(p):
        print(p)
        sys.exit(0)
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.bind(("127.0.0.1", 0))
print(s.getsockname()[1])
s.close()
PYEOF
}

open_url() {
  if command -v open >/dev/null 2>&1; then open "$1" >/dev/null 2>&1 || true
  elif command -v wslview >/dev/null 2>&1; then wslview "$1" >/dev/null 2>&1 || true
  elif command -v xdg-open >/dev/null 2>&1; then xdg-open "$1" >/dev/null 2>&1 || true
  elif command -v explorer.exe >/dev/null 2>&1; then explorer.exe "$1" >/dev/null 2>&1 || true
  else echo "(no browser opener found; open the link manually)"
  fi
}

print_links() {  # $1 = port
  echo "  Dashboard : http://$HOST:$1"
  echo "  API docs  : http://$HOST:$1/docs"
  echo "  Log file  : $LOG_FILE"
  echo "  Stop with : ./stop.sh"
  if [[ -f data.json ]]; then echo "  Preset    : data.json (loaded into the form)"; fi
}

# ---------------------------------------------------------------- already running?
mkdir -p "$RUN_DIR"
if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [[ "$OLD_PID" =~ ^[0-9]+$ ]] && kill -0 "$OLD_PID" 2>/dev/null && is_ours "$OLD_PID"; then
    OLD_PORT="$(cat "$PORT_FILE" 2>/dev/null || true)"
    echo "Server is already running (PID $OLD_PID)."
    print_links "$OLD_PORT"
    (( OPEN_BROWSER )) && open_url "http://$HOST:$OLD_PORT"
    exit 0
  fi
  rm -f "$PID_FILE" "$PORT_FILE"      # stale files from a previous run
fi

# ---------------------------------------------------------------- start
PORT="$(find_free_port "$PREFERRED_PORT" "$END_PORT")"
if [[ "$PORT" != "$PREFERRED_PORT" ]]; then
  echo "Port $PREFERRED_PORT is busy; using port $PORT instead."
fi

# Single worker on purpose: main.py limits concurrent simulations inside the process.
nohup "$PY" -m uvicorn main:app --host "$HOST" --port "$PORT" --log-level info \
  >"$LOG_FILE" 2>&1 </dev/null &
PID=$!
disown "$PID" 2>/dev/null || true
echo "$PID" >"$PID_FILE"
echo "$PORT" >"$PORT_FILE"

printf 'Starting server'
READY=0
DEADLINE=$(( SECONDS + STARTUP_TIMEOUT ))
while (( SECONDS < DEADLINE )); do
  if ! kill -0 "$PID" 2>/dev/null; then
    echo
    echo "ERROR: the server exited during startup. Last log lines:" >&2
    tail -n 25 "$LOG_FILE" >&2 || true
    rm -f "$PID_FILE" "$PORT_FILE"
    exit 1
  fi
  if health_ok "$PORT" && kill -0 "$PID" 2>/dev/null; then
    READY=1
    break
  fi
  printf '.'
  sleep 0.5
done
echo

if (( ! READY )); then
  kill -TERM "$PID" 2>/dev/null || true
  rm -f "$PID_FILE" "$PORT_FILE"
  die "the server did not answer within ${STARTUP_TIMEOUT}s. See $LOG_FILE"
fi

echo "Server is ready (PID $PID, port $PORT)."
print_links "$PORT"
(( OPEN_BROWSER )) && open_url "http://$HOST:$PORT"
exit 0