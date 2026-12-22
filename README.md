# HomeCloud

A self-hosted home cloud: a web dashboard and API on a Dell laptop (Ubuntu Server). It keeps managed files in SeaweedFS, browses an existing 1 TB HDD **read-only**, and keeps extra copies of every managed file on two phones that act as storage nodes.

- **Start here:** [`HomeCloud_Project_Context.md`](HomeCloud_Project_Context.md) (vision, roadmap, rules) and [`docs/README.md`](docs/README.md) (all docs and ADRs).
- **How it works:** [`docs/architecture/01-system-overview.md`](docs/architecture/01-system-overview.md)
- **API contract:** [`docs/architecture/02-api-contracts.md`](docs/architecture/02-api-contracts.md)

## Layout

| Path | What |
|---|---|
| `backend/` | FastAPI API + replication worker (Python 3.13, PostgreSQL, SeaweedFS). See `backend/README.md`. |
| `frontend/` | Next.js dashboard (Overview, Files, HDD, Nodes, Trash) |
| `node-agent/` | Storage node agent, Python stdlib only (Ubuntu/systemd now, Android/Termux later) |
| `deploy/` | Docker Compose stack (Caddy, frontend, backend, worker, Postgres, SeaweedFS) + scripts |
| `infra/multipass/` | Mac rehearsal environment: cloud-init for `hc-primary`, `hc-node1`, `hc-node2` |
| `tests/e2e/` | End-to-end test against a running deployment |
| `docs/` | Architecture, decisions (ADRs), environment, operations, hardware research |

## Mac rehearsal (Multipass)

```bash
# one-time: see docs/environment/06-multipass-setup-and-verification.md
infra/multipass/ssh-config.sh                 # refresh SSH config with instance IPs
deploy/scripts/deploy-dev.sh                  # sync + build + start the stack on hc-primary
deploy/scripts/deploy-nodes-dev.sh            # install/upgrade node agents on hc-node1/2
python3 tests/e2e/run_e2e.py                  # 37 end-to-end checks
```
Dashboard: `http://<hc-primary-ip>` (currently `http://192.168.252.8`). The admin password is in `~/homecloud/deploy/.env` on `hc-primary`.

## Tests

```bash
backend/scripts/test.sh                       # backend (throwaway Postgres in Docker)
backend/scripts/test.sh -m seaweed            # SeaweedFS integration
(cd node-agent && python3 -m unittest discover -s tests)
(cd frontend && npm run lint && npx tsc --noEmit && npm run build)
```

## Real deployment

[`docs/operations/dell-deployment.md`](docs/operations/dell-deployment.md): Dell install, read-only HDD inspection and mounting, deploying the stack, phones.
