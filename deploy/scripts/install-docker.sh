#!/usr/bin/env bash
# Phase 1: install Docker Engine + Compose plugin from the Ubuntu archive.
# Run on the server with sudo. Idempotent.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "run with sudo" >&2; exit 1; }
target_user="${SUDO_USER:-hcadmin}"
id "$target_user" >/dev/null 2>&1 || { echo "user $target_user does not exist" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q docker.io docker-compose-v2 rsync

install -d -m 0755 /etc/docker
changed=0
if [[ ! -f /etc/docker/daemon.json ]]; then
  changed=1
  cat > /etc/docker/daemon.json <<'JSON'
{
  "log-driver": "local",
  "log-opts": { "max-size": "20m", "max-file": "3" }
}
JSON
fi

systemctl enable --now docker
# Restart only when the daemon config was just written (a restart stops every container).
if [[ $changed -eq 1 ]]; then systemctl restart docker; fi
usermod -aG docker "$target_user"
docker version --format 'docker {{.Server.Version}}'
docker compose version
echo "NOTE: ports published by Docker bypass UFW. Only Caddy publishes a port (80)."
