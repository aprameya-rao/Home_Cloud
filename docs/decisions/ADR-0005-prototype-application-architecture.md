# ADR-0005 — Prototype Application Architecture

- **Status:** Accepted (2026-12-22)
- **Resolves:** Project Context open decisions D3 (node agent runtime) and D4 (authentication)
- **Related:** ADR-0004, `docs/architecture/02-api-contracts.md`

## Decisions

### Services (Docker Compose on the primary)

| Service | Image / build | Exposed |
|---|---|---|
| `caddy` | `caddy:2` | **Only published port**: `:80` (HTTP; TLS deferred to Phase 11) |
| `frontend` | `frontend/` (Next.js standalone) | internal `:3000` |
| `backend` | `backend/` (FastAPI + Uvicorn) | internal `:8000` |
| `worker` | same image as backend, `python -m app.worker` | none |
| `postgres` | `postgres:17` | internal only |
| `seaweedfs` | `chrislusf/seaweedfs` (`weed server -filer`) | internal only |

Caddy routes `/api/*` to `backend` and everything else to `frontend`, so the browser sees one origin.

**Redis is not included in the prototype.** The job queue is a PostgreSQL table claimed with `FOR UPDATE SKIP LOCKED`, which is durable, transactional and has no extra service. Login rate limiting is in-process. Add Redis when a concrete need appears (caching, multiple backend replicas).

### Backend
- Python 3.13, FastAPI, **synchronous SQLAlchemy 2.0** + psycopg 3, Alembic migrations, pydantic-settings, httpx.
- Storage access sits behind interfaces: `BlobStore` (SeaweedFS filer implementation, plus a local-directory implementation for tests) and `NodeClient`.

### Authentication (D4)
- Local accounts only. The first admin is created at startup from `HC_ADMIN_USERNAME` / `HC_ADMIN_PASSWORD` when there are no users.
- Passwords are hashed with **Argon2id** (`argon2-cffi`).
- Server-side sessions: a random 32-byte token goes in an `hc_session` cookie (`HttpOnly`, `SameSite=Strict`, `Secure` when `HC_COOKIE_SECURE=true`). Only the token's SHA-256 is stored in the DB. Sessions slide and expire after `HC_SESSION_TTL_HOURS` (default 168).
- CSRF defence: SameSite=Strict, plus mutating requests must carry the header `X-HomeCloud: 1`.
- Login throttling: 5 failures per (IP, username) per 5 minutes → 429.
- Audit log for login, logout, upload, rename/move, delete, restore, purge and node registration.

### Node agent (D3)
- **Python 3, standard library only.** It runs unchanged on Ubuntu (systemd) and Android Termux (`pkg install python`), with no compilers and no pip.
- HTTP server (`ThreadingHTTPServer`), with storage content-addressed by SHA-256 under a configured data directory.
- Trust: the node registers with a shared **enrollment token** (`HC_NODE_ENROLL_TOKEN`) and receives a per-node **node token**. The same bearer token authenticates both directions (node → primary heartbeats; primary → node blob calls). The primary must present the token when it calls a node, so it stores the token itself in PostgreSQL. That database is internal-only and the token is never returned by the API or logged. Incoming heartbeats are authenticated with a constant-time comparison. The node keeps the token in a `0600` state file outside its data directory. *(Corrected 2026-12-22: an earlier draft said "only a hash", which is impossible because the primary calls the node. Encrypting the token at rest is a Phase 11 option.)*
- TLS between primary and nodes is deferred to Phase 11. The links are private: vmnet in development, USB in production.

## Consequences
- One language (Python) for backend, worker and agent; shared protocol knowledge.
- The prototype has no TLS. It must stay on trusted links (Mac-only vmnet now; LAN + USB later) until Phase 11.
