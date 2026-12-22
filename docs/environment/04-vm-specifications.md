# Phase 0 — Instance Specifications (Multipass)

**Status:** Accepted; instances not yet launched.
**Date:** 2026-12-22
**Source of truth:** `infra/multipass/vars.env.example`. If these values change, update both files.

## Instances

| Instance | Role | vCPU | RAM | Disk (max, sparse) | Node data | cloud-init |
|---|---|---:|---:|---:|---:|---|
| `hc-primary` | Primary server: Docker, API, DB, SeaweedFS | 2 | 4 GB | 64 GB | — | `cloud-init/primary.yaml` |
| `hc-node1` | Simulated storage node 1 | 1 | 1.5 GB | 16 GB | 3 GB loop fs at `/srv/hc-node` | `cloud-init/node.yaml` |
| `hc-node2` | Simulated storage node 2 | 1 | 1.5 GB | 16 GB | 3 GB loop fs at `/srv/hc-node` | `cloud-init/node.yaml` |
| `hc-probe` | Disposable Phase 0 network probe | 1 | 1 GB | 8 GB | — | none |

Hostnames equal instance names. The admin user is `hcadmin` (SSH key only, passwordless sudo). Multipass's default `ubuntu` user is kept so that `multipass shell` works.

Nodes are smaller than in the VirtualBox plan (1 vCPU / 1.5 GB instead of 2 / 2 GB). A node runs only the OS and a small agent, and the saving gives the primary more headroom.

## Resource budget

| Scenario | VM RAM | Notes |
|---|---:|---|
| Primary only | 4 GB | Phases 1–4 |
| Primary + 1 node | 5.5 GB | Normal Phase 5 development |
| Primary + 2 nodes | 7 GB | Replication and failure tests; ~8 GB left for macOS |
| Disk | ≤ 96 GB max | Sparse; actual use grows with data. 211 GiB free. |

## Node data area

- A loopback ext4 file, `/var/lib/hc-node/data.img` (size `HC_NODE_DATA_SIZE`, default 3 GB), mounted at `/srv/hc-node` and listed in fstab with `nofail`.
- It gives a hard capacity limit, so "disk full" behaviour can be tested.
- It is not representative of ~120 GB phones. The node agent must also support a **configured quota** independent of the filesystem size.
- To test larger capacity, increase `HC_NODE_DATA_SIZE` (it is sparse until written) and the instance disk.

## Changing resources

```bash
multipass stop hc-primary
multipass set local.hc-primary.memory=6G
multipass set local.hc-primary.cpus=4
multipass set local.hc-primary.disk=96G   # grow only; disks cannot shrink
multipass start hc-primary
```

| Trigger | Change |
|---|---|
| Phase 2 stack tight in 4 GB | Primary → 6 GB |
| Phase 4 SeaweedFS | Primary → 6–8 GB (stop nodes during heavy work) |
| Slow builds | Primary → 4 vCPU |
| Larger node tests | Raise `HC_NODE_DATA_SIZE` and node disk |

Record every change in `05-phase-0-validation.md` (or the current phase's notes).

## Storage safety

- Multipass stores instance disks in its own system data directory, outside the repo.
- Do not put instance data on the Dell's external HDD.
- Snapshots are for rollback, not backup.
- `multipass delete --purge` permanently removes an instance and its snapshots. Confirm before running it on anything except `hc-probe`.
