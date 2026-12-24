#!/usr/bin/env bash
# Copy the node agent and a filled-in config onto a phone over ADB. Run on the Dell with the phone plugged in.
#
#   deploy/phones/push-agent.sh SERIAL NAME PORT        e.g.  RZ8N61JN4AE hc-phone-m31 8701
#
# Then, in Termux on the phone:   sh /sdcard/Download/hc-setup/setup.sh
# The enrollment token is read from deploy/.env (HC_ENV_FILE to override) and never printed.
# Also used to update the agent later: re-run it, then the setup line again.
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
repo="$(cd "$here/../.." && pwd)"
serial=${1:-}; name=${2:-}; port=${3:-}
[[ -n "$serial" && -n "$name" && -n "$port" ]] || { sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
[[ "$serial" =~ ^[A-Za-z0-9._:-]+$ ]] || { echo "invalid serial: $serial" >&2; exit 2; }
[[ "$name" =~ ^[a-z0-9][a-z0-9-]{1,40}$ ]] || { echo "invalid name (lowercase, digits, -): $name" >&2; exit 2; }
if ! [[ "$port" =~ ^[0-9]+$ ]] || (( port < 8701 || port > 8799 )); then echo "port must be 8701-8799" >&2; exit 2; fi

env_file=${HC_ENV_FILE:-$repo/deploy/.env}
[[ -r "$env_file" ]] || { echo "cannot read $env_file" >&2; exit 1; }
token=$(sed -n 's/^HC_NODE_ENROLL_TOKEN=//p' "$env_file" | tail -n 1)
[[ -n "$token" ]] || { echo "HC_NODE_ENROLL_TOKEN missing in $env_file" >&2; exit 1; }

if [[ -n "${ADB:-}" ]]; then read -r -a adb <<<"$ADB"
elif id hcadb >/dev/null 2>&1 && [[ "$(id -un)" != hcadb ]]; then adb=(sudo -u hcadb adb)
else adb=(adb); fi
state=$("${adb[@]}" devices | awk -v s="$serial" '$1 == s { print $2 }')
[[ "$state" == device ]] || { echo "phone $serial is '${state:-not connected}', expected 'device'" >&2; exit 1; }

work=$(mktemp -d /tmp/hc-push.XXXXXX)
trap 'rm -rf "$work"' EXIT
dst="$work/hc-setup"
mkdir "$dst"
cp -R "$repo/node-agent" "$dst/node-agent"
rm -rf "$dst/node-agent/.venv" "$dst/node-agent/tests" "$dst/node-agent/.pytest_cache" "$dst/node-agent/.ruff_cache"
find "$dst/node-agent" -name __pycache__ -prune -exec rm -rf {} +

HC_NAME="$name" HC_TOKEN="$token" HC_PORT="$port" awk '
  /^HC_NODE_NAME=/          { print "HC_NODE_NAME=" ENVIRON["HC_NAME"]; next }
  /^HC_NODE_ENROLL_TOKEN=/  { print "HC_NODE_ENROLL_TOKEN=" ENVIRON["HC_TOKEN"]; next }
  /^HC_NODE_ADVERTISE_URL=/ { print "HC_NODE_ADVERTISE_URL=http://172.31.250.1:" ENVIRON["HC_PORT"]; next }
  { print }' "$repo/node-agent/deploy/termux/agent.env.phone" > "$dst/agent.env"
grep -q "^[^#]*CHANGE_ME" "$dst/agent.env" && { echo "template still has CHANGE_ME" >&2; exit 1; }

cat > "$dst/setup.sh" <<SETUP
# HomeCloud phone setup, run in Termux:  sh /sdcard/Download/hc-setup/setup.sh
set -eu
SRC=\${HC_SETUP_SRC:-/sdcard/Download/hc-setup}
[ -d "\$SRC/node-agent" ] || { echo "missing \$SRC (run push-agent.sh on the Dell)"; exit 1; }
command -v python >/dev/null || { echo "python missing: pkg install python"; exit 1; }
[ -d "\$HOME/storage" ] || echo "warning: storage permission not granted yet: run termux-setup-storage"
rm -rf "\$HOME/hc-node-agent.new"
cp -R "\$SRC/node-agent" "\$HOME/hc-node-agent.new"
rm -rf "\$HOME/hc-node-agent"
mv "\$HOME/hc-node-agent.new" "\$HOME/hc-node-agent"
mkdir -p "\$HOME/.config/hc-node-agent" "\$HOME/.termux/boot" "\$HOME/.local/state/homecloud-node"
(umask 077; cp "\$SRC/agent.env" "\$HOME/.config/hc-node-agent/agent.env")
chmod 600 "\$HOME/.config/hc-node-agent/agent.env"
cp "\$HOME/hc-node-agent/deploy/termux/start-hc-node-agent.sh" "\$HOME/.termux/boot/"
chmod 700 "\$HOME/.termux/boot/start-hc-node-agent.sh"
pkill -f "python -m hc_node_agent" 2>/dev/null || true
echo "HomeCloud agent installed: $name, port $port"
rm -rf "\$SRC"
SETUP

chmod -R a+rX "$work"        # the hcadb user runs adb and must read the files for the push
"${adb[@]}" -s "$serial" shell rm -rf /sdcard/Download/hc-setup
"${adb[@]}" -s "$serial" push "$dst" /sdcard/Download/ >/dev/null
echo "pushed agent ($name, port $port) to $serial."
echo "Next, in Termux on the phone:   sh /sdcard/Download/hc-setup/setup.sh"
grep -qE "^[[:space:]]*${serial}[[:space:]]+${port}([[:space:]#]|\$)" /etc/homecloud/phones.conf 2>/dev/null ||
  echo "And on the Dell:   echo \"$serial $port\" | sudo tee -a /etc/homecloud/phones.conf"
