# HomeCloud backend

FastAPI API (`/api`) and the replication worker for HomeCloud. It implements
`docs/architecture/02-api-contracts.md` sections 1, 2, 4 and the v1.1 amendments (section 5), and is a
client of section 3 (node agent).
Decisions: ADR-0004 (storage roles), ADR-0005 (application architecture).

## Layout

| Path | Purpose |
|---|---|
| `app/main.py` | App factory (`uvicorn --factory app.main:create_app`), CSRF/cookie ASGI middleware, admin bootstrap |
| `app/config.py` | `HC_*` settings (pydantic-settings) |
| `app/models.py`, `alembic/` | SQLAlchemy 2.0 models; schema owned by Alembic (`0001_initial`, `0002_review_fixes`) |
| `app/security.py` | Argon2id, session/node tokens (sha256 stored), login throttle |
| `app/paths.py` | Folder/name/HDD path validation (pure functions) |
| `app/blobstore.py` | `BlobStore` interface: `SeaweedFilerBlobStore`, `LocalDirBlobStore` |
| `app/nodeclient.py` | httpx client for the node agent `/v1` API (URLs built by setting the path) |
| `app/nodeurl.py` | Node `base_url` validation / SSRF policy (contract 5.1) |
| `app/replication.py` | Placement, reconcile, failed-retry, transfer, verify, corrupt handling, purge + delete queue, revoke |
| `app/worker.py` | `python -m app.worker` loop |
| `app/routers/` | `system`, `auth`, `files` (+search), `trash`, `hdd`, `nodes`, `node_agent` |

## Configuration (environment)

| Variable | Default | Notes |
|---|---|---|
| `HC_DATABASE_URL` | `postgresql+psycopg://homecloud:homecloud@postgres:5432/homecloud` | |
| `HC_SEAWEED_FILER_URL` | `http://seaweedfs:8888` | |
| `HC_SEAWEED_PREFIX` | `/homecloud/files` | primary copy of file `id` lives at `{filer}{prefix}/{id}` |
| `HC_BLOBSTORE_LOCAL_DIR` | empty | dev only: store primary copies in a local dir instead of SeaweedFS |
| `HC_HDD_PATH` | `/hdd` | read-only HDD source; empty string disables it (the worker does not need it) |
| `HC_HDD_HIDDEN` | `homecloud,lost+found,$RECYCLE.BIN,System Volume Information` | names hidden and unreachable (404) at the HDD root, case-insensitive (5.8). Keep `homecloud` while the SeaweedFS store lives at `/mnt/hdd/homecloud/` |
| `HC_ADMIN_USERNAME` / `HC_ADMIN_PASSWORD` | `admin` / – | used only by the API when no users exist; password ≥ 12 chars or startup fails. The worker does not need it |
| `HC_NODE_ENROLL_TOKEN` | **required** | ≥ 24 chars |
| `HC_COOKIE_SECURE` | `false` | set `true` once TLS is on |
| `HC_SESSION_TTL_HOURS` | `168` | sliding |
| `HC_MAX_UPLOAD_BYTES` | `2147483648` | enforced while the body is received (also chunked) |
| `HC_UPLOAD_TMP_DIR` | empty (system temp) | where multipart uploads are spooled; created `0700` if missing. The image has `/spool` (uid 10001, `0700`) for a volume |
| `HC_ENABLE_API_DOCS` | `false` | serve `/api/docs` and `/api/openapi.json` |
| `HC_REPLICATION_TARGET` | `1` | |
| `HC_NODE_OFFLINE_AFTER_SECONDS` | `30` | |
| `HC_WORKER_INTERVAL_SECONDS` | `5` | |
| `HC_REPLICA_MAX_ATTEMPTS` | `10` | |
| `HC_REPLICA_FAILED_RETRY_SECONDS` | `3600` | failed replicas are retried after this (sooner on node headroom growth of ≥ max(file size, 64 MiB), on re-register, or via admin `POST /api/files/{id}/replicate`) |
| `HC_VERIFY_INTERVAL_SECONDS` | `300` | |
| `HC_VERIFY_SAMPLE_SIZE` | `5` | |
| `HC_VERIFY_PRIORITY_BATCH` | `50` | priority re-verifications per worker tick (after re-register / low heartbeat `blob_count`) |
| `HC_WORKER_NODE_BUDGET_SECONDS` | `60` | per-node transfer time per tick; transfers round-robin across nodes |
| `HC_NODE_CONNECT_TIMEOUT_SECONDS` / `HC_NODE_TIMEOUT_SECONDS` | `3` / `30` | node HTTP timeouts; PUT read timeout adds 1 s per MiB |
| `HC_NODE_ALLOWED_NETWORKS` | empty | comma-separated CIDRs a node `base_url` host must be in (hostnames are resolved; every address must match). Empty = any non-loopback host. Invalid CIDR = startup failure |
| `HC_NODE_ALLOW_LOOPBACK` | `false` | development/tests only: accept loopback node URLs |
| `HC_LOGIN_MAX_FAILURES` | `5` | failed logins per (IP, username) per window |
| `HC_LOGIN_IP_MAX_FAILURES` | `20` | failed logins per IP across usernames per window |
| `HC_LOGIN_WINDOW_SECONDS` | `300` | |
| `HC_LOGIN_MAX_CONCURRENT_HASHES` | `2` | concurrent Argon2 verifications; a login waiting > 5 s gets 429 |
| `HC_LOG_LEVEL` | `INFO` | secrets and tokens are never logged |

## Container

```
docker build -t homecloud-backend backend/
```

- `ENTRYPOINT ["docker-entrypoint.sh"]`, `CMD ["backend"]`; runs as uid 10001 (`homecloud`), `EXPOSE 8000`.
- `backend` (default): `alembic upgrade head` (retried for ~2 min while PostgreSQL starts), then
  `uvicorn --factory app.main:create_app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips='*'`.
- `worker` or `python -m app.worker`: the replication worker. It does not migrate; it retries until the
  schema exists. SIGTERM finishes the current step and exits 0.
- Any other command is exec'd as-is (e.g. `alembic current`).
- Healthcheck (backend only): `python -m app.healthcheck` (exit 0 when `/api/health` reports `db: ok`).
- Uploads are spooled by Starlette to `HC_UPLOAD_TMP_DIR` (process-wide `tempfile.tempdir`) before being
  streamed to SeaweedFS; mount a volume with room for the largest upload at `/spool`.
- The worker needs only `HC_DATABASE_URL`, `HC_SEAWEED_FILER_URL`, `HC_NODE_ENROLL_TOKEN` and optionally
  `HC_REPLICATION_TARGET`, `HC_LOG_LEVEL`, `HC_NODE_ALLOWED_NETWORKS`, `HC_HDD_PATH=""`.

## Security behaviour

- Session cookie `hc_session` (HttpOnly, SameSite=Strict, Path=/, Secure per config); DB stores sha256(token).
- Non-GET/HEAD `/api/*` requests (except `/api/node-agent/*`) need `X-HomeCloud: 1`, else 403.
- `POST /api/files`: the middleware checks CSRF and the session cookie before reading any body (401),
  refuses a too-large `Content-Length` (413) and counts received bytes (413 past the limit + 1 MiB framing).
- Login throttle: 5 failures per (client IP, username) and 20 per client IP per 5 min → 429 (in-process);
  Argon2 verification is bounded by a semaphore. Audit log lines `repr()` actor/target (no log injection).
- Node tokens: random per registration (rotated on re-register). Stored in plaintext in `nodes.node_token`
  because the worker must present it to the node; heartbeats are authenticated by sha256 lookup.
  Never logged, never returned by `/api/nodes`; the engine uses `hide_parameters=True` so SQL errors do not
  include bound values.
- Node `base_url` (5.1): `http(s)://host[:port]` only, no path/query/fragment/userinfo; not loopback,
  `localhost`, unspecified/multicast or a Compose service name; optionally restricted to
  `HC_NODE_ALLOWED_NETWORKS`. Re-checked whenever the worker/API builds a node client.
- `DELETE /api/nodes/{id}` revokes (5.2): register answers `403 {"detail":"node revoked"}` until
  `POST /api/nodes/{id}/approve`. Revoked nodes stay in `GET /api/nodes` with `revoked: true`, `revoked_at`.
- Downloads release their DB connection before streaming. Replica fallback downloads are hashed while
  streaming; the last chunk is held back so a mismatch aborts the response before completion (5.5).
- `GET /api/files/{id}/content` supports one `Range` (206/416, `Accept-Ranges`, `ETag` = `"sha256"`,
  `If-Range`) for the primary copy; the node fallback always serves 200 full.
- File content (`/api/files/{id}/content`, `/api/hdd/content`) always sends `X-Content-Type-Options: nosniff`
  and `Content-Security-Policy: sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; style-src 'unsafe-inline'`.
  `?inline=1` is honoured only for `application/pdf`, `text/plain`, `image/*` (except SVG), `audio/*`,
  `video/*`; anything else (HTML, XHTML, SVG, XML, unknown) is served as `Content-Disposition: attachment`.
- HDD: realpath must stay under realpath(`HC_HDD_PATH`) (symlink escapes → 403), dot-entries and
  `HC_HDD_HIDDEN` root entries hidden and refused (404, also via symlinks), names that are not valid
  UTF-8 skipped, never written.

## Replication internals (v1.1)

- Deleting a node blob (purge, queued delete, corrupt copy) and marking a replica `stored` after a PUT both
  hold `pg_advisory_xact_lock(hashtext('<node_id>:<sha256>'))`. Deleters re-check "still needed"
  (`stored` or `pending` rows with that sha on that node); the transfer re-checks with `HEAD` before
  `stored`.
- Purge deletes node blobs immediately when it can; otherwise (node offline/unreachable) it queues them in
  `pending_blob_deletes`, which the worker retries with backoff.
- Verify `ok:false` or a fallback mismatch → replicas `missing` + `DELETE` on the node; if that DELETE
  fails, `delete_before_put` makes the next transfer delete first.
- Node `503` (connection cap) on PUT is transient: no attempt counted, retry after `Retry-After`.

## Tests

```
backend/scripts/test.sh                 # unit + API tests against a throwaway postgres:17 container
backend/scripts/test.sh -m seaweed      # SeaweedFS filer integration test (runs chrislusf/seaweedfs)
cd backend && uv run ruff check .
```

`test.sh` starts `postgres:17` with a unique name on a random localhost port, runs pytest, and removes the
container on exit. Most tests use `LocalDirBlobStore` and a threaded fake node agent (`tests/fakenode.py`)
that implements contract §3 and rejects PUTs without `Content-Length` (or chunked).

SeaweedFS tested: `chrislusf/seaweedfs:latest` = version 4.59 (60e76eee9, linux/arm64),
digest `sha256:99e4fa17c0e5e449e75faa67957a6216b4c342f9c5ab868474c25d5f028c3aef`, run as
`weed server -filer`. Upload method: multipart `POST {filer}{prefix}/{id}` (field `file`), read with
streamed `GET`, delete with `DELETE` (404 tolerated), health = `GET /?limit=1` with `Accept: application/json`.
Pin that digest in compose.
