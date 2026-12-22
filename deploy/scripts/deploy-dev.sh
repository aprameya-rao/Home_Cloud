#!/usr/bin/env bash
# Sync the repo to the Multipass primary and (re)start the Compose stack.
# Run on the Mac from anywhere:  deploy/scripts/deploy-dev.sh [primary-host]
# Requires infra/multipass/rendered/ssh_config (infra/multipass/ssh-config.sh).
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
host="${1:-hc-primary}"
ssh_cfg="$root/infra/multipass/rendered/ssh_config"
[[ -f "$ssh_cfg" ]] || { echo "Run infra/multipass/ssh-config.sh first" >&2; exit 1; }
ssh_cmd=(ssh -F "$ssh_cfg" "$host")

echo ">> syncing to $host:~/homecloud"
rsync -az --delete -e "ssh -F $ssh_cfg" \
  --exclude '.git/' --exclude 'node_modules/' --exclude '.next/' --exclude '.venv/' \
  --exclude '__pycache__/' --exclude '.pytest_cache/' --exclude '.ruff_cache/' \
  --exclude 'deploy/.env' --exclude 'deploy/tuning.env' --exclude '.env' --exclude '*.env' --exclude 'state.json' --exclude '*.key' \
  --exclude 'infra/multipass/rendered/' --exclude 'infra/multipass/vars.env' \
  "$root/backend" "$root/frontend" "$root/node-agent" "$root/deploy" "$host:homecloud/"

echo ">> ensuring deploy/.env exists on $host"
"${ssh_cmd[@]}" "cd ~/homecloud && HC_NODE_ALLOWED_NETWORKS=${HC_DEV_NODE_NETWORKS:-192.168.252.0/24} bash deploy/scripts/gen-env.sh"

# Settings added after the first deploy: fill in defaults if missing or empty (never overwrite a value).
# shellcheck disable=SC2016  # expands on the server
"${ssh_cmd[@]}" 'cd ~/homecloud && f=deploy/.env &&
  if ! grep -q "^HC_NODE_ALLOWED_NETWORKS=." "$f"; then
    sed -i "/^HC_NODE_ALLOWED_NETWORKS=$/d" "$f"; echo "HC_NODE_ALLOWED_NETWORKS=192.168.252.0/24" >> "$f"; fi
  grep -q "^HC_ENABLE_API_DOCS=" "$f" || echo "HC_ENABLE_API_DOCS=false" >> "$f"'

echo ">> building and starting the stack"
"${ssh_cmd[@]}" 'cd ~/homecloud && docker compose -f deploy/compose.yaml --env-file deploy/.env up -d --build --remove-orphans && docker compose -f deploy/compose.yaml --env-file deploy/.env ps'
