#!/usr/bin/env bash
# server.sh — manage the Gen 3 Flexure Designer FastAPI server (Day 94+).
#
# Usage:
#   ./server.sh start    — launch uvicorn in background, log to logs/server.log
#   ./server.sh stop     — kill the running server via PID file
#   ./server.sh restart  — stop + start (graceful)
#   ./server.sh status   — show running state, PID, log path
#   ./server.sh logs     — tail -f the server log
#   ./server.sh tail     — alias for logs
#
# Files (all project-local under logs/):
#   logs/server.log   — stdout + stderr from uvicorn
#   logs/server.pid   — PID of the running process

set -euo pipefail

# Resolve project root from this script's location (so it works from any cwd).
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

LOG_DIR="$SCRIPT_DIR/logs"
LOG_FILE="$LOG_DIR/server.log"
PID_FILE="$LOG_DIR/server.pid"
PORT="${FLEXURE_SERVER_PORT:-8000}"
HOST="${FLEXURE_SERVER_HOST:-127.0.0.1}"

mkdir -p "$LOG_DIR"

_is_running() {
    [[ -f "$PID_FILE" ]] || return 1
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || echo "")"
    [[ -n "$pid" ]] || return 1
    kill -0 "$pid" 2>/dev/null
}

_resolve_python() {
    if [[ -x "$SCRIPT_DIR/.venv/bin/python" ]]; then
        echo "$SCRIPT_DIR/.venv/bin/python"
    else
        command -v python3 || command -v python
    fi
}

cmd_start() {
    if _is_running; then
        echo "server already running (PID $(cat "$PID_FILE")); use 'restart' to bounce it"
        exit 1
    fi

    local python
    python="$(_resolve_python)"
    echo "starting server on http://$HOST:$PORT (python: $python)"
    echo "logs: $LOG_FILE"

    # Rotate any previous log so debugging starts clean each run.
    if [[ -f "$LOG_FILE" ]]; then
        mv "$LOG_FILE" "$LOG_FILE.prev"
    fi

    # Launch in background with PYTHONPATH set, redirect stdout+stderr to log.
    PYTHONPATH="$SCRIPT_DIR/src" PYTHONDONTWRITEBYTECODE=1 \
        nohup "$python" -m uvicorn flexure_designer_gen3.server:app \
            --host "$HOST" --port "$PORT" \
            >> "$LOG_FILE" 2>&1 &
    local new_pid=$!
    echo "$new_pid" > "$PID_FILE"

    # Verify it actually started (give uvicorn a moment to fail-fast on port collision etc).
    sleep 1
    if ! _is_running; then
        echo "server failed to start — check $LOG_FILE"
        rm -f "$PID_FILE"
        tail -n 20 "$LOG_FILE" >&2 || true
        exit 1
    fi

    echo "started (PID $new_pid)"
    echo "open http://$HOST:$PORT/"
}

cmd_stop() {
    if ! _is_running; then
        echo "server not running"
        rm -f "$PID_FILE"
        return 0
    fi

    local pid
    pid="$(cat "$PID_FILE")"
    echo "stopping server (PID $pid)"

    kill -TERM "$pid" 2>/dev/null || true

    # Wait up to 5s for graceful shutdown.
    local i
    for i in {1..50}; do
        if ! kill -0 "$pid" 2>/dev/null; then
            rm -f "$PID_FILE"
            echo "stopped"
            return 0
        fi
        sleep 0.1
    done

    # Forced kill if it didn't terminate gracefully.
    echo "forcing kill (SIGKILL)"
    kill -KILL "$pid" 2>/dev/null || true
    sleep 0.2
    rm -f "$PID_FILE"
    echo "killed"
}

cmd_restart() {
    cmd_stop || true
    sleep 0.3
    cmd_start
}

cmd_status() {
    if _is_running; then
        local pid
        pid="$(cat "$PID_FILE")"
        echo "running (PID $pid)"
        echo "  url:  http://$HOST:$PORT/"
        echo "  log:  $LOG_FILE"
        echo "  pid:  $PID_FILE"
        # Quick liveness probe.
        if command -v curl >/dev/null 2>&1; then
            local probe
            probe="$(curl -s --max-time 1 "http://$HOST:$PORT/healthz" || echo "")"
            if [[ -n "$probe" ]]; then
                echo "  health: $probe"
            else
                echo "  health: no response on /healthz (server may be starting or hung)"
            fi
        fi
    else
        echo "not running"
        [[ -f "$LOG_FILE" ]] && echo "  last log: $LOG_FILE (tail with: $0 logs)"
    fi
}

cmd_logs() {
    if [[ ! -f "$LOG_FILE" ]]; then
        echo "no log file at $LOG_FILE"
        exit 1
    fi
    echo "tailing $LOG_FILE  (Ctrl-C to stop)"
    tail -f "$LOG_FILE"
}

case "${1:-status}" in
    start)         cmd_start ;;
    stop)          cmd_stop ;;
    restart)       cmd_restart ;;
    status)        cmd_status ;;
    logs|tail)     cmd_logs ;;
    *)
        echo "usage: $0 {start|stop|restart|status|logs}"
        exit 2
        ;;
esac
