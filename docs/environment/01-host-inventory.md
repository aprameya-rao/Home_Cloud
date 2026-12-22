# Phase 0 — Host Inventory

**Status:** Command-verified on 2026-12-22, except items marked owner-reported or TBD.
**Scope:** MacBook development host only. The Dell, phones and external HDD are covered elsewhere.

## Host

| Item | Value | Source |
|---|---|---|
| Model / SoC | MacBook, Apple M5 | `sysctl machdep.cpu.brand_string` |
| Architecture | `arm64` | `uname -m` |
| RAM | 16 GB (17179869184 bytes) | `sysctl hw.memsize` |
| Internal storage | 512 GB (460 GiB volume) | `df -h /` |
| Free disk | ~211 GiB | `df -h /` (2026-12-22) |
| macOS | 27.2.1 (build 26B131) | `sw_vers` |
| Network | Wi-Fi only (`en0`); `en2`/`en3` Ethernet adapters present but unused | `multipass networks`, owner-reported |
| LAN subnet | TBD (not needed until Phase 13) | |

## Hypervisors

| Item | Value | Role |
|---|---|---|
| **Multipass** | **1.17.2+mac** (client and daemon) | **Active development hypervisor** (ADR-0002) |
| Multipass driver | `qemu` | Default; `applevz` is a 1.17 preview, not used |
| Multipass instances | None yet | |
| Multipass bridged network setting | Unset | LAN bridging deferred to Phase 13 |
| Multipass bridgeable interfaces | `en0` (Wi-Fi), `en2`, `en3` (Ethernet) | `multipass networks` |
| Available Ubuntu images | `26.04` (resolute, LTS, 20261212), `24.04` (noble), `22.04`, `26.10` | `multipass find` |
| VirtualBox | 7.2.22r175245 | **Retired** (ADR-0001 superseded) |
| VirtualBox VMs | None (`Server`, `MobileNode1`, `MobileNode2` deleted 2026-12-23) | See `docs/archive/virtualbox/README.md` |
| VirtualBox NAT network | `hc-natnet` deleted 2026-12-23 | — |

## Compatibility assessment

| Area | Assessment |
|---|---|
| Apple Silicon + Multipass | Supported. ARM64 Ubuntu cloud images; QEMU uses Hypervisor.framework. |
| macOS 27 | Newer than most documented testing. Multipass networking relies on macOS vmnet/Internet Sharing, so validate with a probe instance before building the real instances. |
| 16 GB RAM | Planned instances total 7 GB (4 GB primary + 2 × 1.5 GB nodes) plus QEMU overhead. That leaves ~8 GB for macOS. Stop nodes when they are not needed. |
| Disk | 211 GiB free. Planned instance disks total 96 GB maximum, allocated sparsely. |
| Wi-Fi only | The default Multipass network does not depend on Wi-Fi bridging. Bridging to `en0` is optional and deferred. |

## Re-run inventory (read-only)

```bash
sw_vers; uname -m
sysctl -n machdep.cpu.brand_string hw.memsize
df -h /
multipass version
multipass get local.driver
multipass networks
multipass find
multipass list
VBoxManage list runningvms   # must be empty while Multipass instances run
pgrep -fl 'VBoxHeadless|VirtualBoxVM|UTM|prl_|vmware|Tailscale|WireGuard'
```

## Rules

- Do not run VirtualBox VMs and Multipass instances at the same time.
- Disconnect VPNs while validating Multipass networking; VPNs commonly break vmnet NAT.
- If the macOS firewall is enabled, allow `multipassd` and `qemu-system-aarch64`.
- Do not upgrade macOS mid-phase. If an update happens, re-run the Phase 0 network checks.
