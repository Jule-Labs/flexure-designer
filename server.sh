#!/usr/bin/env bash
# server.sh — manage the Gen 3 Flexure Designer FastAPI server.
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
IDENTITY_FILE="$LOG_DIR/server.identity"
PORT="${FLEXURE_SERVER_PORT:-8078}"
HOST="${FLEXURE_SERVER_HOST:-127.0.0.1}"

mkdir -p "$LOG_DIR"

_server_identity() {
    local pid="$1" identity
    [[ "$pid" =~ ^[1-9][0-9]*$ ]] || return 1
    identity="$(TZ=UTC LC_ALL=C ps -ww -p "$pid" -o lstart= -o command=)" || return 1
    [[ "$identity" == *" -m uvicorn flexure_designer_gen3.server:app --host "* ]] || return 1
    printf '%s\n' "$identity"
}

_is_running() {
    [[ -s "$PID_FILE" && -s "$IDENTITY_FILE" ]] || return 1
    local pid identity saved command
    pid="$(cat "$PID_FILE")" || return 1
    identity="$(_server_identity "$pid")" || return 1
    saved="$(cat "$IDENTITY_FILE")" || return 1
    [[ "$identity" == "$saved" ]] && return 0
    # A previous launcher may have recorded local time. A reused PID could
    # also have the same command. Never signal it or overwrite its records.
    command="$(TZ=UTC LC_ALL=C ps -ww -p "$pid" -o command=)" || return 1
    if [[ -n "$command" && "$saved" == *" $command" ]]; then
        echo "PID $pid matches the server command but its start time differs." >&2
        echo "Keeping PID and identity files. Check the process before restarting." >&2
        exit 1
    fi
    return 1
}

cmd_start() {
    if _is_running; then
        echo "server already running (PID $(cat "$PID_FILE")); use 'restart' to bounce it"
        exit 1
    fi

    local python="$SCRIPT_DIR/.venv/bin/python"
    if [[ ! -x "$python" ]]; then
        echo 'Missing project environment. Run `uv sync --locked --extra dev` first.' >&2
        exit 1
    fi
    echo "starting server on http://$HOST:$PORT (python: $python)"
    echo "logs: $LOG_FILE"

    # Rotate any previous log so debugging starts clean each run.
    if [[ -f "$LOG_FILE" ]]; then
        tail -c 4194304 "$LOG_FILE" > "$LOG_FILE.prev"
        : > "$LOG_FILE"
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
    if ! _server_identity "$new_pid" > "$IDENTITY_FILE" || ! _is_running; then
        echo "server failed to start — check $LOG_FILE"
        rm -f "$PID_FILE" "$IDENTITY_FILE"
        tail -n 20 "$LOG_FILE" >&2 || true
        exit 1
    fi

    echo "started (PID $new_pid)"
    echo "open http://$HOST:$PORT/"
}

cmd_stop() {
    if ! _is_running; then
        echo "No matching server process. Leaving any unrelated process alone."
        rm -f "$PID_FILE" "$IDENTITY_FILE"
        return 0
    fi

    local pid
    pid="$(cat "$PID_FILE")"
    echo "stopping server (PID $pid)"

    _is_running && [[ "$(cat "$PID_FILE")" == "$pid" ]] || return 1
    kill -TERM "$pid" 2>/dev/null || true

    # Wait up to 5s for graceful shutdown.
    local i
    for i in {1..50}; do
        if ! _is_running; then
            rm -f "$PID_FILE" "$IDENTITY_FILE"
            echo "stopped"
            return 0
        fi
        sleep 0.1
    done

    # Forced kill if it didn't terminate gracefully.
    echo "forcing kill (SIGKILL)"
    _is_running && [[ "$(cat "$PID_FILE")" == "$pid" ]] || return 1
    kill -KILL "$pid" 2>/dev/null || true
    sleep 0.2
    rm -f "$PID_FILE" "$IDENTITY_FILE"
    echo "killed"
}

cmd_restart() {
    cmd_stop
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
        if [[ -f "$LOG_FILE" ]]; then echo "  last log: $LOG_FILE (tail with: $0 logs)"; fi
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
