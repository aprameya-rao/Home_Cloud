# HomeCloud node agent

The storage agent that runs on every replica node: the Ubuntu VMs that simulate the phones today,
and the Android phones (Termux, no root) later. It stores blobs content-addressed by SHA-256,
verifies every write, and registers and heartbeats with the primary.

- **Python 3.11+ standard library only.** No pip, no compilers; the same code runs under systemd
  and Termux.
- Contract: `docs/architecture/02-api-contracts.md` section 3 (served) and section 2 (called).
  Decisions: ADR-0003, ADR-0004, ADR-0005.

## How it works

```
 primary (backend/worker)                       node agent
 ------------------------                       -------------------------------------------
 POST /api/node-agent/register   <------------  on start, if no token in the state file
 POST /api/node-agent/heartbeat  <------------  every HC_HEARTBEAT_SECONDS (401 -> register again)
 PUT/GET/HEAD/DELETE /v1/blobs/{sha256}  ---->  <data_dir>/blobs/ab/cd/<sha256>
 POST /v1/blobs/{sha256}/verify          ---->  re-hash on disk
```

- The **node token** returned by registration authenticates both directions: the agent sends it on
  heartbeats, and the primary sends it as `Authorization: Bearer` on every `/v1` call except
  `/v1/health`. It is kept in a `0600` JSON state file outside the data dir.
- **PUT** requires `Content-Length` (chunked → `411`). Space is reserved before any byte is written
  (quota and free-space reserve, counting concurrent uploads), the body streams into
  `<data_dir>/tmp/` while being hashed, then it is fsynced and atomically renamed into place.
  Hash mismatch → `400` and the temp file is deleted; aborted uploads are cleaned up too.
  New fan-out directories (`blobs/ab/`, `blobs/ab/cd/`) are fsynced into their parents.
- **PUT of an existing blob** (contract §5.6): the agent re-hashes the **on-disk** copy. Intact →
  the body is still verified and discarded, `200`. Damaged (wrong content or size) → the verified
  body replaces it atomically, `201`. A repair only needs quota for the size difference.
- **Data dir marker:** the agent owns `<data_dir>` only if it contains `.homecloud-node`. An empty
  or missing dir is initialised (marker created); a dir with `blobs/` but no marker (deployments
  from before the marker) is adopted; any other non-empty dir is refused with exit code `2`, so a
  mistyped `HC_NODE_DATA_DIR` never has its `tmp/` emptied.
- On start the agent removes stale temp files and scans `blobs/` to compute `used_bytes` and
  `blob_count`; afterwards each blob's accounted size is tracked, so replacing or deleting a blob
  that changed on disk does not make `used_bytes` drift. A lock file prevents two agents from
  sharing one data dir.
- **Connection limits:** at most `HC_NODE_MAX_CONNECTIONS` (default 32) connections are served at
  once; beyond that a new connection waits up to 2 s for a slot, then gets
  `503 {"detail":"too many connections"}` with `Retry-After: 5`. A connection must send complete
  request headers within 30 s of going idle (idle keep-alive connections are closed then), and a
  body or blob download of N bytes must finish within 60 s + N / 64 KiB/s.
- The HTTP server keeps serving while the primary is down; registration retries with exponential
  backoff (max 60 s). If the primary answers register with `403 node revoked` (contract §5.2) the
  agent logs an error and retries only every 10–12 minutes until an admin re-approves the node. SIGTERM/SIGINT stop it gracefully (in-flight uploads get up to 10 s).

## Configuration

Environment variables, optionally loaded from `--env-file PATH` (`KEY=VALUE` lines; the real
environment wins over the file). See `deploy/agent.env.example`.

| Variable | Default | Meaning |
|---|---|---|
| `HC_NODE_NAME` | required | `^[a-z0-9][a-z0-9-]{0,62}$` |
| `HC_PRIMARY_URL` | required | e.g. `http://192.168.252.10` |
| `HC_NODE_ENROLL_TOKEN` | required | shared enrollment token (never logged) |
| `HC_NODE_DATA_DIR` | required | blob storage root |
| `HC_NODE_STATE_FILE` | `~/.local/state/homecloud-node/state.json` | node_id + node_token, `0600`; must not be inside the data dir |
| `HC_NODE_LISTEN` | `0.0.0.0:8700` | `HOST:PORT` (IPv4). On Termux a wildcard address is refused: use `127.0.0.1:8700` or the USB-tethering IP |
| `HC_NODE_MAX_CONNECTIONS` | `32` | concurrent HTTP connections (1–1024) |
| `HC_NODE_ADVERTISE_URL` | auto | `base_url` sent to the primary; default = local IP on the route to the primary + listen port |
| `HC_NODE_QUOTA_BYTES` | none | cap on stored bytes; binary suffixes `K/M/G/T` (`80G`, `1.5T`) |
| `HC_NODE_RESERVE_BYTES` | `256M` | minimum free space to leave on the filesystem |
| `HC_HEARTBEAT_SECONDS` | `10` | heartbeat interval |
| `HC_LOG_LEVEL` | `INFO` | `DEBUG` logs every request |

Exit codes: `0` normal stop, `1` runtime error (data dir locked/unusable, port in use), `2`
configuration error (including a data dir that is not a node data dir). `python3 -m hc_node_agent --env-file F --check-config` validates only.

## Run locally

```sh
cd node-agent
HC_NODE_NAME=dev-node HC_PRIMARY_URL=http://127.0.0.1:8080 HC_NODE_ENROLL_TOKEN=dev \
HC_NODE_DATA_DIR=/tmp/hc-node-data HC_NODE_RESERVE_BYTES=0 python3 -m hc_node_agent
```

## Tests

```sh
cd node-agent
python3 -m unittest discover -s tests -v       # HC_TEST_LOG=1 shows agent logs
shellcheck deploy/install-ubuntu.sh deploy/termux/start-hc-node-agent.sh
uvx ruff check .                                # optional
```

## Install on an Ubuntu node (systemd)

Copy the `node-agent/` directory to the node, then:

```sh
# Token on stdin (not visible in ps or sudo logs); prompts if stdin is a terminal:
sudo HC_NODE_NAME=hc-node1 HC_PRIMARY_URL=http://192.168.252.10 ./deploy/install-ubuntu.sh --token-stdin
# or from a root-owned 0600/0400 file, which you delete afterwards:
sudo HC_NODE_NAME=hc-node1 HC_NODE_ENROLL_TOKEN_FILE=/root/enroll.token ./deploy/install-ubuntu.sh
# or run without a token and edit /etc/hc-node-agent.env, then:
sudo systemctl restart hc-node-agent
journalctl -u hc-node-agent -f
curl http://<node-ip>:8700/v1/health
```

The installer is idempotent: it creates the `hcnode` system user, installs the code to
`/opt/hc-node-agent`, creates `/etc/hc-node-agent.env` (root, `0600`) only if missing, prepares
the data dir (default `/srv/hc-node/data`, on the loop-mounted `/srv/hc-node`) and
`/var/lib/hc-node-agent` (state), installs a hardened systemd unit, validates the config and
(re)starts the service. Re-running it upgrades the code and keeps env, state and data; a token
given with `--token-stdin` or `HC_NODE_ENROLL_TOKEN_FILE` replaces `HC_NODE_ENROLL_TOKEN` in an
existing env file. `HC_NODE_ENROLL_TOKEN=<token>` on the sudo command line still works but is
visible in `ps` and sudo's logs, so avoid it.

## Android (Termux)

See `deploy/termux/README.md`.
