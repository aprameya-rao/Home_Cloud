# Phase 0 — Development Network Topology (Multipass)

**Status:** Built and validated 2026-12-22 (`05-phase-0-validation.md`, sections B–E).
**Date:** 2026-12-22
**Decision:** ADR-0002. The previous VirtualBox NAT Network topology is archived in `docs/archive/virtualbox/03-network-topology.md`.

## Topology

```text
MacBook (macOS 27.2.1)
  bridge100 = vmnet shared gateway (default 192.168.64.1)
  |
  |  Mac reaches every instance directly by IP (no port forwards)
  |
Multipass default network  (macOS vmnet "shared" mode; default 192.168.64.0/24)
DHCP: macOS bootpd        NAT to the internet via the Mac
  |
  +-- hc-primary   192.168.64.x   (record actual)
  +-- hc-node1     192.168.64.y   (record actual)
  +-- hc-node2     192.168.64.z   (record actual)
```

The `192.168.64.0/24` subnet is the macOS default. Confirm the actual subnet with the probe instance before rendering cloud-init, because the UFW rules depend on it.

## Properties

- Instances reach each other directly.
- Instances reach the internet through NAT on the Mac.
- The Mac reaches every instance directly, so the dashboard is at `http://<hc-primary-ip>`.
- **No LAN device can reach the instances** (the vmnet shared network is NAT'd). LAN access is deferred to Phase 13.
- Addresses come from DHCP. macOS keeps leases per MAC address (`/var/db/dhcpd_leases`), so they are normally stable across restarts, but this is not guaranteed.

## Addressing policy

- Record the actual addresses in the table below after launch.
- **Application code and node config must not hard-code node IPs.** Nodes register their current address with the primary, as real phones on USB tethering will.
- Nodes need to find the primary. Use the `HC_PRIMARY_URL` setting in node config. `avahi-daemon` + `libnss-mdns` are installed by cloud-init, so `hc-primary.local` can be tested as a convenience.
- Static addressing is **not** used. If a stable primary address becomes essential, revisit with a DHCP reservation in `/etc/bootptab` or a Multipass manual-mode extra network.

## As-built address table

| Instance | Address | MAC | Verified |
|---|---|---|---|
| `hc-primary` | `192.168.252.8` | `52:54:00:01:fa:0d` | 2026-12-22, stable across restart |
| `hc-node1` | `192.168.252.9` | — | 2026-12-22, stable across restart |
| `hc-node2` | `192.168.252.10` | — | 2026-12-22, stable across restart |
| Mac (`bridge100`) | `192.168.252.1` | — | 2026-12-22 |

**Actual subnet on this Mac: `192.168.252.0/24`** (not the `192.168.64.0/24` default). `HC_VM_SUBNET` is set accordingly. mDNS works: `hc-primary.local` resolves from the nodes, and the node agents use `http://hc-primary.local`.

## Traffic matrix (expected)

| Source | Destination | Works? | Path |
|---|---|---|---|
| Mac | Instance SSH | Yes | `ssh hcadmin@<ip>` or `multipass shell` |
| Mac | Dashboard | Yes, after Phase 2 | `http://<hc-primary-ip>` |
| Primary | Node agent | Yes | `<node-ip>:<agent-port>` |
| Node | Primary API | Yes | `<hc-primary-ip>` / `hc-primary.local` |
| Node | Node | Yes | Direct |
| Instance | Internet | Yes | NAT via Mac |
| LAN device | Any instance | **No** | Phase 13 |
| Internet | Any instance | **No** | No inbound path |

## Firewall (UFW, set by cloud-init)

| Instance | Default inbound | Allowed from the instance subnet |
|---|---|---|
| `hc-primary` | deny | 22/tcp, 80/tcp, 443/tcp |
| `hc-node1/2` | deny | 22/tcp, node agent port (default 8700/tcp, provisional) |

Multipass itself connects over SSH from the Mac's gateway address, which is inside the subnet. That is why the subnet must be correct before UFW is enabled. A wrong value locks out `multipass shell`.

**Docker caveat (Phase 1+):** ports published by Docker bypass UFW. Publish only through the reverse proxy, or bind to `127.0.0.1`.

## Optional: LAN bridging experiment

Not part of the baseline. To test later:

```bash
multipass launch 26.04 --name hc-bridge-test --network en0
```

Bridging over Wi-Fi may fail or rewrite MAC addresses, as recorded in ADR-0001. Use a disposable instance.

## Phase 13 correction item

The development network is **Mac-only**. On the real Dell: validate LAN access, DHCP reservation or a static address, the firewall, and the absence of internet exposure. Re-evaluate the USB transport to the phones (ADR-0003).
