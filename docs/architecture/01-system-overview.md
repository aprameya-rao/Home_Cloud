# System Overview — How HomeCloud Works

**Status:** Target architecture for the real deployment, also implemented in the Multipass rehearsal.
**Decisions:** ADR-0003 (phones), ADR-0004 (storage roles), ADR-0005 (application architecture).

## 1. Physical layout (real deployment)

```text
                         Internet
                              │
                     ┌────────┴────────┐
                     │  Home router    │
                     └──┬──────────┬───┘
            Wi-Fi       │          │  Ethernet (preferred) or Wi-Fi
   ┌────────────────────┘          │
   │                               │
Your devices                ┌──────┴──────────────────────────┐
(phones, Mac, family)       │   DELL LAPTOP — the server       │
open a browser:             │   Ubuntu Server, lid closed,     │
http://homecloud.local      │   always on, on mains power      │
                            │   Internal SSD 512 GB            │
                            └───┬──────────┬──────────┬────────┘
                                │USB       │USB       │USB   (powered USB hub)
                       ┌────────┴──┐  ┌────┴─────┐ ┌──┴───────┐
                       │ 1 TB HDD  │  │ Galaxy   │ │ vivo V50 │
                       │ existing  │  │ M31      │ │ node 2   │
                       │ data (RO) │  │ node 1   │ │          │
                       │ + managed │  │ replicas │ │ replicas │
                       │   data    │  └──────────┘ └──────────┘
                       └───────────┘
```

- The Dell is the only control point. Client devices only use the web dashboard; they never talk to the HDD or the phones.
- The HDD and the phones hang off the Dell's USB ports. Each phone link is a private point-to-point IP link (USB tethering or ADB forwarding).

## 2. Software on each device

| Device | Software | Role |
|---|---|---|
| Dell | Ubuntu Server + Docker Compose: Caddy, Next.js dashboard, FastAPI backend, worker, PostgreSQL, SeaweedFS | Control plane; primary copy of every managed file |
| HDD | Mounted on the Dell: existing data at `/mnt/hdd` (read-only to HomeCloud); managed data in `/mnt/hdd/homecloud/` | Bulk storage |
| Phones | Debloated Android + Termux + HomeCloud node agent; data in `/sdcard/HomeCloud` | Replica storage |

## 3. Core flows

**Upload:** browser → Caddy → backend (login + CSRF check) → stream to a temp file while computing the SHA-256 → SeaweedFS (Dell copy) → catalogue row in PostgreSQL → `pending` replica rows. The user sees success immediately. The worker then streams the file to the chosen phone(s). Each node verifies the hash, and the replica becomes `stored`.

**Download:** the backend serves the Dell copy. If that is missing or unreadable, it falls back to a stored replica on an online node.

**Existing HDD files:** browsed live through a read-only mount with path-containment checks. Nothing is written, moved or indexed into SeaweedFS.

**Node offline:** heartbeats stop, and after 30 s the node is marked offline. Files stay available from the Dell copy, and pending replicas wait. When the node returns, replication resumes. Periodic verification marks damaged or missing replicas, and reconciliation creates replacements.

**Delete:** a file goes to trash (soft delete), and no copies are touched. Only an admin purge removes the Dell copy and the node blobs that no other file uses.

## 4. What each storage tier is for

| Tier | Strength | Weakness | Use |
|---|---|---|---|
| Dell SSD | Fast, always on | Small, shared with the OS | OS, containers, database, (later) cache |
| HDD | Large | Slow, single disk | Existing data (read-only) + SeaweedFS primary copies |
| Phones | Independent extra copies | Small, intermittent | Replicas (`HC_REPLICATION_TARGET`, default 1) |

## 5. Environments

| | Mac rehearsal (Multipass) | Dell (real) |
|---|---|---|
| Server | `hc-primary` instance | Dell laptop |
| Phones | `hc-node1`, `hc-node2` Ubuntu instances running the same agent (systemd) | Galaxy M31, vivo V50 (Termux) |
| HDD | `/srv/hc-hdd-sim` sample folder | Real 1 TB disk |
| Software | Same Compose files, different `.env` | Same Compose files, different `.env` |
| Access | Mac only (`http://<hc-primary-ip>`) | Home LAN (`http://homecloud.local`) |

## 6. Deployment hygiene for the Dell (Phase 13)
- Ethernet if possible; lid-close action set to ignore; BIOS charge limit.
- A powered USB hub for the HDD + 2 phones.
- Phone charge limits (Samsung "Protect battery").
- Only Caddy's port 80 is published. Postgres, SeaweedFS and the backend are internal to Docker.
