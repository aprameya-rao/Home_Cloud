# API Contracts (prototype v1)

**Status:** Authoritative for the prototype. Backend, frontend and node agent are built against this document; change it first, then the code.
**Decisions:** ADR-0004, ADR-0005.

Conventions:
- JSON bodies are UTF-8. Timestamps are ISO-8601 UTC strings (`2026-12-22T10:00:00Z`). IDs are UUID strings.
- Errors use `{"detail": "<human message>"}` with an appropriate status code (FastAPI default shape).
- Sizes are integer bytes.

---

## 1. Public API (browser → Caddy → backend), prefix `/api`

### Authentication and CSRF
- Session cookie `hc_session`; the browser sends it automatically (same origin).
- **Every non-GET/HEAD request must include header `X-HomeCloud: 1`**, or the backend returns `403`.
- Unauthenticated requests to protected endpoints return `401`.

### 1.1 System
| Method | Path | Auth | Response |
|---|---|---|---|
| GET | `/api/health` | none | `{"status":"ok","version":"0.1.0","db":"ok"\|"error","blobstore":"ok"\|"error"}` (always 200; check the fields) |
| GET | `/api/overview` | user | `Overview` |

`Overview`:
```json
{
  "files": {"count": 12, "bytes": 123456, "trashed": 1},
  "replication": {"target": 1, "fully_replicated": 10, "pending": 2},
  "nodes": {"total": 2, "online": 2, "capacity_bytes": 0, "used_bytes": 0, "free_bytes": 0},
  "primary": {"blobstore": "ok", "hdd": "ok" | "unavailable" | "disabled"},
  "recent_files": [FileOut, ...]          // up to 10, newest first
}
```

### 1.2 Auth
| Method | Path | Body | Response |
|---|---|---|---|
| POST | `/api/auth/login` | `{"username","password"}` | `200 UserOut` + `Set-Cookie`; `401` bad credentials; `429` throttled |
| POST | `/api/auth/logout` | — | `204`, cookie cleared |
| GET | `/api/auth/me` | — | `200 UserOut` or `401` |

`UserOut`: `{"id","username","is_admin"}`

### 1.3 Managed files
Folders are **implicit**: a folder exists if a live file is in it or below it. Folder paths are normalised: they start with `/`, have no trailing slash (except root `/`), and contain no empty, `.` or `..` segments. Each segment is ≤ 255 chars and contains no `/`, `\` or NUL. File names follow the same segment rules.

| Method | Path | Notes |
|---|---|---|
| GET | `/api/files?folder=/a/b` | `FolderListing` (default folder `/`) |
| POST | `/api/files` | `multipart/form-data`: `file` (one file), `folder` (string, default `/`). `201 FileOut`. `409` if the name exists in the folder. `413` if larger than `HC_MAX_UPLOAD_BYTES`. |
| GET | `/api/files/{id}` | `FileOut` (`404` if unknown or trashed) |
| GET | `/api/files/{id}/content` | Streams the bytes. `Content-Type` = stored mime; `Content-Disposition: attachment` by default, `inline` with `?inline=1`. Serves the Dell copy, falling back to a verified node replica. `503` if no copy is reachable. |
| PATCH | `/api/files/{id}` | `{"name"?: str, "folder"?: str}` rename/move → `FileOut`; `409` on conflict |
| DELETE | `/api/files/{id}` | Soft delete → `204` |
| GET | `/api/search?q=text` | `{"files":[FileOut]}`: case-insensitive name match, live files only, max 100 |
| GET | `/api/trash` | `{"files":[FileOut]}` (trashed, newest deletion first) |
| POST | `/api/trash/{id}/restore` | `FileOut`; `409` if the original name is now taken |
| DELETE | `/api/trash/{id}` | **Admin only.** Purges: deletes the Dell copy and node blobs not referenced by other live files. `204` |

`FolderListing`:
```json
{"folder": "/a", "parent": "/" | null, "folders": ["b", "c"], "files": [FileOut, ...]}
```

`FileOut`:
```json
{
  "id": "uuid", "name": "photo.jpg", "folder": "/a", "size": 1234,
  "mime": "image/jpeg", "sha256": "64 hex", "created_at": "...", "updated_at": "...",
  "deleted_at": null,
  "copies": 2,                      // 1 (Dell copy) + replicas with status "stored"
  "replicas": [{"node_id": "uuid", "node_name": "hc-node1", "status": "pending|stored|failed|missing", "updated_at": "..."}]
}
```

### 1.4 HDD (read-only existing data)
Root is the backend's `HC_HDD_PATH` (mounted read-only). Paths use the same normalisation as folders; symlinks that resolve outside the root are refused (`403`). If the root is missing or unreadable, the endpoints return `503`. If the HDD source is disabled (empty `HC_HDD_PATH`), they return `404`.

| Method | Path | Response |
|---|---|---|
| GET | `/api/hdd?path=/Photos` | `{"path","parent","entries":[{"name","type":"dir"\|"file","size","modified"}]}`: directories first, then files, sorted by name; hidden entries (leading `.`) omitted |
| GET | `/api/hdd/content?path=/Photos/a.jpg[&inline=1]` | Streams the file (mime guessed from the extension) |

### 1.5 Nodes (dashboard)
| Method | Path | Response |
|---|---|---|
| GET | `/api/nodes` | `{"nodes":[NodeOut]}` |
| DELETE | `/api/nodes/{id}` | **Admin.** Deregisters the node (its replica rows become `missing`). `204` |

`NodeOut`:
```json
{"id","name","base_url","status":"online|offline","capacity_bytes","used_bytes","free_bytes","quota_bytes"|null,
 "blob_count","agent_version","last_seen_at","registered_at","replica_count"}
```

---

## 2. Node-facing API (node agent → backend), prefix `/api/node-agent`

The CSRF header is not required here (no cookies). It is authenticated by bearer token.

| Method | Path | Auth | Body → Response |
|---|---|---|---|
| POST | `/api/node-agent/register` | `enroll_token` in body | `RegisterIn` → `200 {"node_id","node_token"}`. If the name already exists, the token is rotated. `401` on bad enroll token. |
| POST | `/api/node-agent/heartbeat` | `Authorization: Bearer <node_token>` | `HeartbeatIn` → `200 {"ok": true, "node_id", "server_time"}`; `401` if the token is unknown (the agent must then re-register) |

`RegisterIn`: `{"name","enroll_token","base_url","agent_version", ...Stats}`
`HeartbeatIn`: `{"base_url","agent_version", ...Stats}`
`Stats`: `{"capacity_bytes","used_bytes","free_bytes","quota_bytes"|null,"blob_count"}`

- `name`: `^[a-z0-9][a-z0-9-]{0,62}$`.
- `base_url`: `http://` or `https://` URL where the primary reaches the agent, e.g. `http://192.168.252.20:8700`.
- The primary marks a node **offline** when `last_seen_at` is older than `HC_NODE_OFFLINE_AFTER_SECONDS` (default 30).
- Agents heartbeat every `HC_HEARTBEAT_SECONDS` (default 10).

---

## 3. Node agent API (backend/worker → node), base `base_url`, prefix `/v1`

All endpoints except `/v1/health` require `Authorization: Bearer <node_token>` (`401` otherwise). `{sha256}` must match `^[0-9a-f]{64}$` (`400` otherwise); this is the path-traversal guard.

| Method | Path | Behaviour |
|---|---|---|
| GET | `/v1/health` | `200 {"status":"ok","node_name","agent_version"}`, no auth |
| GET | `/v1/capacity` | `200 Stats` |
| PUT | `/v1/blobs/{sha256}` | Raw body; `Content-Length` required (`411`). Streams to a temp file while hashing. On a hash mismatch: delete the temp file, `400`. If accepting the blob would exceed the quota or leave free space under the reserve: `507`. On success: atomic rename → `201 {"sha256","size"}`; `200` if the blob already exists (body discarded after verification, or skipped by size+existence check). |
| HEAD | `/v1/blobs/{sha256}` | `200` with `Content-Length`, or `404` |
| GET | `/v1/blobs/{sha256}` | `200` streamed, `Content-Type: application/octet-stream`, or `404` |
| DELETE | `/v1/blobs/{sha256}` | `204` or `404` |
| POST | `/v1/blobs/{sha256}/verify` | Re-hashes on disk → `200 {"sha256","ok": bool,"size"}`, or `404` |

Storage layout on the node: `<data_dir>/blobs/<sha[0:2]>/<sha[2:4]>/<sha>`, temp files in `<data_dir>/tmp/`. State (`node_id`, `node_token`) in a `0600` JSON file.

`Stats` semantics on the node:
- `capacity_bytes`: total size of the filesystem holding `data_dir`
- `free_bytes`: free bytes on that filesystem
- `used_bytes`: sum of blob sizes
- `quota_bytes`: configured cap on `used_bytes` (null = no cap)
- `blob_count`: number of blobs

---

## 4. Replication (worker) semantics

- After a successful upload, the backend creates `replicas` rows with status `pending` for up to `HC_REPLICATION_TARGET` **online** nodes, ordered by free space descending.
- The worker loop (every `HC_WORKER_INTERVAL_SECONDS`, default 5):
  1. Marks nodes offline whose heartbeat is stale.
  2. **Reconciles:** for live files with fewer non-failed replica rows than the target, it adds `pending` rows on other online nodes.
  3. **Processes `pending`** rows (claimed with `FOR UPDATE SKIP LOCKED`) whose node is online. It streams the Dell copy to `PUT /v1/blobs/{sha256}`. `200`/`201` → `stored`. Network error → stays `pending` with `attempts += 1` and `last_error`. `400` or `507` → `failed`. After `HC_REPLICA_MAX_ATTEMPTS` (default 10) → `failed`.
  4. Periodically **verifies** a sample of `stored` replicas on online nodes (`POST .../verify`). `ok:false` or `404` → `missing`; reconciliation then creates a replacement.
- The backend never deletes node blobs except on purge (Section 1.3) or node deregistration (rows only).

---

## 5. Amendments after review (2026-12-22, v1.1)

These change or extend the sections above. Where they conflict, this section wins.

1. **Node `base_url` validation:** must be `http(s)://host[:port]` with **no path (other than empty or `/`), no `?`, no `#`, no userinfo**. The host must not be a loopback address, `localhost`, or a Compose service name (`backend`, `worker`, `postgres`, `seaweedfs`, `frontend`, `caddy`), and may optionally be restricted to `HC_NODE_ALLOWED_NETWORKS` (comma-separated CIDRs; empty = any non-loopback). Node URLs are built by setting the path component, never by string concatenation.
2. **Node revocation:** `DELETE /api/nodes/{id}` revokes the node. `register` for a revoked name returns **`403 {"detail":"node revoked"}`** until an admin re-approves it with `POST /api/nodes/{id}/approve` (admin, CSRF, → `NodeOut`). Agents that receive 403 on register back off for at least 10 minutes between attempts, and log it.
3. **Re-registration** (a new token issued for an existing node) marks that node's `stored` replicas for priority re-verification. They are verified before ordinary sampled replicas.
4. **Failed replicas are not terminal.** They are retried after `HC_REPLICA_FAILED_RETRY_SECONDS` (default 3600). They are retried sooner when the node's free space rises, or when the node re-registers. `POST /api/files/{id}/replicate` (admin, CSRF) re-pends that file's `failed`/`missing` replicas immediately.
5. **Verified fallback:** a fallback download from a node is hashed while streaming. On a size or hash mismatch, the response is aborted (the connection is closed before completion) and the replica is marked `missing`. A verify result of `ok:false` makes the backend `DELETE` the corrupt blob on that node before re-pending.
6. **Node PUT of an existing blob:** if a blob with that sha already exists, the agent re-hashes the **on-disk** copy. If it is corrupt, the incoming (verified) body replaces it (`201`); if it is intact, `200`.
7. **Range requests:** `GET /api/files/{id}/content` supports a single `Range: bytes=a-b` (`206`, `Accept-Ranges: bytes`, `Content-Range`), as `/api/hdd/content` already does.
8. **HDD hidden names:** entries listed in `HC_HDD_HIDDEN` (comma-separated, matched at the HDD root; default `homecloud,lost+found,$RECYCLE.BIN,System Volume Information`) are not listed and are not reachable (`404`), in addition to dot-entries. Names that are not valid UTF-8 are skipped.
9. **Upload limits are enforced before buffering:** `POST /api/files` requires a valid session **before** the body is read (`401` without reading the body), and the body is counted while it is received (`413` as soon as it exceeds `HC_MAX_UPLOAD_BYTES`, even for chunked bodies). Upload temp files go in `HC_UPLOAD_TMP_DIR` (default: system temp).
10. **API docs** (`/api/docs`, `/api/openapi.json`) are disabled unless `HC_ENABLE_API_DOCS=true`.
11. **Login throttling** also applies per client IP across usernames (default 20 failures / 5 min), and password hashing is bounded by a small concurrency limit.
12. **As implemented (additions):** `NodeOut` gains `revoked` (bool) and `revoked_at` (string|null). Revoked nodes stay listed with status `offline`. `POST /api/files/{id}/replicate` returns `200 FileOut`. Managed content responses carry `ETag: "<sha256>"`, honour `If-Range`, and return `416` for unsatisfiable ranges; multi-range or malformed `Range` headers get a full `200`. The node fallback path always returns a full `200`. After each successful PUT the worker confirms the blob with `HEAD`. A node may answer `503` + `Retry-After` when at its connection cap; the worker treats that as transient.
13. **Amendment to 5.5 (v1.2):** a verify result of `ok:false`, or a size/hash mismatch on a fallback download, marks every `stored` row of that blob on that node `missing`; reconciliation re-pends it. The backend `DELETE`s the node copy **only if the primary copy is currently readable** (exists in the primary store with the expected size); otherwise the node copy is kept as possibly recoverable data. Because of 5.6 (the agent re-hashes an existing blob on PUT and replaces a damaged copy, `201`), no delete is needed before the re-PUT: `delete_before_put` is removed. A corrupt-copy `DELETE` that fails is queued like a purge delete.
14. **Transfers (v1.2):** the worker leases a `pending` row (`claim_token`, `claimed_until`) in a short transaction and performs the node `PUT` with **no database transaction or lock held**. It then re-locks the row: if the lease is no longer its own or the row no longer wants the blob (purged, revoked), nothing is marked `stored` and, if no other row needs that blob on that node, a node-blob delete is queued. Otherwise it takes the blob lock, confirms with `HEAD` (short timeout) and marks the row `stored`. An expired lease makes the row claimable again. Revoke, purge and heartbeat use a Postgres `lock_timeout` (`HC_LOCK_TIMEOUT_SECONDS`, default 5): on expiry they return **`503 {"detail":"Busy; please retry"}` with `Retry-After: 2`**. Agents must treat a `503` heartbeat as transient (retry on the next interval, do not re-register).
15. **Request body limits (v1.2):** every request other than `POST /api/files` is limited to `HC_MAX_JSON_BYTES` (default 1 MiB): an oversized `Content-Length` is refused up front and chunked bodies are counted while received, both with **`413`**. `422` responses list errors as `{"type","loc","msg"}` only: the submitted values (`input`, `ctx`) are not echoed.
16. **Verify (v1.2):** the `POST /v1/blobs/{sha}/verify` read timeout is `HC_NODE_TIMEOUT_SECONDS + size / HC_NODE_HASH_RATE_BYTES` (default 1 MiB/s). A verify that times out or fails is retried with exponential back-off (worker interval × 2^n, at most 10 minutes), for priority rows too; re-registration resets the back-off.
17. **Approve (v1.2):** a node approved after a revoke stays listed with `NodeOut.awaiting_registration: true` and status `offline` until its agent registers again; it receives no replicas until it is online. It can be revoked again in that state.
18. **Failed replicas (v1.2, amends 5.4):** a failed row is revived only while its file has fewer than `HC_REPLICATION_TARGET` active (`pending`/`stored`) replicas on registered nodes, and only as many as are needed; failed rows of files that already meet the target are dropped. A node rejection with a non-transient `4xx` (e.g. `400`, `411`, `413`; not `408`/`409`/`425`/`429`) is permanent: it is retried only on node re-registration, headroom growth (as for `507`) or `POST /api/files/{id}/replicate`, not on the `HC_REPLICA_FAILED_RETRY_SECONDS` timer.
19. **Node addresses (v1.2, amends 5.1):** `HC_NODE_ALLOWED_NETWORKS` is **required in production** (the backend and worker log a warning at startup when it is empty). With it set, a node host name is resolved once per client, every address must be in the allow-list, and the connection goes to that checked address (the `Host` header and TLS server name keep the host name), closing the DNS-rebinding window.
20. **Purge and revoked nodes (v1.2):** purge takes blob locks in node-id order, and queues a node-blob delete for revoked (or approved-but-unregistered) nodes too; it runs once the node is approved and back online, unless the blob is needed again by then.
