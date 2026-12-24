#!/usr/bin/env bash
# Install the nightly database backup (systemd timer, 03:00, catches up after downtime).
# Run once on the Dell:  sudo bash deploy/scripts/install-backup-timer.sh
# Test it right away:    sudo systemctl start hc-db-backup && journalctl -u hc-db-backup -n 20
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
here="$(cd "$(dirname "$0")" && pwd)"
[[ -f "$here/../.env" ]] || { echo "deploy/.env missing: deploy HomeCloud first" >&2; exit 1; }

cat > /etc/systemd/system/hc-db-backup.service <<UNIT
[Unit]
Description=HomeCloud nightly database backup
After=docker.service hc-adb-bridge.service
Requires=docker.service

[Service]
Type=oneshot
ExecStart=$here/nightly-backup.sh
Nice=10
UNIT

cat > /etc/systemd/system/hc-db-backup.timer <<'UNIT'
[Unit]
Description=Run the HomeCloud database backup every night

[Timer]
OnCalendar=*-*-* 03:00
RandomizedDelaySec=15min
Persistent=true

[Install]
WantedBy=timers.target
UNIT

chmod +x "$here/nightly-backup.sh" "$here/backup-db.sh"
install -d -m 700 /var/backups/homecloud
systemctl daemon-reload
systemctl enable --now hc-db-backup.timer
echo "installed. Next run: $(systemctl show hc-db-backup.timer -p NextElapseUSecRealtime --value)"
echo "Test now:  sudo systemctl start hc-db-backup && journalctl -u hc-db-backup -n 20 --no-pager"
