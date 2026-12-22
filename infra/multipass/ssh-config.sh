#!/usr/bin/env bash
# Write infra/multipass/rendered/ssh_config with the current instance addresses.
# Use: ssh -F infra/multipass/rendered/ssh_config hc-primary
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
# shellcheck source=/dev/null
source "$here/vars.env"
key="${HC_SSH_PUBKEY_FILE%.pub}"
out="$here/rendered/ssh_config"
mkdir -p "$here/rendered"
: > "$out"
for n in $HC_PRIMARY_NAME $HC_NODE_NAMES; do
  ip="$(multipass info "$n" --format json 2>/dev/null | jq -r --arg n "$n" '.info[$n].ipv4[0] // empty')" || true
  [[ -n "$ip" ]] || { echo "skip $n (no address)" >&2; continue; }
  cat >> "$out" <<CFG
Host $n
  HostName $ip
  User $HC_ADMIN_USER
  IdentityFile $key
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile $here/rendered/known_hosts
  # Reuse one connection: deploy scripts stay under the firewall's SSH rate limit (ufw limit).
  ControlMaster auto
  ControlPath ~/.ssh/hc-%C
  ControlPersist 120

CFG
  echo "$n $ip"
done
chmod 600 "$out"
