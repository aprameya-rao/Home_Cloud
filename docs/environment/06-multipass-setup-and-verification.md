# Phase 0 — Multipass Setup and Verification Runbook

**Status:** Written; not yet executed.
**Date:** 2026-12-22
**Related:** ADR-0002, `03-network-topology.md`, `04-vm-specifications.md`, `05-phase-0-validation.md`, `infra/multipass/`

All commands run on the Mac from the repo root unless marked *(in instance)*.

## 0. Preconditions

```bash
VBoxManage list runningvms        # must print nothing
multipass version                 # 1.17.2+mac or later
multipass get local.driver        # qemu
```

Disconnect any VPN. If the macOS firewall is on, allow `multipassd` and `qemu-system-aarch64`.

## 1. Probe the network (disposable)

```bash
multipass launch 26.04 --name hc-probe --cpus 1 --memory 1G --disk 8G
multipass info hc-probe                       # note IPv4 → subnet
multipass exec hc-probe -- uname -m           # aarch64
multipass exec hc-probe -- grep VERSION= /etc/os-release
multipass exec hc-probe -- ip -br a
multipass exec hc-probe -- ip -4 route
multipass exec hc-probe -- ping -c 3 1.1.1.1
multipass exec hc-probe -- getent hosts ubuntu.com
ping -c 3 <probe-ip>                          # from the Mac
ifconfig bridge100 | grep 'inet '             # Mac gateway address
multipass restart hc-probe && multipass info hc-probe | grep IPv4   # same address?
```

Record results in checklist section B. When finished:

```bash
multipass delete --purge hc-probe             # removes the probe only
```

## 2. SSH key and variables

```bash
ssh-keygen -t ed25519 -f ~/.ssh/homecloud_ed25519 -C homecloud-dev
cp infra/multipass/vars.env.example infra/multipass/vars.env
# Edit vars.env: set HC_VM_SUBNET to the subnet found in step 1.
```

`vars.env` is gitignored. Only the **public** key is embedded in the rendered cloud-init.

## 3. Render cloud-init

```bash
infra/multipass/render.sh
ls infra/multipass/rendered/                  # hc-primary.yaml hc-node1.yaml hc-node2.yaml
```

`rendered/` is gitignored.

## 4. Launch the primary

```bash
source infra/multipass/vars.env
multipass launch "$HC_IMAGE" --name hc-primary \
  --cpus "$HC_PRIMARY_CPUS" --memory "$HC_PRIMARY_MEMORY" --disk "$HC_PRIMARY_DISK" \
  --cloud-init infra/multipass/rendered/hc-primary.yaml --timeout 900

multipass exec hc-primary -- cloud-init status --wait --long
multipass info hc-primary
```

## 5. Launch the nodes

```bash
for n in hc-node1 hc-node2; do
  multipass launch "$HC_IMAGE" --name "$n" \
    --cpus "$HC_NODE_CPUS" --memory "$HC_NODE_MEMORY" --disk "$HC_NODE_DISK" \
    --cloud-init "infra/multipass/rendered/$n.yaml" --timeout 900
  multipass exec "$n" -- cloud-init status --wait --long
  multipass exec "$n" -- df -h /srv/hc-node
done
multipass list
```

Record the addresses in `03-network-topology.md`.

## 6. Verify

SSH from the Mac (optional `~/.ssh/config` entry, using the recorded IP):

```text
Host hc-primary
  HostName <hc-primary-ip>
  User hcadmin
  IdentityFile ~/.ssh/homecloud_ed25519
```

```bash
ssh hc-primary 'hostname; sudo ufw status verbose; timedatectl | grep synchronized'
ssh -o PubkeyAuthentication=no -o PreferredAuthentications=password hcadmin@<hc-primary-ip>  # must fail
```

Connectivity *(in each instance, via `multipass exec <name> --`)*:

```bash
ping -c 3 <other-instance-ip>
ping -c 3 1.1.1.1
getent hosts ubuntu.com
getent hosts hc-primary.local     # optional mDNS check, from a node
```

Temporary HTTP check:

```bash
multipass exec hc-primary -- sudo timeout 60 python3 -m http.server 80 &
curl -I http://<hc-primary-ip>/
```

Restart persistence:

```bash
multipass restart --all
multipass list                     # same addresses?
```

## 7. Snapshots

Snapshots require the instance to be stopped.

```bash
multipass stop --all
for n in hc-primary hc-node1 hc-node2; do
  multipass snapshot "$n" --name phase0-baseline --comment "Phase 0 validated baseline"
done
multipass list --snapshots
multipass start --all
```

Restore test (on a node only; this discards the node's current state):

```bash
multipass stop hc-node2
multipass restore hc-node2.phase0-baseline --destructive
multipass start hc-node2
```

## Day-to-day

```bash
multipass start hc-primary            # nodes only when needed
multipass shell hc-primary            # or: ssh hc-primary
multipass stop --all                  # before heavy Mac work
```

## Troubleshooting

| Symptom | Check |
|---|---|
| Launch hangs at "Waiting for initialization" / no IPv4 | Disconnect VPN; toggle macOS Internet Sharing or firewall off and on; allow `qemu-system-aarch64`; `sudo launchctl kickstart -k system/com.canonical.multipassd`. |
| Instance has no internet but has an IP | `ip -4 route` default via gateway; check macOS firewall "Block all incoming"; disconnect VPN. |
| `multipass shell` broke after cloud-init | `HC_VM_SUBNET` was wrong, so UFW blocked the Multipass SSH connection. Fix `vars.env`, re-render, delete and relaunch the instance. |
| cloud-init errors | `multipass exec <n> -- sudo cat /var/log/cloud-init-output.log` |
| Address changed after restart | Expected occasionally (DHCP). Update `03-network-topology.md` and `~/.ssh/config`. The application must not depend on fixed addresses. |
| `/srv/hc-node` missing | `sudo mount -a`; check `/etc/fstab` and that `/var/lib/hc-node/data.img` exists. |
| QEMU networking unusable on macOS 27 | Try `multipass set local.driver=applevz` (preview; existing instances are not migrated). Record it in ADR-0002. |

## Teardown (confirmation required)

```bash
multipass delete hc-node2 && multipass purge   # one instance
multipass delete --all --purge                 # everything, including snapshots
```
