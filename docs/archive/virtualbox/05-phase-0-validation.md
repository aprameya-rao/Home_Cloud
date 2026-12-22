# Phase 0 — Validation Checklist

**Status:** In progress — network validation complete; remaining Phase 0 items pending.
**Date:** 2026-11-25
**Scope:** MacBook + VirtualBox only. No Dell, phone, or HDD changes.
**Runbook:** `06-network-setup-and-verification.md` for the repeatable network setup and test commands.

## How to use this document

Record `Pass`, `Fail`, `N/A`, or `Pending` for every item. Attach command output or a short evidence note. Do not mark a section complete while any required item is `Fail` or `Pending`.

**As-built note:** The implemented network baseline is NAT Network `hc-natnet` with static addressing, not NAT + host-only. Host-only and bridged tests are not applicable to the current build.

## A. Host compatibility

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| A1 | Apple Silicon confirmed | `uname -m` → `arm64` | Pending |
| A2 | macOS version and build recorded | `sw_vers` | Pending |
| A3 | macOS 27 risk accepted | This document and ADR | Pending |
| A4 | VirtualBox version recorded | `VBoxManage --version` | Pending |
| A5 | VirtualBox 7.2.22+ confirmed | Version output | Pending |
| A6 | Extension Pack status recorded | `VBoxManage list extpacks` | Pending |
| A7 | RAM recorded | `sysctl -n hw.memsize` | Pending |
| A8 | Free disk ≥150 GB | `df -h /` | Pending |
| A9 | Existing VMs inventoried | `VBoxManage list vms` | Pass |
| A10 | Existing host-only/NAT networks inventoried | `VBoxManage list hostonlynets`, `list --long natnets` | Pass |
| A11 | No competing hypervisor running | Process inventory | Pending |
| A12 | Active Wi-Fi interface and LAN subnet recorded | `route -n get default`, `ifconfig` | Pending |

## B. Image verification

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| B1 | Ubuntu 26.04.1 ARM64 ISO downloaded | Filename and size | Pending |
| B2 | SHA-256 matches official value | `shasum -a 256` vs `SHA256SUMS` | Pending |
| B3 | GPG signature verified or deviation accepted | `gpg --verify` | Pending |
| B4 | EFI AArch64 loader present | `EFI/BOOT/BOOTAA64.EFI` | Pending |
| B5 | Fallback 24.04.5 ISO identified | Documented in `02-image-verification.md` | Pending |

## C. Probe VM and ARM64 boot

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| C1 | Probe VM created as ARM64 | `VBoxManage showvminfo hc-probe` | Pending |
| C2 | EFI firmware enabled | `showvminfo` | Pending |
| C3 | ISO boots to GRUB/installer | Console evidence | Pending |
| C4 | Guest reports `aarch64` | `uname -m` in installer shell | Pending |
| C5 | Disk detected by installer | `lsblk` | Pending |
| C6 | VirtualBox 7.2 ARM limits recorded | VMSVGA, no unattended install, no TPM/nested virt | Pending |

## D. Network validation — NAT Network (as built)

The implemented baseline is NAT Network, not host-only or bridged.

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| D1 | `hc-natnet` created and enabled | `VBoxManage list --long natnets` | Pass |
| D2 | IPv4 `172.30.40.0/24`, gateway `.1` | NAT Network listing | Pass |
| D3 | IPv6 disabled | NAT Network listing | Pass |
| D4 | All three VMs attached to `hc-natnet` | `showvminfo ... --machinereadable` | Pass |
| D5 | Static address on Server `.10` | `ip -br a` | Pass |
| D6 | Static address on Node 1 `.11` | `ip -br a` | Pass |
| D7 | Static address on Node 2 `.12` | `ip -br a` | Pass |
| D8 | Default route via `172.30.40.1` | `ip -4 route` | Pass |
| D9 | Internet works on all VMs | `ping 1.1.1.1` | Pass |
| D10 | DNS resolution works | `getent hosts ubuntu.com` | Pass |
| D11 | Server → Node 1 | `ping 172.30.40.11` | Pass |
| D12 | Server → Node 2 | `ping 172.30.40.12` | Pass |
| D13 | Node 1 → Node 2 | `ping 172.30.40.12` | Pass |
| D14 | SSH between VMs | `/dev/tcp` checks | Pass |
| D15 | Mac → Server SSH via `127.0.0.1:2222` | `ssh -p 2222` | Pass |
| D16 | Mac → Node 1 SSH via `127.0.0.1:2223` | `ssh -p 2223` | Pass |
| D17 | Mac → Node 2 SSH via `127.0.0.1:2234` | `ssh -p 2234` | Pass |
| D18 | HTTP/HTTPS forward rules present | `VBoxManage list --long natnets` | Pass |
| D19 | Mac → Server HTTP listener | `nc -vz 127.0.0.1 8080` | N/A — no web service until Phase 2 |
| D20 | Direct Mac → `172.30.40.10` ping | `ping` | Pass — failure expected |
| D21 | Static config survives reboot | Recheck `ip -br a` / `ip -4 route` | Pass |
| D22 | Host-only mode | Not used | N/A |
| D23 | Bridged Wi-Fi | Not used | N/A |

## E. Primary VM installation

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| E1 | VM created with 2 vCPU / 4 GB / 64 GB | `showvminfo` | Pending |
| E2 | Ubuntu 26.04.1 installed | Console/login | Pending |
| E3 | Hostname `hc-primary` | `hostnamectl` | Pending |
| E4 | Administrative user created | Login test | Pending |
| E5 | SSH server installed | `systemctl status ssh` | Pending |
| E6 | Dedicated Ed25519 key works | `ssh -i ...` | Pending |
| E7 | Password SSH disabled or planned | `sshd_config` review | Pending |
| E8 | Single NAT Network adapter detected | `ip -br link` | Pass |
| E9 | Static address on `hc-natnet` | `ip -br a` | Pass |
| E10 | Default route via `172.30.40.1` | `ip r` | Pass |
| E11 | DNS resolution works | `getent hosts` | Pass |
| E12 | No host-only NIC configured | `ip -br link` | Pass |

## F. Access and behaviour

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| F1 | Mac → primary SSH | `ssh -p 2222 hcadmin@127.0.0.1` | Pass |
| F2 | Mac → primary HTTP test | Temporary `python3 -m http.server` and `curl` | Pending — Phase 2 |
| F3 | Primary → internet | `apt update` | Pass |
| F4 | Node → primary (after Phase 6) | Deferred | N/A |
| F5 | LAN → primary dashboard | Deferred to Phase 13 | N/A |
| F6 | Reboot persistence | Repeat F1–F3 after reboot | Pass |
| F7 | Mac sleep/wake behaviour | Note any network/time drift | Pending |
| F8 | Time synchronisation | `timedatectl` | Pending |

## G. Recovery and documentation

| ID | Check | Command / evidence | Status |
|---|---|---|---|
| G1 | Baseline snapshot created | `VBoxManage snapshot ... take phase0-baseline` | Pending |
| G2 | Snapshot revert tested | Revert, boot, verify SSH | Pending |
| G3 | Actual IPs and routes recorded | `03-network-topology.md` | Pass |
| G4 | Actual VM and network settings recorded | `06-network-setup-and-verification.md` | Pass |
| G5 | Rollback commands documented | `infra/virtualbox/README.md` | Pass |
| G6 | No secrets committed | `git status`, secret scan | Pending |
| G7 | No Dell/phone/HDD changes | Owner confirmation | Pending |

## Definition of done

Phase 0 is complete when:

1. Host inventory is complete and the macOS 27/VirtualBox compatibility risk is recorded.
2. The Ubuntu ARM64 image is verified, or the 24.04.5 fallback is selected with a recorded reason.
3. The probe VM proves ARM64 EFI boot and the selected network modes.
4. The topology decision is recorded in the ADR with actual test evidence.
5. The primary VM is installed with the approved 2 vCPU / 4 GB / 64 GB specification.
6. Mac access over SSH and a temporary HTTP listener is proven.
7. Reboot persistence and snapshot/revert are proven.
8. Actual addresses and settings are documented, not assumed.
9. LAN access is explicitly marked as deferred to Phase 13.
10. No real hardware has been touched.

## Rollback

Only run destructive commands after explicit confirmation. `unregistervm --delete` deletes the VM's disks.

The current VM names are `Server`, `MobileNode1`, and `MobileNode2`. Substitute the VM you intend to remove.

```bash
# Power off
VBoxManage controlvm "Server" poweroff

# Unregister and delete the VM and its disks (destructive)
VBoxManage unregistervm "Server" --delete

# Remove the active NAT Network if it was created for this phase
VBoxManage natnetwork remove --netname "hc-natnet"

# Optional: host-only was not created for the current baseline
# VBoxManage hostonlynet remove --name "hc-mgmt"
```

Before deleting anything, export or record the VM configuration and any logs needed for diagnosis.
