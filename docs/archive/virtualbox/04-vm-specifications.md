# Phase 0 — VM Specifications

**Status:** Accepted with resource caveats.
**Date:** 2026-11-25
**Host:** Apple M5, 16 GB RAM, 512 GB storage, macOS 27, VirtualBox 7.2.x.

## Resource budget

| Resource | Host | Allocated to VMs | Notes |
|---|---:|---:|---|
| RAM | 16 GB | 4 GB primary + 2 GB node1 + 2 GB node2 = 8 GB | Leaves roughly 8 GB for macOS. Probe adds 2 GB if run concurrently. |
| vCPU | Apple M5 | 2 + 2 + 2 = 6 vCPU | CPU overcommit is less risky than RAM overcommit, but builds will be slower. |
| Disk | 512 GB | Approximately 118–140 GB steady state | Depends on snapshots and actual node data usage. Confirm at least 150 GB free before creating disks. |

## VM definitions

| VM | Role | vCPU | RAM | OS disk | Data disk | Network baseline |
|---|---|---:|---:|---:|---:|---|
| `HomeCloud-Primary` | Primary server, later Docker/API/DB/storage services | 2 | 4 GB | 64 GB VDI | Add in Phase 4 | NAT Network `hc-natnet` (static) |
| `hc-probe` | Disposable Phase 0 validation VM | 2 | 2 GB | 16 GB VDI | None | Varies per test; delete afterwards |
| `HomeCloud-Node1` | Simulated storage node 1 (Phase 6) | 2 | 2 GB | 16 GB VDI | 2–3 GB VDI | NAT Network `hc-natnet` (static) |
| `HomeCloud-Node2` | Simulated storage node 2 (Phase 6) | 2 | 2 GB | 16 GB VDI | 2–3 GB VDI | NAT Network `hc-natnet` (static) |

**Current as-built note:** VirtualBox currently contains `Server`, `MobileNode1`, and `MobileNode2` instead of the planned names above. All three already use NAT Network `hc-natnet` with static addresses. The two nodes currently have **1 vCPU each**, not the approved 2 vCPU; raise them to 2 before Phase 6 if node build or replication performance requires it.

## VirtualBox settings

| Setting | Value |
|---|---|
| Platform architecture | ARM64 (`--platform-architecture=arm`) |
| Firmware | EFI |
| Graphics controller | VMSVGA |
| 3D acceleration | Disabled |
| Storage controller | SATA/AHCI |
| Disk format | VDI, dynamically allocated |
| Network adapter | virtio-net preferred; `82540EM` is the current fallback on `Server` and `MobileNode2` |
| Audio | Disabled |
| USB | Disabled initially |
| Shared folders | Disabled |
| Clipboard / drag-and-drop | Disabled |
| Start mode | GUI console for install; headless plus SSH afterwards |

## Disk budget

| Item | Approximate size |
|---|---:|
| Primary OS disk | 64 GB |
| Probe OS disk | 16 GB |
| Node 1 OS disk | 16 GB |
| Node 2 OS disk | 16 GB |
| Node 1 data disk | 2–3 GB |
| Node 2 data disk | 2–3 GB |
| Ubuntu ISO | ~2.9 GB |
| Snapshots and growth headroom | 15–30 GB |
| **Total planning estimate** | **~135–150 GB** |

Require at least **150 GB free** before creating the full set. Dynamic VDI files grow as data is written; they do not reserve the full maximum immediately. Snapshots can grow substantially and are not backups.

## Concurrency guidance

- **Normal development:** primary + one node. This uses 6 GB of VM RAM.
- **Replication and failure tests:** primary + both nodes. This uses 8 GB of VM RAM and leaves limited macOS headroom.
- **Probe VM:** power it off before the primary install or any memory-intensive work.
- **Builds:** stop one node before running a large Next.js production build.
- **Swap:** add 2–4 GB of guest swap as a safety net, but do not rely on it for PostgreSQL or SeaweedFS performance.

## Node data caveat

The node data disks are **2–3 GB per node**, as selected. This is sufficient for protocol, transfer, replication and failure-recovery tests, but it is not representative of the phones' capacity:

- Capacity reporting will show roughly 2–3 GB per node, not ~120 GB.
- Large-file replication tests are constrained.
- The node agent should later support a **configurable reported capacity/quota** independent of the virtual disk size. This also reflects the real phones, where advertised storage is not fully available to the cloud.
- If realistic capacity tests are needed before Phase 6, increase the node data disks to 8–16 GB, or use 120 GB sparse VDIs with low actual usage. Confirm free space first.

## Planned resource changes

| Trigger | Change | Reason |
|---|---|---|
| Phase 2 stack becomes unstable | Raise primary RAM to 6 GB | Next.js, FastAPI, PostgreSQL, Redis and Caddy in 4 GB is tight. |
| Phase 4 SeaweedFS | Raise primary RAM to 6–8 GB | SeaweedFS volume/master/filer processes and metadata need headroom. |
| Slow builds | Raise primary vCPU to 4 | CPU can be increased independently of RAM. |
| Node tests need more capacity | Increase node data disks to 8–16 GB or sparse 120 GB | Capacity and replication realism. |

RAM and vCPU can be changed while the VM is powered off. No reinstall is required. Record every change in the validation document.

## Naming and placement

| Item | Value |
|---|---|
| VirtualBox group | `/HomeCloud` |
| VM base folder | `~/VirtualBox VMs/HomeCloud` (candidate; confirm existing preference) |
| Primary VM name (planned) | `HomeCloud-Primary` |
| Primary VM name (current) | `Server` |
| Primary hostname | `hc-primary` |
| Node VM names (planned) | `HomeCloud-Node1`, `HomeCloud-Node2` |
| Node VM names (current) | `MobileNode1`, `MobileNode2` |
| Node hostnames | `hc-node1`, `hc-node2` |
| Probe VM name | `hc-probe` |
| ISO folder | `~/Downloads/homecloud-isos` (outside the repository) |

MAC addresses: let VirtualBox generate them initially and record the values. Set custom MACs only when cloning or when a DHCP reservation requires a stable address.

## Storage safety

- Do not store VM disks or ISOs in the Git repository.
- Do not use the Dell's external 1 TB HDD for Mac VM storage.
- Do not back up running VM disks with Time Machine. Exclude the VM folder or pause backups during tests.
- Snapshots are for rollback convenience, not backup.
