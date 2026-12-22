# VirtualBox Development Environment

**Status:** Phase 0 — NAT Network baseline is implemented and validated. Commands remain illustrative; no VM creation scripts are committed.
**Scope:** MacBook Apple Silicon development environment. The Dell, phones and external HDD are out of scope.

## Layout

| Item | Location |
|---|---|
| VM definitions and disks | `~/VirtualBox VMs/HomeCloud` (outside the repository) |
| ISO images | `~/Downloads/homecloud-isos` (outside the repository) |
| Documentation | `docs/environment/` and `docs/decisions/` |
| Environment variables | `infra/virtualbox/vars.env` (gitignored; copy from `vars.env.example`) |
| Network runbook | `docs/environment/06-network-setup-and-verification.md` |

Do not commit VDI/VMDK/VHD files, ISOs, VM logs, `.env` files or secrets.

## Naming

| Role | Planned VM name | Current VM name | Hostname (planned) |
|---|---|---|---|
| Primary server | `HomeCloud-Primary` | `Server` | `hc-primary` |
| Simulated node 1 | `HomeCloud-Node1` | `MobileNode1` | `hc-node1` |
| Simulated node 2 | `HomeCloud-Node2` | `MobileNode2` | `hc-node2` |
| Disposable validation VM | `hc-probe` | — | `hc-probe` |

VirtualBox group: `/HomeCloud`.

Use the **current** names in VirtualBox commands. Rename the VMs later only if you deliberately want to adopt the planned naming scheme.

## Networks

| Name | Type | Status | Purpose |
|---|---|---|---|
| `hc-natnet` | NAT Network | **Active baseline** | VM-to-VM traffic, internet access, loopback port forwards |
| `hc-mgmt` | Host-only | Optional, not configured | Direct Mac-to-VM addressing if needed later |
| `hc-node-net` | Internal | Optional, not configured | Bridged/internal experiment only |
| Per-VM NAT | NAT | Not used | Superseded by `hc-natnet` |

Current values:

| Setting | Value |
|---|---|
| Subnet | `172.30.40.0/24` |
| Gateway | `172.30.40.1` |
| Server | `172.30.40.10/24` |
| Node 1 | `172.30.40.11/24` |
| Node 2 | `172.30.40.12/24` |
| DHCP server | Enabled; all VMs use static addresses |
| IPv6 | Disabled |

See `docs/environment/03-network-topology.md` for the full address plan and traffic matrix.

## Prerequisites

- Apple Silicon Mac; ARM64 guests only.
- VirtualBox 7.2.x, preferably 7.2.22 or later.
- Ubuntu 26.04.1 LTS ARM64 live-server ISO, verified.
- At least 150 GB free disk for the full VM set.
- No competing hypervisor running concurrently.

## Read-only inventory

```bash
VBoxManage --version
VBoxManage list vms
VBoxManage list --platform-arch=arm ostypes
VBoxManage list bridgedifs
VBoxManage list hostonlynets
VBoxManage list --long natnets
VBoxManage list extpacks
```

## NAT Network setup

### Create or verify `hc-natnet`

```bash
VBoxManage natnetwork add \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --enable \
  --dhcp on \
  --ipv6 off
```

If the network already exists:

```bash
VBoxManage natnetwork modify \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --enable \
  --dhcp on \
  --ipv6 off
```

All VMs are static. Once no VM uses DHCP, it can be disabled:

```bash
VBoxManage natnetwork modify \
  --netname "hc-natnet" \
  --network "172.30.40.0/24" \
  --dhcp off
```

Verify:

```bash
VBoxManage list --long natnets
```

### Attach existing VMs

Power off each VM first. These commands are idempotent.

```bash
VBoxManage modifyvm "Server" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 82540EM \
  --cableconnected1 on

VBoxManage modifyvm "MobileNode1" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 virtio \
  --cableconnected1 on

VBoxManage modifyvm "MobileNode2" \
  --nic1 natnetwork \
  --nat-network1 "hc-natnet" \
  --nic-type1 82540EM \
  --cableconnected1 on
```

Verify:

```bash
VBoxManage showvminfo "Server" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
VBoxManage showvminfo "MobileNode1" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
VBoxManage showvminfo "MobileNode2" --machinereadable | grep -E 'nic1|nat-network1|nic-type1|cableconnected1'
```

### Create a new primary VM shell

This is for a clean rebuild, not the current `Server` VM.

```bash
VBoxManage createvm \
  --name "HomeCloud-Primary" \
  --platform-architecture=arm \
  --ostype "<Ubuntu ARM-compatible ostype>" \
  --groups "/HomeCloud" \
  --register

VBoxManage modifyvm "HomeCloud-Primary" \
  --memory 4096 \
  --cpus 2 \
  --firmware efi \
  --graphicscontroller vmsvga \
  --audio-enabled off \
  --usb-ehci off --usb-ohci off --usb-xhci off \
  --nic1 natnetwork --nat-network1 "hc-natnet" --nic-type1 82540EM

VBoxManage createmedium disk \
  --filename "$HOME/VirtualBox VMs/HomeCloud/HomeCloud-Primary/HomeCloud-Primary.vdi" \
  --size 65536

VBoxManage storagectl "HomeCloud-Primary" \
  --name "SATA" --add sata --controller IntelAhci

VBoxManage storageattach "HomeCloud-Primary" \
  --storagectl "SATA" --port 0 --device 0 --type hdd \
  --medium "$HOME/VirtualBox VMs/HomeCloud/HomeCloud-Primary/HomeCloud-Primary.vdi"

VBoxManage storageattach "HomeCloud-Primary" \
  --storagectl "SATA" --port 1 --device 0 --type dvddrive \
  --medium "$HOME/Downloads/homecloud-isos/ubuntu-26.04.1-live-server-arm64.iso"
```

## Static addressing

Edit the existing netplan file in each VM, usually `/etc/netplan/50-cloud-init.yaml`. Do not create a second file for the same interface.

Server example:

```yaml
network:
  version: 2
  ethernets:
    enp0s3:
      dhcp4: false
      addresses: [172.30.40.10/24]
      routes:
        - to: default
          via: 172.30.40.1
      nameservers:
        addresses: [1.1.1.1, 8.8.8.8]
```

Use `172.30.40.11/24` for Node 1 and `172.30.40.12/24` for Node 2. Apply safely:

```bash
sudo netplan try
sudo netplan apply
```

Full details are in `docs/environment/06-network-setup-and-verification.md`.

## NAT Network port forwards

```bash
VBoxManage natnetwork modify --netname "hc-natnet" \
  --port-forward-4 "ssh-server:tcp:127.0.0.1:2222:[172.30.40.10]:22" \
  --port-forward-4 "http-server:tcp:127.0.0.1:8080:[172.30.40.10]:80" \
  --port-forward-4 "https-server:tcp:127.0.0.1:8443:[172.30.40.10]:443" \
  --port-forward-4 "ssh-node1:tcp:127.0.0.1:2223:[172.30.40.11]:22" \
  --port-forward-4 "ssh-node2:tcp:127.0.0.1:2234:[172.30.40.12]:22"
```

| Host | Guest | Purpose |
|---|---|---|
| `127.0.0.1:2222` | `172.30.40.10:22` | Server SSH |
| `127.0.0.1:8080` | `172.30.40.10:80` | Dashboard HTTP |
| `127.0.0.1:8443` | `172.30.40.10:443` | Dashboard HTTPS |
| `127.0.0.1:2223` | `172.30.40.11:22` | Node 1 SSH |
| `127.0.0.1:2234` | `172.30.40.12:22` | Node 2 SSH |

Node 2 uses host port **2234** as built, not the earlier planned 2224. Host ports below 1024 require root on macOS; all current forwards use high ports.

Verify:

```bash
VBoxManage list --long natnets
nc -vz 127.0.0.1 2222
nc -vz 127.0.0.1 2223
nc -vz 127.0.0.1 2234
```

## Start, inspect and snapshot

```bash
VBoxManage startvm "Server"
VBoxManage showvminfo "Server" --details
VBoxManage showvminfo "Server" --machinereadable | grep -E 'nic1|nat-network1|nic-type1'
```

After Phase 1 is validated:

```bash
VBoxManage snapshot "Server" take "phase1-baseline" \
  --description "Ubuntu base install, network, SSH, UFW and Docker validated"
```

No snapshots exist yet. Do not describe a snapshot as a backup.

## Headless operation

```bash
VBoxManage startvm "Server" --type headless
```

Use SSH for normal work. Keep the GUI console for installation and recovery.

## Cleanup

Only after explicit confirmation:

```bash
VBoxManage controlvm "hc-probe" poweroff
VBoxManage unregistervm "hc-probe" --delete

VBoxManage natnetwork remove --netname "hc-natnet"

# Optional: host-only was not created for the current baseline
# VBoxManage hostonlynet remove --name "hc-mgmt"
```

`unregistervm --delete` deletes disks. Confirm before running.

## Guardrails

- NAT Network `hc-natnet` is the Phase 0 baseline. Do not use bridged mode on macOS 27 + Wi-Fi.
- Keep NAT Network port forwards bound to `127.0.0.1`. Do not expose them to the LAN or internet.
- Use ARM64 images only. Never use x86/x86_64 ISOs on this host.
- EFI firmware is required for ARM guests.
- No unattended installation; use the ISO installer.
- No nested virtualization; Docker containers are fine, VM-based Kubernetes drivers are not.
- Do not run VirtualBox VMs alongside another hypervisor.
- Do not store VM disks, ISOs or secrets in Git.
- Do not touch the Dell, phones or external HDD during Phase 0.

## Related documents

- `docs/environment/01-host-inventory.md`
- `docs/environment/02-image-verification.md`
- `docs/environment/03-network-topology.md`
- `docs/environment/04-vm-specifications.md`
- `docs/environment/05-phase-0-validation.md`
- `docs/environment/06-network-setup-and-verification.md`
- `docs/decisions/ADR-0001-development-network-topology.md`
