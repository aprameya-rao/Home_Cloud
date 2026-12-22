#!/data/data/com.termux/files/usr/bin/sh
# Termux:Boot script for the HomeCloud node agent.
# Install: mkdir -p ~/.termux/boot && cp start-hc-node-agent.sh ~/.termux/boot/ && chmod 700 ~/.termux/boot/start-hc-node-agent.sh
# It can also be run by hand from a Termux session; a second copy exits if the agent is already running.
#
# On the phone the agent must listen only on loopback (ADB forwarding) or the USB-tethering
# address, never on a wildcard address (it would be reachable over Wi-Fi/mobile data).
# HC_NODE_LISTEN is taken from the env file; if it is missing there, 127.0.0.1:8700 is used.
set -u

AGENT_DIR="${HC_AGENT_DIR:-$HOME/hc-node-agent}"
ENV_FILE="${HC_ENV_FILE:-$HOME/.config/hc-node-agent/agent.env}"
RUN_DIR="$HOME/.local/state/homecloud-node"
LOG_FILE="$RUN_DIR/agent.log"
PID_FILE="$RUN_DIR/supervisor.pid"
MAX_LOG_BYTES=5242880
DEFAULT_LISTEN=127.0.0.1:8700
SUPERVISE_ARG=--hc-node-agent-supervise

SELF=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")

supervise() {
    while :; do
        if [ -f "$LOG_FILE" ] && [ "$(wc -c <"$LOG_FILE")" -gt "$MAX_LOG_BYTES" ]; then
            mv -f "$LOG_FILE" "$LOG_FILE.1"
        fi
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) starting hc-node-agent" >>"$LOG_FILE"
        (cd "$AGENT_DIR" && exec python -m hc_node_agent --env-file "$ENV_FILE") >>"$LOG_FILE" 2>&1
        status=$?
        echo "$(date -u +%Y-%m-%dT%H:%M:%SZ) agent exited with status $status; restarting in 10s" >>"$LOG_FILE"
        sleep 10
    done
}

# Supervisor mode: re-executed below with a marker argument, so that its
# /proc/<pid>/cmdline identifies it.
if [ "${1:-}" = "$SUPERVISE_ARG" ]; then
    supervise
    exit 0
fi

mkdir -p "$RUN_DIR"
chmod 700 "$RUN_DIR"

# True if the PID file names a live process that is our supervisor (after a reboot the
# PID in a stale file may belong to an unrelated process).
supervisor_running() {
    [ -f "$PID_FILE" ] || return 1
    pid=$(cat "$PID_FILE" 2>/dev/null)
    case $pid in '' | *[!0-9]*) return 1 ;; esac
    kill -0 "$pid" 2>/dev/null || return 1
    [ -r "/proc/$pid/cmdline" ] || return 1
    tr '\000' ' ' <"/proc/$pid/cmdline" | grep -q -e "$SUPERVISE_ARG"
}

if supervisor_running; then
    echo "hc-node-agent supervisor already running (pid $(cat "$PID_FILE"))"
    exit 0
fi
rm -f "$PID_FILE"

# Listen address: from the env file (last assignment wins), defaulting to loopback.
listen=$(sed -n 's/^[[:space:]]*\(export[[:space:]]\{1,\}\)\{0,1\}HC_NODE_LISTEN[[:space:]]*=[[:space:]]*//p' \
    "$ENV_FILE" 2>/dev/null | tail -n 1 | tr -d "\"' \t\r")
if [ -z "$listen" ]; then
    HC_NODE_LISTEN=$DEFAULT_LISTEN
    export HC_NODE_LISTEN
    listen=$HC_NODE_LISTEN
    echo "HC_NODE_LISTEN not set in $ENV_FILE; using $listen (ADB forwarding)"
fi
case $listen in
    0.0.0.0:* | :* | \[::\]:*)
        echo "refusing to start: HC_NODE_LISTEN=$listen would expose the agent on every interface." >&2
        echo "Set HC_NODE_LISTEN=127.0.0.1:8700 (ADB forwarding) or <usb-tether-ip>:8700 in $ENV_FILE." >&2
        exit 1
        ;;
esac

# Keep the CPU awake while the agent runs (shows a Termux notification).
termux-wake-lock

sh "$SELF" "$SUPERVISE_ARG" </dev/null >/dev/null 2>&1 &
echo $! >"$PID_FILE"
echo "hc-node-agent started (supervisor pid $!, listen $listen, log $LOG_FILE)"
