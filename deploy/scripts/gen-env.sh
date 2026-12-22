#!/usr/bin/env bash
# Create deploy/.env with random secrets if it does not exist. Never overwrites.
# Run on the server (or wherever compose runs). Prints the admin password once.
# Optional overrides: HC_HDD_HOST_PATH=/mnt/hdd HC_NODE_ALLOWED_NETWORKS=192.168.42.0/24
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
env_file="$here/.env"
if [[ -s "$env_file" ]]; then
  echo "$env_file already exists; not touching it." >&2
  exit 0
fi
[[ -f "$here/.env.example" ]] || { echo "missing $here/.env.example" >&2; exit 1; }
rand() { openssl rand -hex "$1"; }
admin_pw="$(rand 12)"
umask 077
hdd="${HC_HDD_HOST_PATH:-/srv/hc-hdd-sim}"
nets="${HC_NODE_ALLOWED_NETWORKS:-}"
sed -e "s|^HC_ADMIN_PASSWORD=.*|HC_ADMIN_PASSWORD=${admin_pw}|" \
    -e "s|^HC_HDD_HOST_PATH=.*|HC_HDD_HOST_PATH=${hdd}|" \
    -e "s|^HC_NODE_ALLOWED_NETWORKS=.*|HC_NODE_ALLOWED_NETWORKS=${nets}|" \
    -e "s|^HC_NODE_ENROLL_TOKEN=.*|HC_NODE_ENROLL_TOKEN=$(rand 24)|" \
    -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$(rand 24)|" \
    "$here/.env.example" > "$env_file.tmp"
chmod 600 "$env_file.tmp"
mv "$env_file.tmp" "$env_file"   # atomic: a failed run leaves no half-written .env
echo "Created $env_file"
echo "Admin login: $(grep '^HC_ADMIN_USERNAME=' "$env_file" | cut -d= -f2) / ${admin_pw}"
