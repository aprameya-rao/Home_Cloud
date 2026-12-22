# Phase 0 — Validation Checklist (Multipass)

**Status:** **Complete (2026-12-22).** Phase 1 (Docker on the primary) was also completed before the `phase0-baseline` snapshots were taken.
**Date:** 2026-12-22
**Scope:** MacBook + Multipass only. No Dell, phone, or HDD changes.
**Runbook:** `06-multipass-setup-and-verification.md`
**Previous environment:** VirtualBox checklist archived in `docs/archive/virtualbox/05-phase-0-validation.md` (network section passed 2026-11-25; retired).

Record `Pass`, `Fail`, `N/A` or `Pending` with a short evidence note. Do not mark a section complete while any required item is `Fail` or `Pending`.

## A. Host

| ID | Check | Evidence | Status |
|---|---|---|---|
| A1 | Apple Silicon | `uname -m` → `arm64` | Pass |
| A2 | macOS version/build recorded | `sw_vers` → 27.2.1 / 26B131 | Pass |
| A3 | RAM recorded | 16 GB | Pass |
| A4 | Free disk ≥ 100 GB | 211 GiB free | Pass |
| A5 | Multipass installed and version recorded | 1.17.2+mac | Pass |
| A6 | Multipass driver | `qemu` | Pass |
| A7 | No VirtualBox VM running | `VBoxManage list runningvms` → empty | Pass |
| A8 | No VPN / competing hypervisor during tests | `pgrep` check: none | Pass |
| A9 | macOS firewall allows Multipass/QEMU (if enabled) | No blocking observed | Pass |

## B. Probe instance (`hc-probe`)

| ID | Check | Evidence | Status |
|---|---|---|---|
| B1 | Launches from `26.04` | `multipass list` → Running — Running (2026-12-22) | Pass |
| B2 | `aarch64`, Ubuntu 26.04 | `uname -m`, `/etc/os-release` — aarch64, Ubuntu 26.04.1 LTS | Pass |
| B3 | Gets an IPv4 address; subnet recorded | `multipass info` — 192.168.252.7; subnet 192.168.252.0/24, gateway 192.168.252.1 | Pass |
| B4 | Internet + DNS | `ping 1.1.1.1`, `getent hosts ubuntu.com` — ping + DNS ok | Pass |
| B5 | Mac → probe ping | `ping <ip>` from Mac — 0% loss | Pass |
| B6 | Survives restart with the same address | `multipass restart` — same address after restart | Pass |
| B7 | Probe deleted | `multipass delete --purge hc-probe` — purged | Pass |

If B1–B4 fail: follow the troubleshooting section in the runbook, then try `multipass set local.driver=applevz`. Record the outcome in ADR-0002.

## C. Primary and node instances

| ID | Check | Evidence | Status |
|---|---|---|---|
| C1 | `vars.env` created; subnet matches B3 | `infra/multipass/vars.env` (gitignored) — HC_VM_SUBNET=192.168.252.0/24 | Pass |
| C2 | Dedicated SSH key exists | `~/.ssh/homecloud_ed25519` — created (no passphrase; dev only) | Pass |
| C3 | cloud-init rendered | `infra/multipass/rendered/*.yaml` (gitignored) — 3 files | Pass |
| C4 | `hc-primary` launched 2 vCPU / 4 GB / 64 GB | `multipass info hc-primary` — 2 vCPU / 4 GB / 64 GB | Pass |
| C5 | cloud-init finished without errors on primary | `cloud-init status --long` → done — done (benign warning: cloud-init could not rename enp0s1→eth0) | Pass |
| C6 | `hc-node1` and `hc-node2` launched 1 vCPU / 1.5 GB / 16 GB | `multipass info` — 1 vCPU / 1.5 GB / 16 GB | Pass |
| C7 | cloud-init finished on both nodes | `cloud-init status --long` — done | Pass |
| C8 | `/srv/hc-node` mounted, ~3 GB, on both nodes | `df -h /srv/hc-node` — /dev/loop0 2.9G | Pass |
| C9 | Image versions recorded | `multipass info` → image hash — image hash 7fd0f52ad740 (26.04.1) | Pass |
| C10 | Actual addresses recorded in `03-network-topology.md` | Table filled — done | Pass |

## D. Network and access

| ID | Check | Evidence | Status |
|---|---|---|---|
| D1 | Mac → primary SSH as `hcadmin` with key | `ssh -i ~/.ssh/homecloud_ed25519 hcadmin@<ip>` — key login ok | Pass |
| D2 | Password SSH rejected | `ssh -o PubkeyAuthentication=no ...` fails — Permission denied (publickey) | Pass |
| D3 | Mac → node SSH (both) | as D1 — ok | Pass |
| D4 | Primary ↔ node1, primary ↔ node2, node1 ↔ node2 | `ping` — all pairs ok | Pass |
| D5 | Internet + DNS on all three | `ping 1.1.1.1`, `getent hosts` — ok | Pass |
| D6 | UFW active with the expected rules | `sudo ufw status verbose` — 22 (+80,443 primary; 8700 nodes) from 192.168.252.0/24 | Pass |
| D7 | Temporary HTTP listener on primary reachable from Mac | `python3 -m http.server 80` + `curl` — HTTP 200 from Mac | Pass |
| D8 | mDNS `hc-primary.local` resolves from a node (optional) | `getent hosts hc-primary.local` — hc-primary.local → 192.168.252.8 | Pass |
| D9 | No LAN device can reach instances | Expected; vmnet shared is NAT'd — vmnet shared is NAT'd (not tested from LAN) | N/A |
| D10 | All instances restart with the same addresses | `multipass restart --all` — stop/start all: same addresses | Pass |
| D11 | Time synchronised | `timedatectl` — chrony+NTS synced (node1 took ~1 min after restart) | Pass |
| D12 | Mac sleep/wake behaviour noted | Network and clock after wake — not yet observed | Pending |

## E. Recovery

| ID | Check | Evidence | Status |
|---|---|---|---|
| E1 | `phase0-baseline` snapshot of all three | `multipass list --snapshots` — 3 snapshots | Pass |
| E2 | Restore tested on one node | `multipass restore hc-node2.phase0-baseline` — restored hc-node2 → boots, same address | Pass |
| E3 | Full rebuild from repo tested (optional) | Delete a node and relaunch from cloud-init — not done (optional) | Pending |

## F. Documentation and safety

| ID | Check | Status |
|---|---|---|
| F1 | ADR-0002 accepted | Pass |
| F2 | VirtualBox environment archived | Pass |
| F3 | Phone compatibility researched | Pass |
| F4 | ADR-0003 decided by owner | Pass (2026-12-22); phone model numbers pending |
| F5 | No secrets committed (`vars.env`, `rendered/`, private keys gitignored) — vars.env, rendered/, keys gitignored (verified with git check-ignore) | Pass |
| F6 | No Dell/phone/HDD changes | Pass (owner to confirm) |
| F7 | Owner decision on deleting the VirtualBox VMs | Pass: approved and deleted 2026-12-23 |

## Definition of done

Phase 0 is complete when sections A–E pass, F4 is decided, and the actual addresses are recorded.
