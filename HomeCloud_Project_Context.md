# HomeCloud — Project Context & Development Blueprint

> **Purpose:** This document is the source-of-context handoff for a CLI coding agent. Use it to understand the project goals, architecture, constraints, decisions, development environment, and roadmap before beginning implementation.
>
> **Status (2026-12-22):** **Initial working prototype complete in the Multipass rehearsal** (Section 12). Phases 0–7 are done; Phases 8–9 are partly done. Backend, worker, node agent and dashboard are deployed on `hc-primary` with two simulated nodes. They were reviewed independently, and the review findings were fixed and re-verified (three review rounds; backend 198 + 4 tests, node agent 58, end-to-end 51 checks; see `docs/operations/review-log.md`). Next: Restic backups and monitoring (Phases 8–9), then the Dell (Phases 10 and 13, `docs/operations/dell-deployment.md`) and the phones (Phase 12). The Dell, the phones and the external HDD have still not been touched.

---

## 1. Project Vision

Build a self-hosted, personal home-cloud and distributed storage/compute platform, accessible to devices on the home Wi-Fi network through a web dashboard.

The project should be engineered by the owner—not just assembled as a collection of unrelated services. The custom software should provide a unified interface and management layer over the server, attached storage, and storage nodes.

Long-term goals:

- Access and manage files from a browser on devices connected to the home network.
- Upload, download, browse, preview, rename, move and delete files (subject to authorization).
- Preserve and integrate an existing external HDD without destructive changes.
- Use the Dell laptop's internal SSD for the OS, application infrastructure, database, cache and appropriate fast storage.
- Use two phones as **dedicated, minimal storage appliances** attached to the Dell. The owner's goal is a lean node with no consumer bloatware, whose only job is to store data for the Dell. Running Ubuntu Touch was the original idea; the per-device strategy is in ADR-0003.
- Support additional storage nodes later without redesigning the core system.
- Provide node health, capacity, connectivity, monitoring, file integrity and backup/recovery visibility.
- Eventually experiment with replication, distributed jobs, Kubernetes and additional home services.
- Initially keep the system accessible only on the local network. Remote access is a later, separate decision.

This is more than a NAS. It is a small, extensible home infrastructure platform with a custom control plane and storage-node abstraction.

---

## 2. Hardware Available

### Primary server (planned real deployment)

**Dell laptop**
- 16 GB RAM
- 512 GB internal storage (SSD assumed; verify)
- Ubuntu Server planned
- Central server/control plane and application host
- Will run 24/7 on mains power: set a battery charge limit in the BIOS if one is available, to avoid battery swelling.

### Existing bulk storage

**External HDD**
- Capacity: 1 TB
- Already contains files and data.
- **Do not format, repartition, wipe, reorganize, or automatically migrate existing contents.**
- Integrate non-destructively, after inspecting filesystem, mount state, permissions, and existing directory structure.
- Initial integration may be through a controlled backend adapter for browsing/serving existing files. It is not automatically to be treated as a new SeaweedFS volume.

### Storage-node phones (planned real deployment)

| | Phone 1 | Phone 2 |
|---|---|---|
| Model | Samsung Galaxy M31 (expected SM-M315F; confirm in Settings → About) | vivo V50 (confirm exact model number) |
| SoC | Samsung Exynos 9611 | Qualcomm Snapdragon 7 Gen 3 |
| RAM / storage | 8 GB / 128 GB (owner-reported) | 8 GB / 128 GB (owner-reported) |
| Bootloader | Unlockable (Samsung OEM unlock; permanently trips Knox) | **Not unlockable** by any official or reliable method |
| Ubuntu Touch | Unofficial alpha port only; not on the official device list | **Not possible** |
| Strategy (accepted) | Factory reset → ADB debloat → Termux + node agent; minimal ROM optional later | Factory reset → ADB debloat → Termux + node agent |

Full assessment and sources: `docs/hardware/01-phone-node-compatibility.md`. Decision: `docs/decisions/ADR-0003-phone-node-os-strategy.md`.

General phone-node rules:
- Phones are infrastructure nodes, not ordinary client devices.
- USB connection to the Dell is desired. Both USB tethering (an IP link over USB) and ADB port forwarding give an IP/TCP path, so the node protocol can be network-based (HTTP) on both simulated and real nodes.
- Storage is the primary requirement; compute is optional and must not be forced.
- ~120 GB per phone is an aspiration, not a guaranteed usable allocation.
- Phones will be on charge permanently: enable a charge limit (e.g. Samsung "Protect battery") where available.

### Development / simulation host

**MacBook — Apple Silicon** (command-verified 2026-12-22)
- Apple M5, 16 GB RAM, 512 GB storage (~211 GiB free), macOS 27.2.1.
- **Multipass 1.17.2** with the QEMU driver is the development hypervisor (ADR-0002).
- The retired VirtualBox VMs (`Server`, `MobileNode1`, `MobileNode2`) and NAT network `hc-natnet` were **deleted on 2026-12-23** with owner approval. VirtualBox 7.2.22 is still installed but unused.
- ARM64 Ubuntu guests only.

---

## 3. Agreed Technology Stack (Proposed)

| Layer | Technology | Intended role |
|---|---|---|
| Web frontend | Next.js + TypeScript | Dashboard, file manager, node/admin UI |
| Backend/API | FastAPI (Python) | APIs, orchestration, storage coordination, node registry |
| Database | PostgreSQL | Users, file metadata/index, node state, jobs, policies and audit metadata |
| Object/file storage | SeaweedFS | Managed storage for new files. Its role relative to the phone nodes is an open decision (Section 14, D1). |
| Cache/queue | Redis | Cache, transient state and later task/queue workloads as appropriate |
| Container runtime | Docker | Run application and infrastructure services |
| Initial deployment | Docker Compose | Development and early deployment; Kubernetes is deferred |
| Later orchestration | Kubernetes | Experiment only after the Compose deployment and architecture are stable |
| Development VMs | Multipass (QEMU driver) + cloud-init | Reproducible Ubuntu ARM64 instances on the Mac (ADR-0002) |
| Storage-node OS | Debloated stock Android (+ Termux) on both phones; minimal Linux on the M31 as an optional experiment | Per ADR-0003 (accepted) |
| Node abstraction | `StorageNode` interface/protocol | Hardware- and transport-independent integration |
| Node agent | To be selected (Section 14, D3) | Must run on ARM64 Linux (VMs, a future Linux phone) **and** Android/Termux |
| Node connectivity | USB to the Dell (USB tethering or ADB forwarding) | Behind the `StorageNode` abstraction |
| Reverse proxy | Caddy (candidate) | Unified routing to dashboard/services |
| Monitoring | Prometheus + Grafana (candidate) | Server/node metrics and dashboards, added when useful |
| Backup | Restic (candidate) | Backup/recovery workflows; synchronization is not a substitute for backups |

The stack is proposed, not an instruction to install every component immediately. Keep the initial deployment lean and add infrastructure only when it supports a concrete milestone.

---

## 4. Storage Architecture and Principles

### Storage roles

1. **Dell 512 GB internal SSD**
   - Ubuntu Server OS in real deployment.
   - Container runtime and images.
   - Application code/services.
   - PostgreSQL data (subject to capacity and performance planning).
   - Redis data where appropriate.
   - Cache, thumbnails, temporary processing.
   - Potential fast/hot data.
   - Avoid filling the SSD indiscriminately; reserve space for system operations and updates.

2. **Dell external 1 TB HDD**
   - Existing contents remain intact.
   - Non-destructive integration.
   - Existing files may be indexed and served through a controlled interface after the owner approves the scope and permissions.
   - New cloud data on the HDD should use an explicitly designated directory or mount boundary, if appropriate.
   - Do not automatically ingest, move, rename, delete or reformat existing files.

3. **Phone node 1 (Galaxy M31) and node 2 (vivo V50)**
   - Each contributes an explicitly designated storage area managed by the node agent.
   - Target: use most available storage for node data while reserving OS/system space and avoiding unsafe filling.
   - **Data location (decided):** shared phone storage, `/sdcard/HomeCloud`, so data survives a Termux reinstall. Other apps with storage permission could read it, so **no other apps are installed on node phones** and cloud backup/sync of that folder stays off.
   - Node availability is not guaranteed: Android may kill background processes, and phones reboot for updates. Implement graceful offline behaviour.
   - Replication and backup policies must account for failed and disconnected nodes.
   - Do not assume that a phone's advertised capacity is entirely available to the cloud.

### Storage architecture principles

- Do **not** begin by building a complicated distributed filesystem.
- Use SeaweedFS for new managed storage, after verifying the deployment model and integration.
- Treat existing HDD files as a distinct storage source initially.
- Create a backend storage abstraction so SeaweedFS, the HDD source, and phone nodes can be represented consistently without conflating their underlying mechanisms.
- **Only one layer owns replication.** Either SeaweedFS replicates (phones run SeaweedFS volume servers) or HomeCloud replicates (phones run the HomeCloud node agent). Do not build both. Decide before Phase 4 (Section 14, D1).
- A file's metadata should not imply that every storage target is always online.
- Distinguish:
  - primary location,
  - replicas,
  - backup copies,
  - caches,
  - availability,
  - verification status.
- Synchronization is not backup. Deletion should not automatically propagate to every recovery copy.
- File integrity checks (e.g. checksums) and restoration testing are important planned features.
- Do not implement automatic SSD/HDD tier migration in the initial release. Consider a cache or tier policy only after basic storage and integrity features work.

### Possible metadata fields (to refine during design)

- File/record ID
- Logical filename and path
- Size
- MIME type
- Created/modified timestamps (where available)
- Checksum (e.g. SHA-256)
- Primary storage reference
- Replica references
- Backup/verification status
- Owner/access policy
- Version information (later)

The exact schema is a design task. Avoid premature schema complexity.

---

## 5. `StorageNode` Abstraction

The backend should not directly depend on Android, Ubuntu Touch, SSHFS, SFTP, ADB, or one specific transport. Define a node abstraction and use simulated nodes to develop and test it.

A node abstraction should eventually support capabilities such as:

- Node identity and registration.
- Authentication / trust establishment.
- Health check and heartbeat.
- Reporting available storage, used storage and relevant status.
- A **configurable capacity quota**, independent of the physical disk size.
- Listing or identifying its managed storage area (subject to protocol design).
- File operations: upload/write, download/read, metadata/stat, delete (authorized), and integrity verification as appropriate.
- Graceful offline state and reconnection.
- **Dynamic addressing.** A node registers its current address with the primary. Nothing should depend on fixed node IPs, because USB tethering and Multipass both hand out addresses by DHCP.
- Task dispatch and status reporting only if compute is supported.
- Node capability discovery/versioning.
- Logs and error/status reporting.

### Node agent portability

The same node agent should run on:

- Ubuntu ARM64 (Multipass simulated nodes, and the M31 if a Linux OS is ever adopted).
- Android via Termux (aarch64, Bionic libc), without root.

This rules out designs that assume systemd, a conventional `/etc` layout, or root access on the node. Agent start-up, supervision and wake-locks are adapter concerns, not protocol concerns.

### Security and safety requirements

- Nodes must not be trusted merely because they are on the LAN or attached by USB.
- Node communication should be authenticated; secure transport should be used where feasible.
- Avoid arbitrary shell execution as a general-purpose API.
- File operations must enforce path boundaries and prevent path traversal.
- Destructive operations require explicit authorization and appropriate safeguards.
- Keep credentials and secrets out of source code and version control.
- A node's storage should be confined to its dedicated managed directory.
- Do not expose node services directly to the public internet.
- On Android nodes, the agent should listen only on the USB/loopback interface, not on the phone's Wi-Fi.

### Simulated nodes

Simulate the phones with Multipass Ubuntu ARM64 instances (`hc-node1`, `hc-node2`). Each node's data area is a fixed-size loopback filesystem (default 3 GB), so capacity limits behave realistically. These instances are not exact simulations of Android or USB, but they allow testing of:

- Node registration.
- Storage capacity reporting.
- File transfers.
- Node availability.
- File placement.
- Replication logic.
- Failure/recovery.
- Dashboard representation.
- Node protocol/API.

Later, add Android/Termux adapters for the real phones while keeping core APIs and business logic stable.

---

## 6. Development / Test Environment (Multipass on Apple Silicon)

### Goal

Build and validate the HomeCloud platform in Multipass instances on the MacBook before:

- Installing Ubuntu Server on the Dell.
- Modifying either phone.
- Modifying or integrating the HDD beyond non-destructive inspection.

### Why Multipass (ADR-0002)

- Multipass is purpose-built for Ubuntu and uses ARM64 cloud images. It checks image hashes itself, so there is no manual ISO download or verification.
- Instances are defined by **cloud-init** files committed to the repo, so the environment is reproducible with a few commands.
- The Mac can reach every instance directly by IP. No port forwarding is needed, unlike the VirtualBox NAT Network.
- Multipass has built-in snapshots (`multipass snapshot` / `restore`).
- Oracle does not support VirtualBox 7.2 on macOS 27, and Multipass 1.17 has deprecated its own VirtualBox driver.

### Topology (planned; validate in Phase 0)

```text
                    MacBook (Apple Silicon, macOS 27.2.1)
                    Multipass 1.17.2, QEMU driver
                                 |
               macOS vmnet shared network (default 192.168.64.0/24)
               Mac = gateway (.1); NAT to internet; not reachable from LAN
                                 |
             +-------------------+-------------------+
             |                   |                   |
       hc-primary            hc-node1            hc-node2
       2 vCPU / 4 GB         1 vCPU / 1.5 GB     1 vCPU / 1.5 GB
       64 GB disk            16 GB disk          16 GB disk
                             + 3 GB loop data    + 3 GB loop data
```

- Addresses come from macOS DHCP and are normally stable across restarts, but they are not guaranteed. Record actual addresses after launch, and design the software for dynamic node addresses.
- LAN access (bridging to Wi-Fi `en0`) is deferred to Phase 13, as before. Multipass supports `--network en0`, which can be tried as an optional experiment.
- Details: `docs/environment/03-network-topology.md` and `docs/environment/06-multipass-setup-and-verification.md`.

---

## 7. Application Design: Planned Components

### Dashboard (Next.js)

Planned sections/features:

- Overview: server/node health, storage totals, availability, service status and recent activity.
- File manager: browse, upload, download, preview, rename, move, delete and search.
- Storage: display storage resources, capacity, usage, status and placement.
- Node manager: node identity, status, capacity, connectivity, capabilities and errors.
- Backup center: backup runs, verification, restore points and status (as features are implemented).
- Monitoring: metrics and service health.
- Service/admin management (only as needed).
- Security/audit views (later).

The UI should be responsive and usable from phones and desktop browsers.

### FastAPI backend

Planned responsibilities:

- Authentication and authorization.
- API contracts.
- File metadata operations.
- Storage adapters.
- Node registry and lifecycle state.
- Storage capacity/capability information.
- File placement and replication coordination (incremental).
- Job/task management (later).
- Audit logging for sensitive/destructive actions.
- Health endpoints and observability integration.

### PostgreSQL

Use PostgreSQL for structured metadata and operational state, not as the binary-file store.

Potential data domains:

- Users / identities / sessions (depending on auth design).
- File metadata and logical paths.
- Storage resources and locations.
- Nodes and node capabilities.
- Replicas and verification state.
- Jobs/tasks (later).
- Audit events.
- Policies (later).

### Redis

Use Redis only where it adds value, such as:

- Cache.
- Transient state.
- Rate-limiting support.
- Job queues or coordination when introduced.

Do not make Redis a source of truth for persistent metadata.

### SeaweedFS

Evaluate and deploy for new managed cloud data. Understand its components, volume placement, metadata, replication, persistence, health, and backup requirements before production use. Avoid treating SeaweedFS as automatically covering the existing HDD's data or as a backup solution. Resolve D1 (Section 14) before Phase 4.

---

## 8. Security, Reliability and Operational Requirements

Plan for these from the beginning; implement incrementally:

- Authentication and authorization (basic login from Phase 3; reviewed in Phase 11).
- Password/session handling and secure defaults.
- Input validation.
- Path traversal protection.
- API rate limiting where appropriate.
- Secrets management (environment files outside Git initially, stronger practices later).
- Firewall configuration. **Docker-published ports bypass UFW**: publish only through the reverse proxy, or bind container ports to `127.0.0.1`.
- LAN-only initial access.
- No internet exposure/port-forwarding by default.
- Node authentication.
- Audit logs for sensitive operations.
- File integrity checks.
- Backup/restore strategy (Restic, from Phase 8).
- Graceful handling of node disconnects.
- Database backups.
- Container restart/health checks.
- Server updates.
- Storage health checks.
- Restore testing.
- Power/thermal considerations for the always-on laptop and phones (charge limits, ventilation).
- Phone security updates. The M31 no longer receives major Android updates. Keep the phones off the internet where possible and reachable only from the Dell.

---

## 9. Roadmap

Do not implement every service/feature at once. Each phase should have a working, testable outcome.

### Phase 0 — Environment and architecture validation ✅ *(2026-12-22)*
- ✅ Host inventory (Mac, macOS, hypervisors) — `docs/environment/01-host-inventory.md`.
- ✅ VirtualBox NAT Network baseline built and validated (2026-11-25); retired in favour of Multipass (ADR-0002).
- ✅ Phone-node feasibility research — `docs/hardware/01-phone-node-compatibility.md`.
- ✅ Phone OS strategy decided (ADR-0003). ⏳ Exact phone model numbers from the owner.
- ✅ Multipass probe validated (subnet `192.168.252.0/24`).
- ✅ `hc-primary`, `hc-node1`, `hc-node2` launched from cloud-init; network, SSH, restart persistence validated.
- ✅ `phase0-baseline` snapshots taken; restore tested.
- ✅ Addresses recorded (`docs/environment/03-network-topology.md`).
- Checklist: `docs/environment/05-phase-0-validation.md`.

### Phase 1 — Primary server baseline ✅
- SSH hardening (key-only for `hcadmin`).
- UFW (cloud-init enables a baseline; review it).
- Unattended security updates.
- Docker Engine and the Compose plugin; confirm Docker's interaction with UFW.
- Snapshot `phase1-baseline`.

### Phase 2 — Minimal application skeleton ✅
- Next.js/TypeScript frontend.
- FastAPI backend.
- Health endpoints.
- Local development workflow (where code lives and how it gets into the VM).
- API documentation.
- Compose deployment.
- Basic dashboard reachable from the Mac.

### Phase 3 — Database and basic authentication ✅ *(DB backups: `deploy/scripts/backup-db.sh`)*
- PostgreSQL integration.
- Initial migrations and schema.
- **Basic authentication** (single owner account and sessions) before any file upload exists. Decide D4 first.
- Metadata/API tests.
- Database backup plan.

### Phase 4 — Storage integration ✅
- ✅ D1 resolved → ADR-0004.
- SeaweedFS evaluation and deployment.
- Storage adapter and API.
- Upload/download.
- File metadata and integrity.
- Persistence and restart tests.

### Phase 5 — `StorageNode` contract ✅
- ✅ D3 resolved → ADR-0005 (stdlib Python agent).
- Define node interface, protocol, identity and capabilities.
- Implement the simulated node adapter.
- Registration (including dynamic address), heartbeat, capacity quota and status.
- Node storage boundaries.
- Authentication and safe file operations.

### Phase 6 — Simulated multi-node testing ✅
- Launch/attach `hc-node1` and `hc-node2`.
- Integrate both with the primary.
- Upload/download to node storage.
- Offline-node behaviour (`multipass stop hc-node2`).
- Node recovery.
- Capacity tracking against the 3 GB loop filesystems.

### Phase 7 — File management dashboard ✅
- Browse files and storage resources.
- Upload/download.
- Basic file operations.
- Node/storage status.
- Error handling.

### Phase 8 — Replication, resilience and backup ◐ *(replication, verification, repair, deletion safety done; Restic not yet)*
- Explicit replication policy (in the layer chosen by D1).
- Replication to nodes.
- Integrity verification.
- Failure simulation.
- Recovery and restore.
- Deletion safety.
- No implicit destructive sync.
- Restic backups of PostgreSQL and managed data, plus a restore test.

### Phase 9 — Monitoring and operational UX ◐ *(node health/capacity in dashboard; no metrics/alerts yet)*
- Metrics.
- Logs.
- Node health.
- Storage utilization.
- Alerts.
- Dashboard visualization.

### Phase 10 — HDD integration planning
- Inspect actual HDD filesystem, mounts, data and permissions on Dell.
- Plan non-destructive integration.
- Preserve current data.
- Implement controlled browsing/access.
- Do not format or migrate existing contents.

### Phase 11 — Security hardening
- Authentication/authorization review.
- Node trust and communication.
- Firewall.
- Audit logs.
- Secrets.
- Vulnerability and threat review.
- Recovery tests.

### Phase 12 — Phone node integration
- Follow ADR-0003 as accepted.
- Back up personal data on both phones first.
- Factory-reset both phones (owner decision). A reset brings back vendor apps, so then debloat via ADB (reversible, no unlock).
- Install nothing on the phones except the node stack.
- Install Termux (from F-Droid or GitHub, not the Play Store build), the node agent, Termux:Boot, and set battery-optimisation exemptions.
- Validate USB transport (USB tethering or ADB forwarding) from the Dell.
- Build the Android node adapter.
- Integrate one phone first, then the second.

### Phase 13 — Real deployment
- Install Ubuntu Server on Dell.
- Reproduce tested deployment.
- Integrate HDD non-destructively.
- Configure LAN access (first LAN validation; Phase 0–12 environments are Mac-only).
- Deploy and verify.
- Bring in phone nodes only after primary is stable.

### Phase 14 — Kubernetes
- Evaluate migration/deployment with Kubernetes only after the Compose architecture works.
- Kubernetes is not a prerequisite for the initial project.
- Do not add Kubernetes merely for complexity or resume appeal; use it to learn and solve a specific orchestration requirement.

### Future extensions
- More storage nodes.
- Distributed compute/job scheduling.
- Storage policies and tiering/caching.
- Local media services.
- Local AI workloads.
- Remote access through a secure solution, only after LAN operation is stable.
- Additional home services as separate, optional modules.
- A Linux OS on the M31 (unofficial Ubuntu Touch, or a postmarketOS port) as a learning experiment.

---

## 10. Development Rules for the CLI Agent

1. **Read this document fully before taking action.**
2. Check the status line at the top and `docs/environment/05-phase-0-validation.md` for what exists. Do not assume anything beyond what those record. Verify with commands.
3. Do not flash, unlock or debloat phones, install on the Dell, repartition/format disks, or modify the existing HDD without explicit owner authorization.
4. The Mac's Multipass environment is the implementation/test environment.
5. The VirtualBox environment was deleted (2026-12-23). Do not run other hypervisors' VMs and Multipass instances at the same time.
6. Use ARM64 Ubuntu images only.
7. Prefer Docker Compose initially; Kubernetes is deferred.
8. Keep node/storage interfaces hardware- and transport-independent. The node agent must remain runnable in Termux.
9. Develop simulated storage nodes before real phone integration.
10. The existing HDD contains data. Preserve it.
11. Treat the phone storage target of ~120 GB per phone as an aspiration subject to actual available space.
12. Do not assume a phone can run a conventional Linux server environment. See ADR-0003.
13. Keep secrets out of Git, including SSH private keys and rendered cloud-init files.
14. Implement security boundaries and path validation, especially around file operations and node access.
15. Build in small phases. Before each phase, state the objective, files/services to be changed, commands, expected result and rollback/safety considerations.
16. Do not silently perform destructive operations. Explain and obtain confirmation before any destructive action.
17. Avoid unnecessary services and premature complexity. Keep the design extensible but the first working system minimal.
18. Document architecture, decisions (as ADRs), configuration, test results and outstanding issues as development progresses. Keep this document's status line current.

---

## 11. Immediate Next Steps

1. Owner provides the exact phone model numbers (Settings → About phone); record them in `docs/hardware/01-phone-node-compatibility.md`.
2. Run the Multipass probe test (`docs/environment/06-multipass-setup-and-verification.md`, step 1).
3. Render cloud-init and launch `hc-primary`; then launch `hc-node1` and `hc-node2`.
4. Complete the Phase 0 checklist and take `phase0-baseline` snapshots.
5. ~~Delete the retired VirtualBox VMs~~ Done 2026-12-23.

**Do not begin by flashing or debloating the phones or modifying the real Dell/HDD.**

---

## 12. Definition of the Initial Working Prototype

The first meaningful prototype is complete when:

- The `hc-primary` Multipass instance runs on the Mac.
- The Mac can reach the HomeCloud dashboard.
- Next.js and FastAPI are running.
- PostgreSQL persists metadata.
- Login is required to access files.
- SeaweedFS is deployed and its storage behaviour is understood.
- At least two simulated nodes can register with the primary.
- Node health and capacity are visible.
- A file can be stored and retrieved through the system.
- The system can handle a simulated node going offline without crashing.
- The architecture and operational instructions are documented.

The project owner can then move toward actual Dell deployment and phone-node integration with a tested software foundation.

---

## 13. Decision Log

| ADR | Title | Status |
|---|---|---|
| [ADR-0001](docs/decisions/ADR-0001-development-network-topology.md) | VirtualBox development network topology (NAT Network) | Superseded by ADR-0002 |
| [ADR-0002](docs/decisions/ADR-0002-multipass-development-environment.md) | Move the development environment to Multipass | Accepted |
| [ADR-0003](docs/decisions/ADR-0003-phone-node-os-strategy.md) | Phone node OS strategy (Galaxy M31, vivo V50) | Accepted (model numbers pending) |
| [ADR-0004](docs/decisions/ADR-0004-storage-roles-and-replication.md) | Storage roles and replication ownership | Accepted |
| [ADR-0005](docs/decisions/ADR-0005-prototype-application-architecture.md) | Prototype application architecture (services, auth, node agent) | Accepted |

---

## 14. Open Decisions

| ID | Decision | Needed before | Notes |
|---|---|---|---|
| D1 | ~~SeaweedFS vs. `StorageNode` responsibilities~~ **Decided: ADR-0004.** Option (a): phones run SeaweedFS volume servers and SeaweedFS replicates. Option (b): SeaweedFS stays on the Dell and HomeCloud's node agent and replication manage the phones. | Phase 4 | Only one layer may own replication. Option (a) is harder on Android/Termux; option (b) means writing replication yourself. |
| D2 | ~~Phone OS strategy~~ | — | **Decided 2026-12-22** (ADR-0003): debloated stock Android + Termux; shared storage; factory reset first. |
| D3 | ~~Node agent language/runtime~~ **Decided: ADR-0005 (stdlib Python).** | Phase 5 | Must run on Ubuntu ARM64 and in Termux. Python (available in Termux) or Go (a single static binary) are natural candidates. |
| D4 | ~~Authentication model~~ **Decided: ADR-0005 (local accounts, server-side sessions).** | Phase 3 | Start with a single local owner account. |
