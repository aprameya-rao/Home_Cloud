# ADR-0001 — Development Network Topology

- **Status:** **Superseded by [ADR-0002](ADR-0002-multipass-development-environment.md)** (2026-12-22). This was accepted, implemented and validated on 2026-11-25.
- **Date:** 2026-11-25
- **Updated:** 2026-12-22
- **Deciders:** Project owner and development agent
- **Related:** the documents referenced below are now in `docs/archive/virtualbox/`

> **Superseded.** The development environment moved from VirtualBox to Multipass. This ADR is kept as the record of why bridged networking was rejected on macOS 27 + Wi-Fi, which still applies, and of the validated NAT Network baseline. File paths below refer to `docs/archive/virtualbox/`.

## Context

The HomeCloud development environment runs on an Apple M5 MacBook with 16 GB RAM, 512 GB storage, macOS 27, VirtualBox 7.2.x and Wi-Fi-only connectivity. The eventual primary server is a Dell laptop on the home LAN, and the eventual storage nodes are Ubuntu Touch phones connected by USB. The development environment must approximate the primary/node relationship without pretending that VM networking is a faithful USB simulation.

The owner prefers a bridged primary VM so the dashboard is reachable from the LAN. However:

- Oracle VirtualBox 7.2 documents macOS 13–26 as supported host versions; macOS 27 is not listed.
- VirtualBox issue #941 reports bridged `vmnet_start_interface` timeouts on macOS 27.x.
- Bridged Wi-Fi rewrites the guest source MAC to the host Wi-Fi MAC, which can break DHCP reservations and cause address conflicts.
- The owner accepts Mac-only access during development, provided the limitation is recorded for the real deployment.

The initial provisional decision selected NAT + host-only. That was not implemented: NAT Network was configured instead, and the required VM-to-VM, internet, SSH, and Mac-access tests passed. This ADR records the as-built decision.

## Decision drivers

1. Stable Mac access to the primary is required for daily development.
2. Node-to-primary and node-to-node connectivity are required for Phase 5–6 tests.
3. The environment must not depend on a network mode that is known to be unreliable on macOS 27 + Wi-Fi.
4. The final deployment must still validate real LAN access and firewall behaviour.
5. The `StorageNode` transport must remain independent of the VM network design.
6. The implemented topology must be reproducible from documented commands.

## Options considered

### Option A — NAT Network (selected)

All VMs share a VirtualBox NAT Network; the Mac reaches services through loopback port forwards.

**Advantages:** Avoids bridged and host-only `vmnet`; provides VM-to-VM connectivity and internet access; stable static addressing; simple to reproduce; Mac access works through loopback forwards.

**Disadvantages:** The Mac cannot directly address `172.30.40.x`; every service needs a forward; no LAN visibility; least faithful to the final topology.

### Option B — NAT + host-only (not selected)

Primary and nodes use NAT for internet access and a host-only network for management and node traffic.

**Advantages:** Direct Mac-to-VM addressing; convenient dashboard and SSH access; VM-to-VM connectivity.

**Disadvantages:** Host-only networking also uses `vmnet` and may be affected by macOS 27 issues. It was not needed once NAT Network passed validation.

### Option C — Bridged + internal (not selected)

Primary bridged to Wi-Fi; nodes on an internal network.

**Advantages:** Closest to the final LAN deployment; dashboard reachable from LAN devices if it works.

**Disadvantages:** High risk on macOS 27 and Wi-Fi; MAC rewriting/DHCP problems; may fail entirely. Not suitable as the baseline.

## Decision

Adopt **Option A (NAT Network)** as the Phase 0 baseline.

- All three VMs use a single Adapter 1 attached to NAT Network `hc-natnet`.
- `hc-natnet` uses `172.30.40.0/24`, gateway `172.30.40.1`, IPv6 disabled.
- The VMs use static addresses: Server `.10`, Node 1 `.11`, Node 2 `.12`.
- The NAT Network DHCP server remains enabled, but the VMs are static. Disable DHCP once no VM uses it, or keep the static addresses outside the lease pool.
- The Mac reaches services through loopback forwards:
  - `127.0.0.1:2222` → Server `:22`
  - `127.0.0.1:8080` → Server `:80`
  - `127.0.0.1:8443` → Server `:443`
  - `127.0.0.1:2223` → Node 1 `:22`
  - `127.0.0.1:2234` → Node 2 `:22`
- Host-only networking is not configured.
- Bridged mode remains rejected for Phase 0.
- LAN access is explicitly deferred to Phase 13 and recorded as a correction item.

## Consequences

### Positive

- Development can proceed without depending on a known-broken bridged path.
- VM-to-VM connectivity, internet access, and Mac access are available immediately.
- The topology is reproducible from `06-network-setup-and-verification.md`.
- The design keeps the `StorageNode` abstraction independent of the transport.
- The LAN limitation is explicit rather than discovered late.

### Negative

- The Mac cannot directly ping or SSH to `172.30.40.x`; it must use forwarded ports.
- Every new Mac-accessible service needs a forward rule.
- The development environment does not prove LAN reachability.
- The final Dell deployment must re-test addressing, firewall and exposure.

### Risks

- macOS 27 remains outside Oracle's supported host list. A future VirtualBox release may be required for full stability.
- NAT Network forwarding rules are host-local; they must not be exposed to the LAN or internet.
- The 16 GB Mac has limited headroom when all VMs run.
- Node 2 currently uses host port 2234; documentation and scripts must not assume 2224.

## Revisit triggers

Revisit this ADR when:

1. Direct Mac-to-VM IP addressing becomes important enough to add a host-only network.
2. A wired Ethernet adapter becomes available for the Mac.
3. Oracle documents macOS 27 support or VirtualBox issue #941 is fixed.
4. The environment needs LAN access before Phase 13.
5. The real Dell deployment begins (Phase 13), where LAN access and firewall behaviour must be validated.
6. The node transport is finalized; VM networking must not constrain the `StorageNode` design.

## References

- `HomeCloud_Project_Context.md`, Sections 4–6 and 13 (Decision Log).
- Oracle VirtualBox 7.2 manual: installation, networking and known limitations.
- VirtualBox issue #941: bridged network failure on macOS 27.x.
- `03-network-topology.md` for the as-built topology and traffic matrix.
- `06-network-setup-and-verification.md` for the repeatable setup and verification commands.
