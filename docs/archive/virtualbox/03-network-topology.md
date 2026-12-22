# Phase 0 — Development Network Topology

**Status:** As built and validated — NAT Network baseline.
**Date:** 2026-11-25
**Scope:** VirtualBox development environment on the MacBook only.
**Runbook:** `06-network-setup-and-verification.md` contains the repeatable setup and verification commands.

## Constraints

- MacBook is **Wi-Fi only**.
- Host macOS is **27**, which is outside Oracle's documented VirtualBox 7.2 host support (macOS 13–26).
- VirtualBox 7.2 bridged networking on macOS 27 is reported to fail with `vmnet_start_interface` timeouts (issue #941).
- Bridged Wi-Fi rewrites the guest source MAC to the host Wi-Fi MAC, which can break DHCP reservations and cause address conflicts.
- MacBook has 16 GB RAM. The network design should not encourage running all VMs unnecessarily.
- LAN exposure is desirable but not required for Phase 0. Mac-only access is accepted for development and must be corrected for real deployment.

## Decision summary

| Option | Description | Status |
|---|---|---|
| **A. NAT Network** | All VMs share the VirtualBox NAT Network `hc-natnet`; static addressing; Mac access through loopback port forwards. | **Selected and validated Phase 0 baseline.** |
| B. NAT + host-only | A host-only network provides direct Mac-to-VM addressing, with NAT for internet access. | Not used. Optional if direct Mac-to-VM IP access is needed later. |
| C. Bridged + internal | Primary bridged to Wi-Fi for LAN presence; nodes on an internal network. | Not used. High risk on macOS 27 + Wi-Fi; defer LAN validation to Phase 13. |

**Rationale:** NAT Network provides VM-to-VM connectivity and internet access without relying on bridged or host-only `vmnet`. It has been implemented and validated on the current Mac. LAN visibility remains a Phase 13 correction item.

## Baseline — NAT Network

```text
MacBook
  |
  | Loopback forwards on 127.0.0.1:
  |   2222 -> Server:22      8080 -> Server:80      8443 -> Server:443
  |   2223 -> MobileNode1:22
  |   2234 -> MobileNode2:22
  |
VirtualBox NAT Network "hc-natnet"  172.30.40.0/24
Gateway: 172.30.40.1
DHCP server: enabled (all three VMs use static addresses)
IPv6: disabled
  |
  +-- Server        172.30.40.10/24
  |     Adapter 1: NAT Network hc-natnet
  |
  +-- MobileNode1   172.30.40.11/24
  |     Adapter 1: NAT Network hc-natnet
  |
  +-- MobileNode2   172.30.40.12/24
        Adapter 1: NAT Network hc-natnet
```

Properties:

- VMs reach each other directly over `172.30.40.0/24`.
- Each VM reaches the internet through the NAT Network.
- The Mac reaches SSH and dashboard ports through `127.0.0.1` forwards.
- The Mac cannot directly ping or route to `172.30.40.0/24`.
- No host-only adapter is configured.
- No LAN device can reach the VMs in this baseline.
- The primary does not route between networks; IP forwarding stays disabled.

## As-built VM and address plan

| Role | VirtualBox name | Planned hostname | `hc-natnet` address | Mac access |
|---|---|---|---|---|
| Primary | `Server` | `hc-primary` | `172.30.40.10/24` | `ssh -p 2222`; `http://127.0.0.1:8080`; `https://127.0.0.1:8443` |
| Node 1 | `MobileNode1` | `hc-node1` | `172.30.40.11/24` | `ssh -p 2223` |
| Node 2 | `MobileNode2` | `hc-node2` | `172.30.40.12/24` | `ssh -p 2234` |

Node 2 currently uses host port **2234**, not the earlier planned 2224. Keep 2234 or change the rule and every reference together.

### Adapter state

| VM | Adapter 1 | Adapter type | Cable |
|---|---|---|---|
| `Server` | NAT Network `hc-natnet` | `82540EM` | Connected |
| `MobileNode1` | NAT Network `hc-natnet` | `virtio` | Connected |
| `MobileNode2` | NAT Network `hc-natnet` | `82540EM` | Connected |

No host-only or bridged NIC is required.

### Port forwards

| Rule | Host | Guest | Purpose |
|---|---|---|---|
| `ssh-server` | `127.0.0.1:2222` | `172.30.40.10:22` | Server SSH |
| `http-server` | `127.0.0.1:8080` | `172.30.40.10:80` | Dashboard HTTP |
| `https-server` | `127.0.0.1:8443` | `172.30.40.10:443` | Dashboard HTTPS |
| `ssh-node1` | `127.0.0.1:2223` | `172.30.40.11:22` | Node 1 SSH |
| `ssh-node2` | `127.0.0.1:2234` | `172.30.40.12:22` | Node 2 SSH |

## Address plan

| Network | Status | Subnet | Addresses |
|---|---|---|---|
| `hc-natnet` | **Active** | `172.30.40.0/24` | Gateway `.1`; Server `.10`; Node 1 `.11`; Node 2 `.12`; static |
| Physical LAN | Not used in Phase 0 | TBD | Deferred to Phase 13 |
| `hc-mgmt` | Optional, not configured | `192.168.56.0/24` | Only if direct Mac-to-VM addressing is needed |
| `hc-node-net` | Optional experiment, not configured | `172.31.40.0/24` | Only for a bridged/internal experiment; it would replace `hc-natnet` |
| Per-VM NAT | Not used | `10.0.2.0/24` per NAT instance | Superseded by `hc-natnet` |

Rules:

- Do not reuse `172.30.40.0/24` for another VirtualBox network or VPN.
- The DHCP server is enabled on `hc-natnet`, but the VMs are static. Disable DHCP once no VM uses it, or keep `.10–.12` outside the lease pool.
- Do not use bridged mode on macOS 27 + Wi-Fi for this phase.
- If direct Mac-to-VM addressing is needed, add a host-only network deliberately; do not mix it with the current NAT Network configuration without testing.

## Traffic matrix

| Source | Destination | Works? | Path |
|---|---|---|---|
| Mac | Server SSH | Yes | `ssh -p 2222 hcadmin@127.0.0.1` |
| Mac | Server dashboard | Yes, after Phase 2 | `http://127.0.0.1:8080` |
| Mac | Node SSH | Yes | `ssh -p 2223` or `ssh -p 2234` |
| Server | Node API / node service | Yes | `172.30.40.11` / `172.30.40.12` |
| Node | Server API | Yes | `172.30.40.10` |
| Node | Another node | Yes | `172.30.40.x` |
| Any VM | Internet | Yes | NAT Network gateway `172.30.40.1` |
| Mac | Direct `172.30.40.x` ping | **No** | Expected with NAT Network; use forwarded ports |
| LAN device | Server dashboard | **No** | Phase 13 correction |
| Internet | Any VM | **No** | No public port forwards |

## Security notes

- Keep every NAT Network forward bound to `127.0.0.1`. Do not bind to `0.0.0.0`.
- Do not enable IP forwarding or NAT on the primary in Phase 0.
- Enable UFW on the primary in Phase 1. Allow SSH and dashboard ports from `172.30.40.0/24`; forwarded traffic arrives through the NAT Network gateway.
- Do not treat the NAT Network as a security boundary for untrusted users.
- No node service should be exposed directly to the public internet.

## Validation results

| Test | Expected | Result | Evidence |
|---|---|---|---|
| `hc-natnet` exists and is enabled | Yes | Pass | `VBoxManage list --long natnets` |
| Subnet `172.30.40.0/24`, gateway `.1` | Yes | Pass | NAT Network listing |
| IPv6 disabled | Yes | Pass | NAT Network listing |
| All three VMs on `hc-natnet` | Yes | Pass | `showvminfo --machinereadable` |
| Static addresses `.10`, `.11`, `.12` | Yes | Pass | `ip -br a` on each VM |
| Default route via `.1` | Yes | Pass | `ip -4 route` |
| Internet and DNS | Yes | Pass | `ping 1.1.1.1`, `getent hosts ubuntu.com` |
| Server ↔ Node 1 | Yes | Pass | `ping` |
| Server ↔ Node 2 | Yes | Pass | `ping` |
| Node 1 ↔ Node 2 | Yes | Pass | `ping` |
| SSH between VMs | Yes | Pass | `/dev/tcp` checks |
| Mac → Server SSH | Yes | Pass | `ssh -p 2222` |
| Mac → Node 1 SSH | Yes | Pass | `ssh -p 2223` |
| Mac → Node 2 SSH | Yes | Pass | `ssh -p 2234` |
| Mac → Server HTTP/HTTPS forwards | Present | Pass, service pending Phase 2 | Port-forward rules; no web listener yet |
| Direct Mac → `172.30.40.10` ping | No | Pass, expected failure | NAT Network isolation |
| Reboot persistence | Yes | Pass | Static addresses and route re-checked |
| Host-only networking | Not used | N/A | NAT Network baseline |
| Bridged Wi-Fi | Not used | N/A | Deferred to Phase 13 |

Detailed commands and troubleshooting are in `06-network-setup-and-verification.md`.

## Phase 13 correction item

The development baseline is **Mac-only**. Before the real Dell deployment:

- Re-test LAN access with the Dell on the actual home network.
- Confirm DHCP reservation or static addressing for the primary.
- Configure and test the host firewall.
- Verify that no service is exposed to the internet.
- Re-evaluate whether the node transport is USB, network, or a combination, and keep it behind the `StorageNode` abstraction.
