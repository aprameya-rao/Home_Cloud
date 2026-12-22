# Multipass Development Environment

**Status:** Phase 0. Templates written and render-tested; instances not yet launched.
**Decision:** `docs/decisions/ADR-0002-multipass-development-environment.md`
**Runbook:** `docs/environment/06-multipass-setup-and-verification.md`

## Layout

| Path | Committed | Purpose |
|---|---|---|
| `vars.env.example` | Yes | Instance names, sizes, image, subnet (source of truth for specs) |
| `vars.env` | **No** (gitignored) | Your local copy |
| `cloud-init/primary.yaml` | Yes | `hc-primary` template |
| `cloud-init/node.yaml` | Yes | `hc-node1` / `hc-node2` template |
| `render.sh` | Yes | Fills templates from `vars.env` → `rendered/` |
| `rendered/` | **No** (gitignored) | Rendered cloud-init (contains your public key) |

## What cloud-init sets up

Both templates:
- Set the hostname. Keep the Multipass `ubuntu` user and add `hcadmin` (SSH key only, passwordless sudo for development).
- Turn off SSH password and root login.
- Update packages; install `unattended-upgrades`, `avahi-daemon` + `libnss-mdns` (for `*.local` names), `ufw`, `curl`, `jq`.
- Enable UFW: deny inbound by default; allow SSH from `HC_VM_SUBNET` only.

Primary only: also allow 80/443 from `HC_VM_SUBNET`, and install `git`.
Node only: create a `HC_NODE_DATA_SIZE` loopback ext4 filesystem at `/srv/hc-node`; allow `HC_NODE_AGENT_PORT` from `HC_VM_SUBNET`.

Docker is **not** installed by cloud-init; that is Phase 1.

## Quick start

```bash
ssh-keygen -t ed25519 -f ~/.ssh/homecloud_ed25519 -C homecloud-dev
cp infra/multipass/vars.env.example infra/multipass/vars.env   # set HC_VM_SUBNET from the probe test
infra/multipass/render.sh
source infra/multipass/vars.env
multipass launch "$HC_IMAGE" --name hc-primary --cpus "$HC_PRIMARY_CPUS" \
  --memory "$HC_PRIMARY_MEMORY" --disk "$HC_PRIMARY_DISK" \
  --cloud-init infra/multipass/rendered/hc-primary.yaml --timeout 900
```

Nodes, verification and snapshots: see the runbook.

## Guardrails

- Run the probe test (runbook step 1) before the first real launch. A wrong `HC_VM_SUBNET` locks out `multipass shell` because of UFW.
- Do not run VirtualBox VMs at the same time.
- Never commit `vars.env`, `rendered/` or private keys.
- `multipass delete --purge` is permanent and also removes snapshots.
- Do not touch the Dell, the phones or the external HDD in Phase 0.
