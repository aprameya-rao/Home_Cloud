#!/usr/bin/env bash
# HomeCloud ADB bridge: keeps the USB links to the phone storage nodes alive.
# Runs on the Dell as the systemd service hc-adb-bridge (user hcadb).
#
# For every "SERIAL PORT" line in $HC_PHONES_CONF it maintains:
#   phone 127.0.0.1:8080        -> Dell 127.0.0.1:80   (adb reverse: agent reaches the dashboard/API)
#   Dell  127.0.0.1:(PORT+10000) -> phone 127.0.0.1:8700 (adb forward: reach the agent)
#   Dell  $HC_NODES_GATEWAY:PORT -> Dell 127.0.0.1:(PORT+10000) (socat: so the backend/worker
#         containers, which cannot reach the host's loopback, can reach the agent)
# The phone's agent then advertises  HC_NODE_ADVERTISE_URL=http://$HC_NODES_GATEWAY:PORT
# Links are re-created within $HC_BRIDGE_INTERVAL seconds after a replug or phone reboot.
set -uo pipefail

CONF=${HC_PHONES_CONF:-/etc/homecloud/phones.conf}
GATEWAY=${HC_NODES_GATEWAY:-172.31.250.1}
INTERVAL=${HC_BRIDGE_INTERVAL:-5}
ADB=${ADB:-adb}
SOCAT=${SOCAT:-socat}
REVERSE_PORT=8080   # on the phone
HTTP_PORT=80        # Caddy on the Dell
AGENT_PORT=8700     # node agent on the phone
ONCE=${HC_BRIDGE_ONCE:-0}   # tests: run one pass and exit (relays are left running)

declare -A relay_pid=() last_state=() relay_retry=()

log() { printf '%s %s\n' "$(date -u +%FT%TZ)" "$*" >&2; }   # stderr: stdout of read_conf is data

cleanup() {
  for p in "${relay_pid[@]}"; do kill "$p" 2>/dev/null; done
  exit 0
}
trap cleanup TERM INT

declare -A warned=()
warn_once() { [[ -n "${warned[$1]:-}" ]] && return 0; warned[$1]=1; log "WARN $1"; }

# Fills PHONES with "serial port" pairs from the config (runs in the main shell, so
# warn_once state persists). Inline "# ..." comments are allowed.
# Ports must be 8701-8799 (the UFW rule) and unique; serials unique.
read_conf() {
  PHONES=()
  [[ -r "$CONF" ]] || return 0
  local line serial port extra n=0
  local -A seen_port=() seen_serial=()
  while IFS= read -r line || [[ -n "$line" ]]; do
    n=$((n + 1))
    line=${line%%#*}
    read -r serial port extra <<<"$line"
    [[ -z "${serial:-}" ]] && continue
    if [[ ! "$serial" =~ ^[A-Za-z0-9._:-]+$ || ! "${port:-}" =~ ^[0-9]+$ || -n "${extra:-}" ]] \
       || (( port < 8701 || port > 8799 )); then
      warn_once "$CONF line $n ignored (expected: SERIAL PORT, port 8701-8799)"
      continue
    fi
    if [[ -n "${seen_port[$port]:-}" || -n "${seen_serial[$serial]:-}" ]]; then
      warn_once "$CONF line $n ignored (duplicate port $port or serial $serial)"
      continue
    fi
    seen_port[$port]=1; seen_serial[$serial]=1
    PHONES+=("$serial $port")
  done < "$CONF"
}

gateway_up() { grep -q " inet ${GATEWAY//./\\.}/" <<<"$(ip -4 -o addr show 2>/dev/null)"; }

ensure_links() {  # serial port
  local s=$1 port=$2 fwd=$(( $2 + 10000 )) state
  # "device", "unauthorized" (accept the prompt on the phone), "offline", "no permissions" (udev), or "" (not connected)
  state=$(awk -v s="$s" '$1 == s { $1 = ""; sub(/^ +/, ""); print; exit }' <<<"$DEVICES")
  if [[ "$state" != "${last_state[$s]-unseen}" ]]; then
    log "phone $s: ${state:-not connected}"
    last_state[$s]=$state
  fi
  [[ "$state" == device ]] || return 0
  if ! grep -q "tcp:$REVERSE_PORT tcp:$HTTP_PORT" <<<"$("$ADB" -s "$s" reverse --list 2>/dev/null)"; then
    "$ADB" -s "$s" reverse "tcp:$REVERSE_PORT" "tcp:$HTTP_PORT" >/dev/null && log "phone $s: reverse tcp:$REVERSE_PORT -> Dell :$HTTP_PORT"
  fi
  if ! grep -q "^$s tcp:$fwd tcp:$AGENT_PORT\$" <<<"$("$ADB" forward --list 2>/dev/null)"; then
    "$ADB" -s "$s" forward "tcp:$fwd" "tcp:$AGENT_PORT" >/dev/null && log "phone $s: forward Dell 127.0.0.1:$fwd -> phone :$AGENT_PORT"
  fi
}

ensure_relay() {  # port
  local port=$1 fwd=$(( $1 + 10000 )) pid=${relay_pid[$1]:-}
  [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && return 0
  gateway_up || return 0   # the Docker "nodes" network is not up yet
  (( ${relay_retry[$port]:-0} > SECONDS )) && return 0
  "$SOCAT" "TCP-LISTEN:$port,bind=$GATEWAY,reuseaddr,fork" "TCP:127.0.0.1:$fwd" &
  pid=$!
  sleep 0.5
  if kill -0 "$pid" 2>/dev/null; then
    relay_pid[$port]=$pid
    log "relay $GATEWAY:$port -> 127.0.0.1:$fwd (pid $pid)"
  else
    relay_retry[$port]=$(( SECONDS + 60 ))
    log "WARN relay $GATEWAY:$port failed to start (port in use?); retrying in 60 s"
  fi
}

"$ADB" start-server >/dev/null 2>&1 || log "WARN adb start-server failed"
log "bridge started (config $CONF, gateway $GATEWAY)"
while :; do
  declare -A wanted=()
  DEVICES=$("$ADB" devices 2>/dev/null | tail -n +2)
  read_conf
  for entry in "${PHONES[@]}"; do
    read -r s port <<<"$entry"
    wanted[$port]=1
    ensure_links "$s" "$port"
    ensure_relay "$port"
  done
  for port in "${!relay_pid[@]}"; do   # phones removed from the config
    if [[ -z "${wanted[$port]:-}" ]]; then
      kill "${relay_pid[$port]}" 2>/dev/null; unset "relay_pid[$port]"; log "relay :$port stopped"
    fi
  done
  unset wanted
  [[ "$ONCE" == 1 ]] && exit 0
  sleep "$INTERVAL" & wait $!
done
