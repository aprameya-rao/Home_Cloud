# Archive — VirtualBox Phase 0 Environment (retired)

**Status:** Retired on 2026-12-22 and superseded by Multipass (ADR-0002).
**Built and validated:** 2026-11-25.

These documents record the original VirtualBox development environment: NAT Network `hc-natnet` (`172.30.40.0/24`), the VMs `Server` / `MobileNode1` / `MobileNode2` at `.10` / `.11` / `.12`, and loopback port forwards. They are kept as evidence for ADR-0001 and for reference. **Do not follow them for new work.**

| File | Content |
|---|---|
| `02-image-verification.md` | Manual Ubuntu ISO verification plan (never completed) |
| `03-network-topology.md` | As-built NAT Network topology and traffic matrix |
| `04-vm-specifications.md` | VirtualBox VM sizing |
| `05-phase-0-validation.md` | VirtualBox Phase 0 checklist (network section passed) |
| `06-network-setup-and-verification.md` | Reproducible NAT Network runbook |
| `infra-virtualbox-README.md` | Former `infra/virtualbox/README.md` |
| `vars.env.example` | Former `infra/virtualbox/vars.env.example` |

## What was learned (carried forward)

- Bridged networking on macOS 27 + Wi-Fi is unreliable (VirtualBox issue #941) and is still deferred to Phase 13.
- The development environment is Mac-only; LAN access must be validated on the real Dell.
- VM-to-VM networking is enough to develop the `StorageNode` protocol.
- The VM checklist never verified the guest OS install: items E2–E7 and the image checks stayed `Pending`.

## Current state of the retired environment

Command-verified on 2026-12-22: VirtualBox 7.2.22 is installed; `Server`, `MobileNode1` and `MobileNode2` are registered and powered off; `hc-natnet` still exists. The previously listed `ERP` VM is no longer registered.

## Decommissioning

**Done 2026-12-23** with owner approval: all three VMs (with disks) and `hc-natnet` were deleted using the commands below. VirtualBox itself remains installed.


Do this only after the Multipass environment has passed Phase 0 validation **and** the owner has confirmed. `--delete` permanently removes the VM disks.

```bash
VBoxManage list runningvms                     # must be empty
VBoxManage unregistervm "MobileNode2" --delete
VBoxManage unregistervm "MobileNode1" --delete
VBoxManage unregistervm "Server" --delete
VBoxManage natnetwork remove --netname "hc-natnet"
```

Uninstalling VirtualBox itself is optional and is the owner's choice.
