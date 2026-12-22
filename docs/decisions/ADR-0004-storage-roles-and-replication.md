# ADR-0004 — Storage Roles and Replication Ownership

- **Status:** Accepted (2026-12-22). Owner approved the "Dell holds primary copies, phones hold replicas" model.
- **Resolves:** Project Context open decision D1
- **Related:** ADR-0003 (phone OS), `docs/architecture/01-system-overview.md`, `docs/architecture/02-api-contracts.md`

## Context

SeaweedFS can replicate across machines by itself, and the plan also has a custom `StorageNode` layer for the phones. If both replicate, they fight. The phones (ADR-0003) run debloated Android + Termux. A SeaweedFS volume server there would be fragile, while a small stdlib Python agent is easy to run.

## Decision

1. **SeaweedFS runs only on the Dell** (single `weed server` with master, volume and filer). It holds the **primary copy** of every managed file. On the real Dell its data directory sits on the HDD under a dedicated folder (`/mnt/hdd/homecloud/seaweedfs`), outside the owner's existing files.
2. **The phones are replica targets** reached through the HomeCloud **node agent** (`StorageNode` protocol). SeaweedFS replication is not used.
3. **HomeCloud owns replication.** The backend's worker copies each file to `HC_REPLICATION_TARGET` nodes (default **1**), choosing online nodes with the most free space.
4. Nodes store blobs **content-addressed by SHA-256**. A node verifies the hash on every write, so a stored replica is a verified replica.
5. **Reads prefer the Dell copy** and fall back to a verified node replica if the Dell copy is missing or unreadable.
6. **Deletion is two-step.** `DELETE` moves a file to trash (soft delete) and touches no copies. Only an explicit purge removes the SeaweedFS object and the node blobs, and a node blob is removed only if no other live file references the same hash on that node.
7. **The existing HDD data** is a separate **read-only source**. It is mounted read-only into the backend, browsed live, and never written, moved or indexed into SeaweedFS automatically.

## Consequences

- Every managed file has 1 copy on the Dell plus N phone copies. Losing the HDD, or one phone, loses no managed data while N ≥ 1 and the replicas have caught up.
- Existing HDD files have **no** second copy until the owner chooses to replicate selected folders (future feature).
- Replication code is ours to write and test (Phase 8 hardening), but it is simple: one direction, one policy.
- Phone capacity (~200 GB combined) limits how much can be replicated. The dashboard shows files whose replicas are pending or missing.
