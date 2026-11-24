# HomeCloud — Project Context & Development Blueprint

> **Purpose:** This document is the source-of-context handoff for a CLI coding agent. Use it to understand the project goals, architecture, constraints, decisions, planned development environment, and intended roadmap before beginning implementation.
>
> **Status:** Planning / pre-development. The project owner has not yet authorized or started setup/implementation steps. This document is intended to transfer context to an agent that will begin development when instructed.

---

## 1. Project Vision

Build a self-hosted, personal home-cloud and distributed storage/compute platform, accessible to devices on the home Wi-Fi network through a web dashboard.

The project should be engineered by the owner—not just assembled as a collection of unrelated services. The custom software should provide a unified interface and management layer over the server, attached storage, and future storage nodes.

Long-term goals:

- Access and manage files from a browser on devices connected to the home network.
- Upload, download, browse, preview, rename, move and delete files (subject to authorization).
- Preserve and integrate an existing external HDD without destructive changes.
- Use the Dell laptop's internal SSD for the OS, application infrastructure, database, cache and appropriate fast storage.
- Use two Android phones, eventually running **Ubuntu Touch instead of Android**, as attached secondary storage nodes, with possible compute contributions if feasible.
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

### Existing bulk storage

**External HDD**
- Capacity: 1 TB
- Already contains files and data.
- **Do not format, repartition, wipe, reorganize, or automatically migrate existing contents.**
- Integrate non-destructively, after inspecting filesystem, mount state, permissions, and existing directory structure.
- Initial integration may be through a controlled backend adapter for browsing/serving existing files. It is not automatically to be treated as a new SeaweedFS volume.

### Secondary nodes (planned real deployment)

**Two Android phones, 8 GB RAM and 128 GB storage each**
- Intended to have Android replaced with **Ubuntu Touch**, subject to exact-model compatibility and port support.
- Target is to dedicate most of their usable storage (roughly 120 GB per phone is an aspiration, not a guaranteed usable allocation) to cloud storage.
- Phones are intended to be infrastructure nodes, not ordinary client devices.
- USB connection to the Dell is desired.
- Storage functionality is the primary requirement; compute is optional and must not be forced.
- Before flashing, verify exact device models, bootloader/installation requirements, Ubuntu Touch port status, hardware support, USB connectivity, and whether persistent server services and file access can be reliably supported.

### Development / simulation host

**MacBook — Apple Silicon**
- Oracle VirtualBox installed.
- Use VirtualBox VMs to develop and test the architecture before changing the Dell or flashing phones.
- Confirm VirtualBox version and its Apple Silicon/ARM64 VM capabilities and network options as part of environment preparation.
- Use ARM64-compatible Ubuntu Server images in the VMs.

---

## 3. Agreed Technology Stack (Proposed)

| Layer | Technology | Intended role |
|---|---|---|
| Web frontend | Next.js + TypeScript | Dashboard, file manager, node/admin UI |
| Backend/API | FastAPI (Python) | APIs, orchestration, storage coordination, node registry |
| Database | PostgreSQL | Users, file metadata/index, node state, jobs, policies and audit metadata |
| Object/file storage | SeaweedFS | Managed cloud files/object storage, evaluated and integrated for new managed data |
| Cache/queue | Redis | Cache, transient state and later task/queue workloads as appropriate |
| Container runtime | Docker | Run application and infrastructure services |
| Initial deployment | Docker Compose | Development and early deployment; Kubernetes is deferred |
| Later orchestration | Kubernetes | Experiment only after the Compose deployment and architecture are stable |
| Secondary-node OS | Ubuntu Touch | Phone node OS, subject to device compatibility |
| Node abstraction | `StorageNode` interface/protocol | Hardware- and transport-independent integration |
| Node connectivity | USB is the desired physical connection | Determine practical transport/protocol after simulated-node implementation |
| File transfer | To be selected behind the `StorageNode` abstraction | Avoid locking backend logic to one transport |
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

3. **Phone node 1 and node 2**
   - Each contributes an explicitly designated storage area on its Ubuntu Touch installation, if supported.
   - Target: use most available storage for storage-node data while reserving OS/system space and avoiding unsafe filling.
   - Storage node availability is not guaranteed; implement graceful offline behavior.
   - Replication and backup policies must account for failure and disconnected nodes.
   - Do not assume that a phone's advertised capacity is entirely available to the cloud.

### Storage architecture principles

- Do **not** begin by building a complicated distributed filesystem.
- Use SeaweedFS for new managed storage, after verifying the deployment model and integration.
- Treat existing HDD files as a distinct storage source initially.
- Create a backend storage abstraction so SeaweedFS, the HDD source, and phone nodes can be represented consistently without conflating their underlying mechanisms.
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

The backend should not directly depend on Ubuntu Touch, SSHFS, SFTP, or one specific transport. Define a node abstraction and use simulated nodes to develop and test it.

A node abstraction should eventually support capabilities such as:

- Node identity and registration.
- Authentication / trust establishment.
- Health check and heartbeat.
- Reporting available storage, used storage and relevant status.
- Listing or identifying its managed storage area (subject to protocol design).
- File operations: upload/write, download/read, metadata/stat, delete (authorized), and integrity verification as appropriate.
- Graceful offline state and reconnection.
- Task dispatch and status reporting only if compute is supported.
- Node capability discovery/versioning.
- Logs and error/status reporting.

### Security and safety requirements

- Nodes must not be trusted merely because they are on the LAN.
- Node communication should be authenticated; secure transport should be used where feasible.
- Avoid arbitrary shell execution as a general-purpose API.
- File operations must enforce path boundaries and prevent path traversal.
- Destructive operations require explicit authorization and appropriate safeguards.
- Keep credentials and secrets out of source code and version control.
- A node's storage should be confined to its dedicated managed directory.
- Do not expose node services directly to the public internet.

### Simulated nodes

Initially simulate the phones with separate Ubuntu Server ARM64 VMs or other appropriate VM-based nodes. They are not exact simulations of Ubuntu Touch, but they allow testing of:

- Node registration.
- Storage capacity reporting.
- File transfers.
- Node availability.
- File placement.
- Replication logic.
- Failure/recovery.
- Dashboard representation.
- Node protocol/API.

Later, replace simulated implementations with Ubuntu Touch adapters while keeping core APIs and business logic stable.

---

## 6. VirtualBox Development / Test Environment on Apple Silicon

### Goal

Build and validate the HomeCloud platform in VMs on the MacBook before:

- Installing Ubuntu Server on the Dell.
- Flashing either phone.
- Modifying or integrating the HDD beyond non-destructive inspection.

### Initial topology

The owner prefers **bridged networking for the primary VM**, so the primary server can appear on the LAN and be accessed from the Mac or other devices, subject to VirtualBox/host network compatibility.

The simulated storage nodes should be connected to the primary server through a network arrangement that approximates their eventual relationship as attached nodes. The eventual real connection is USB, but VM networking is a functional simulation, not an exact USB simulation.

Investigate and select a workable VirtualBox network configuration on Apple Silicon. Do not assume every VirtualBox networking mode or bridged adapter is supported or behaves identically on the current macOS/VirtualBox version.

### Proposed VM roles

**VM 1 — HomeCloud primary server**
- ARM64 Ubuntu Server.
- Hosts the application and core services.
- Primary network interface: bridged if supported and workable, as the owner prefers.
- Access dashboard from Mac host and LAN clients as network configuration permits.

**VM 2 — Simulated storage node 1**
- ARM64 Linux VM, initially Ubuntu Server for convenience.
- Dedicated node storage directory/virtual disk.
- Runs node agent/protocol implementation.
- Connects to primary through a suitable VM network.

**VM 3 — Simulated storage node 2**
- Similar to VM 2.
- Independent storage directory/virtual disk.
- Used for replication and failure/recovery testing.

### Networking goals

- Primary server has a reachable IP on the test network/LAN if bridged mode is viable.
- Nodes can communicate with primary and, where necessary, with one another.
- Mac host can access dashboard.
- Test node reachability, IP assignment, routing and firewall behavior.
- Document actual IPs and topology once configured; do not hardcode illustrative IPs in project docs/config without confirming the environment.
- A USB connection to the real phones is not simulated faithfully by ordinary VM networking. Keep the node transport abstraction independent of the transport so that later USB-related work does not require rewriting the system.

### Initial network diagram (logical, not final configuration)

```text
                       MacBook (Apple Silicon)
                      Oracle VirtualBox / VMs
                                |
                     Virtual network / LAN
                                |
             +------------------+------------------+
             |                  |                  |
      VM 1: HomeCloud      VM 2: Node 1      VM 3: Node 2
      Primary server        Simulated node     Simulated node
      Next.js/API/DB/FS     Storage/agent      Storage/agent
```

Confirm the exact network topology, VirtualBox capabilities, interface settings, addresses and routing before proceeding.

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

Evaluate and deploy for new managed cloud data. Understand its components, volume placement, metadata, replication, persistence, health, and backup requirements before production use. Avoid treating SeaweedFS as automatically covering the existing HDD's data or as a backup solution.

---

## 8. Security, Reliability and Operational Requirements

Plan for these from the beginning; implement incrementally:

- Authentication and authorization.
- Password/session handling and secure defaults.
- Input validation.
- Path traversal protection.
- API rate limiting where appropriate.
- Secrets management (environment files outside Git initially, stronger practices later).
- Firewall configuration.
- LAN-only initial access.
- No internet exposure/port-forwarding by default.
- Node authentication.
- Audit logs for sensitive operations.
- File integrity checks.
- Backup/restore strategy.
- Graceful handling of node disconnects.
- Database backups.
- Container restart/health checks.
- Server updates.
- Storage health checks.
- Restore testing.
- Power/thermal considerations for the eventual laptop and phone nodes.

---

## 9. Roadmap

Do not implement every service/features at once. Each phase should have a working, testable outcome.

### Phase 0 — Environment and architecture validation
- Check Mac, macOS and VirtualBox versions/capabilities.
- Verify ARM64 VM support and Ubuntu Server image selection.
- Establish the VM network topology, with bridged primary VM if workable.
- Define simulated node connectivity.
- Document test IPs and network behavior.
- Create VM(s) without touching the real Dell or phones.

### Phase 1 — Primary server VM
- Install/configure Ubuntu Server ARM64.
- Network configuration.
- SSH.
- Basic firewall.
- Updates.
- Docker and Compose.
- Confirm host access.

### Phase 2 — Minimal application skeleton
- Next.js/TypeScript frontend.
- FastAPI backend.
- Health endpoints.
- Local development workflow.
- API documentation.
- Compose deployment.
- Basic dashboard.

### Phase 3 — Database
- PostgreSQL integration.
- Initial migrations and schema.
- Metadata/API tests.
- Database backup plan.

### Phase 4 — Storage integration
- SeaweedFS evaluation and deployment.
- Storage adapter and API.
- Upload/download.
- File metadata and integrity.
- Persistence and restart tests.

### Phase 5 — `StorageNode` contract
- Define node interface, protocol, identity and capabilities.
- Implement simulated node adapter.
- Registration, heartbeat, capacity and status.
- Node storage boundaries.
- Authentication and safe file operations.

### Phase 6 — Simulated multi-node testing
- Deploy VM 2 and VM 3.
- Integrate both with primary.
- Upload/download to node storage.
- Offline-node behavior.
- Node recovery.
- Capacity tracking.

### Phase 7 — File management dashboard
- Browse files and storage resources.
- Upload/download.
- Basic file operations.
- Node/storage status.
- Error handling.

### Phase 8 — Replication and resilience
- Explicit replication policy.
- Replication to nodes.
- Integrity verification.
- Failure simulation.
- Recovery and restore.
- Deletion safety.
- No implicit destructive sync.

### Phase 9 — Monitoring and operational UX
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

### Phase 12 — Ubuntu Touch feasibility and integration
- Confirm phone models and supported Ubuntu Touch ports.
- Review installation/flash instructions and risks.
- Back up phone data.
- Verify storage, SSH/service support and USB connection.
- Build a real node adapter.
- Integrate one phone first, then the second.
- Avoid flashing until compatibility and recovery requirements are understood.

### Phase 13 — Real deployment
- Install Ubuntu Server on Dell.
- Reproduce tested deployment.
- Integrate HDD non-destructively.
- Configure LAN access.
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

---

## 10. Development Rules for the CLI Agent

1. **Read this document fully before taking action.**
2. The project is still at planning/pre-development stage. Do not assume any VM, phone, Dell server, HDD or application has been configured.
3. Do not flash phones, install on the Dell, repartition/format disks, or modify the existing HDD without explicit owner authorization.
4. The Mac VM environment is the first implementation/test environment.
5. Confirm the current Apple Silicon/VirtualBox capabilities and supported networking before prescribing or executing VM configuration.
6. Use ARM64-compatible OS images for VMs on Apple Silicon.
7. Prefer Docker Compose initially; Kubernetes is deferred.
8. Keep node/storage interfaces hardware- and transport-independent.
9. Develop simulated storage nodes before Ubuntu Touch integration.
10. The existing HDD contains data. Preserve it.
11. Treat the phone storage target of ~120 GB per phone as an aspiration subject to actual available space, OS requirements and device support.
12. Do not assume Ubuntu Touch can provide a conventional server environment on every device; verify ports and hardware support.
13. Keep secrets out of Git.
14. Implement security boundaries and path validation, especially around file operations and node access.
15. Build in small phases. Before each phase, state the objective, files/services to be changed, commands, expected result and rollback/safety considerations.
16. Do not silently perform destructive operations. Explain and obtain confirmation before any destructive action.
17. Avoid unnecessary services and premature complexity. Keep the design extensible but the first working system minimal.
18. Document architecture, decisions, configuration, test results and outstanding issues as development progresses.

---

## 11. Immediate Next Steps

When development is authorized, start with **Phase 0**:

1. Inspect current Mac/macOS and VirtualBox versions and supported ARM64 VM/network features.
2. Determine a workable bridged networking setup for the primary VM and a network for simulated nodes.
3. Define the VM topology and address plan (based on actual network information, not assumed values).
4. Select a compatible ARM64 Ubuntu Server image.
5. Create the primary server VM and test host/LAN access.
6. Create the simulated storage nodes only when the primary networking foundation is understood.

**Do not begin by flashing the phones or modifying the real Dell/HDD.**

---

## 12. Definition of the Initial Working Prototype

The first meaningful prototype is complete when:

- The primary Ubuntu Server VM runs on the Mac's VirtualBox environment.
- The Mac can reach the HomeCloud dashboard.
- Next.js and FastAPI are running.
- PostgreSQL persists metadata.
- SeaweedFS is deployed and its storage behavior is understood.
- At least two simulated nodes can register with the primary.
- Node health and capacity are visible.
- A file can be stored and retrieved through the system.
- The system can handle a simulated node going offline without crashing.
- The architecture and operational instructions are documented.

The project owner can then move toward actual Dell deployment and Ubuntu Touch integration with a tested software foundation.
