#!/usr/bin/env bash
# Install/upgrade the node agent on the Multipass simulated nodes.
# Run on the Mac: deploy/scripts/deploy-nodes-dev.sh [node ...]   (default: hc-node1 hc-node2)
# Reads the enroll token from the primary's deploy/.env (never printed).
set -euo pipefail
root="$(cd "$(dirname "$0")/../.." && pwd)"
ssh_cfg="$root/infra/multipass/rendered/ssh_config"
[[ -f "$ssh_cfg" ]] || { echo "Run infra/multipass/ssh-config.sh first" >&2; exit 1; }
primary="${HC_PRIMARY_HOST:-hc-primary}"
primary_url="${HC_PRIMARY_URL:-http://hc-primary.local}"
nodes=("$@"); [[ ${#nodes[@]} -gt 0 ]] || nodes=(hc-node1 hc-node2)

token="$(ssh -F "$ssh_cfg" "$primary" "grep '^HC_NODE_ENROLL_TOKEN=' ~/homecloud/deploy/.env | cut -d= -f2-")"
[[ -n "$token" ]] || { echo "No HC_NODE_ENROLL_TOKEN on $primary (run deploy-dev.sh first)" >&2; exit 1; }

for n in "${nodes[@]}"; do
  echo ">> $n"
  rsync -az --delete -e "ssh -F $ssh_cfg" --exclude '__pycache__/' --exclude 'tests/' \
    "$root/node-agent/" "$n:hc-node-agent-src/"
  # Token goes over stdin to the installer (never on a command line).
  ssh -F "$ssh_cfg" "$n" \
    "cd ~/hc-node-agent-src && sudo HC_NODE_NAME=$n HC_PRIMARY_URL=$primary_url ./deploy/install-ubuntu.sh --token-stdin" <<<"$token"
done
