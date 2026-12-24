#!/usr/bin/env bash
# Install the HomeCloud ADB bridge on the Dell:  sudo bash deploy/adb-bridge/install-adb-bridge.sh
# Idempotent. Never overwrites /etc/homecloud/phones.conf.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
gateway=${HC_NODES_GATEWAY:-172.31.250.1}

apt-get install -y adb android-sdk-platform-tools-common socat
id hcadb >/dev/null 2>&1 || useradd --system --home-dir /var/lib/hcadb --create-home --shell /usr/sbin/nologin hcadb
usermod -aG plugdev hcadb
install -d -m 0755 /usr/local/lib/homecloud /etc/homecloud
install -m 0755 "$here/hc-adb-bridge.sh" /usr/local/lib/homecloud/hc-adb-bridge.sh
install -m 0644 "$here/hc-adb-bridge.service" /etc/systemd/system/hc-adb-bridge.service
[[ -e /etc/homecloud/phones.conf ]] || install -m 0644 "$here/phones.conf.example" /etc/homecloud/phones.conf
if [[ "$gateway" != 172.31.250.1 && ! -e /etc/homecloud/adb-bridge.env ]]; then
  echo "HC_NODES_GATEWAY=$gateway" > /etc/homecloud/adb-bridge.env
fi
udevadm control --reload-rules && udevadm trigger || true

# Containers reach the relays on the Docker "nodes" bridge (hc-nodes); UFW blocks that by default.
if command -v ufw >/dev/null && grep -q "Status: active" <<<"$(ufw status)"; then
  ufw allow in on hc-nodes to "$gateway" port 8701:8799 proto tcp comment 'HomeCloud phones via ADB'
else
  echo "WARNING: UFW is not active. Enable it (README section 2.1) and re-run this installer;" >&2
  echo "         without it the relays on $gateway are not restricted to the Docker 'nodes' network." >&2
fi

systemctl daemon-reload
systemctl enable hc-adb-bridge.service
systemctl restart hc-adb-bridge.service   # picks up a new script on re-install
echo
echo "ADB bridge installed. Next:"
echo "  1. Plug in (or replug) a phone with USB debugging on, unlock it, tap 'Always allow from this computer'."
echo "  2. sudo -u hcadb adb devices            # note the serial"
echo "  3. sudo nano /etc/homecloud/phones.conf # add: SERIAL 8701  (second phone: 8702)"
echo "  4. journalctl -u hc-adb-bridge -f       # links appear within a few seconds"
