# ADR-0002 — Move the Development Environment to Multipass

- **Status:** Accepted (owner decision, 2026-12-22). Implementation pending Phase 0 validation.
- **Date:** 2026-12-22
- **Deciders:** Project owner
- **Supersedes:** [ADR-0001](ADR-0001-development-network-topology.md)
- **Related:** `docs/environment/01`–`06`, `infra/multipass/`

## Context

Phase 0 built a VirtualBox 7.2.22 environment on the Apple M5 MacBook (macOS 27): three VMs on NAT Network `hc-natnet`. The network passed validation, but:

- Oracle documents VirtualBox 7.2 host support for macOS 13–26 only. **macOS 27 is unsupported.**
- Bridged networking on macOS 27 is reported broken (VirtualBox issue #941).
- The Mac can reach VMs only through per-service loopback port forwards.
- OS installs are manual: download the ISO, verify it, run the interactive installer, then edit netplan by hand. The image-verification and OS-install checklist items were never completed, and the VMs cannot be reproduced from the repo.
- VM names drifted from the plan (`Server` vs `HomeCloud-Primary`), and so did the specs (nodes at 1 vCPU).

The owner decided to move the test environment to **Multipass**. Multipass 1.17.2 is installed and uses the QEMU driver (command-verified).

## Decision

Use **Multipass (QEMU driver) with cloud-init** for all development and simulation instances.

| Item | Value |
|---|---|
| Hypervisor | Multipass 1.17.2, driver `qemu` (default) |
| Image | `26.04` (Ubuntu 26.04 LTS "resolute", ARM64 cloud image); fallback `24.04` (noble) |
| Instances | `hc-primary`, `hc-node1`, `hc-node2` (planned names finally match real ones) |
| Provisioning | cloud-init files in `infra/multipass/cloud-init/`, rendered locally with the owner's SSH public key |
| Network | Default Multipass network (macOS vmnet shared mode, normally `192.168.64.0/24`). The Mac reaches instances directly; instances reach each other; internet goes through NAT via the Mac. |
| Addressing | Addresses come from macOS DHCP. Record actual addresses; do not hard-code them in the application. Nodes register their own address. |
| Node storage | Fixed-size loopback ext4 filesystem per node (default 3 GB) at `/srv/hc-node` |
| Snapshots | `multipass snapshot` (instance stopped) |
| LAN access | Deferred to Phase 13. `--network en0` (bridged Wi-Fi) is an optional experiment only. |

## Options considered

### A — Stay on VirtualBox (rejected)
It is already working, but runs on an unsupported host OS, needs manual installs, port-forwards everything, and is not reproducible from the repo. Multipass 1.17 has also deprecated its own VirtualBox driver, which signals that the ecosystem is moving away.

### B — Multipass, QEMU driver (selected)
Pros: built for Ubuntu; checks image hashes automatically; cloud-init makes instances reproducible; the Mac reaches instances directly; snapshots built in; scriptable CLI. Cons: Ubuntu-only images (acceptable, since every target here is Ubuntu); no extra virtual disks (handled with loop files); addresses come from DHCP rather than fixed configuration; still uses macOS vmnet, so must be validated on macOS 27.

### C — Multipass, `applevz` driver (deferred)
The Apple Virtualization framework driver is a preview in 1.17. Revisit when it is stable, or if QEMU networking misbehaves on macOS 27.

### D — UTM / Lima / Colima (not selected)
Viable, but they offer no advantage over Multipass for an all-Ubuntu fleet. Lima/Colima focus on containers rather than whole server VMs.

## Consequences

### Positive
- The environment is rebuilt from committed files: `multipass launch ... --cloud-init`.
- No manual ISO download or verification; images are fetched and hash-checked by Multipass.
- No port-forward table to maintain; the dashboard is reached at `http://<hc-primary-ip>`.
- Snapshot and restore are first-class.
- Naming and specs are fixed in code (`infra/multipass/vars.env.example`), so they cannot drift silently.

### Negative
- The Phase 0 network validation must be redone on Multipass.
- Instance addresses are DHCP-assigned. They are normally stable but not guaranteed, so the software must tolerate address changes. This matches real phones over USB tethering anyway.
- Multipass cannot attach extra virtual disks; node data areas are loop files inside the instance disk.
- The retired VirtualBox VMs were deleted on 2026-12-23, freeing their disk space.

### Risks
- **macOS 27 + vmnet.** Multipass's QEMU driver also relies on macOS vmnet/Internet Sharing. A probe instance must confirm launch, DHCP and internet access before the real instances are built. Known fixes: toggle Internet Sharing or the firewall, allow `qemu-system-aarch64` and `multipassd` in the macOS firewall, and disconnect VPNs.
- Do not run VirtualBox VMs and Multipass instances at the same time.
- The vmnet shared subnet is reachable only from the Mac. Do not treat it as a security boundary.

## Revisit triggers
1. The probe instance cannot get DHCP or internet access on macOS 27 → try `applevz`, then fall back to the archived VirtualBox environment.
2. LAN access is needed before Phase 13 → test `--network en0`.
3. The `applevz` driver becomes stable.

## References
- Multipass documentation: drivers, networking troubleshooting, snapshots, cloud-init.
- Multipass 1.17 release notes: `applevz` preview driver; VirtualBox driver deprecated.
- ADR-0001 and `docs/archive/virtualbox/`.
