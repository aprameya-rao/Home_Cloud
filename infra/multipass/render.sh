#!/usr/bin/env bash
# Render cloud-init templates into infra/multipass/rendered/ (gitignored).
# Usage: infra/multipass/render.sh   (reads infra/multipass/vars.env)
set -euo pipefail

here="$(cd "$(dirname "$0")" && pwd)"
vars="$here/vars.env"
[[ -f "$vars" ]] || { echo "Missing $vars (copy vars.env.example)" >&2; exit 1; }
# shellcheck source=/dev/null
source "$vars"

[[ -f "$HC_SSH_PUBKEY_FILE" ]] || { echo "Missing public key $HC_SSH_PUBKEY_FILE" >&2; exit 1; }
pubkey="$(head -n 1 "$HC_SSH_PUBKEY_FILE")"
case "$pubkey" in
  ssh-ed25519\ *|ssh-rsa\ *|ecdsa-*) ;;
  *) echo "$HC_SSH_PUBKEY_FILE does not look like a public key" >&2; exit 1 ;;
esac

out="$here/rendered"
mkdir -p "$out"
chmod 700 "$out"

render() { # template hostname output
  sed -e "s|__HC_HOSTNAME__|$2|g" \
      -e "s|__HC_ADMIN_USER__|$HC_ADMIN_USER|g" \
      -e "s|__HC_SSH_PUBKEY__|$pubkey|g" \
      -e "s|__HC_VM_SUBNET__|$HC_VM_SUBNET|g" \
      -e "s|__HC_NODE_DATA_SIZE__|$HC_NODE_DATA_SIZE|g" \
      -e "s|__HC_NODE_AGENT_PORT__|$HC_NODE_AGENT_PORT|g" \
      "$1" > "$3"
  if grep -q '__HC_[A-Z_]*__' "$3"; then
    echo "Unrendered placeholder in $3" >&2; exit 1
  fi
  echo "rendered $3"
}

render "$here/cloud-init/primary.yaml" "$HC_PRIMARY_NAME" "$out/$HC_PRIMARY_NAME.yaml"
for n in $HC_NODE_NAMES; do
  render "$here/cloud-init/node.yaml" "$n" "$out/$n.yaml"
done
