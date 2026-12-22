# Review log

How the prototype was built and checked: Opus agents wrote the code, Fable agents reviewed it independently, Opus agents fixed the findings, and every round was re-tested on the Multipass rehearsal.

## Round 1: build (2026-12-22)
Backend, worker, node agent, dashboard and deployment were built against `docs/architecture/02-api-contracts.md` v1. All 37 end-to-end checks passed on `hc-primary` with two simulated nodes.

## Round 2: independent review (Fable, 2 reviewers)
- **Backend and node agent:** 2 high, about 10 medium, plus lows.
  - Highs: a bit-rotted replica was re-marked "stored" forever; fallback downloads were not verified.
  - Mediums: failed replicas never retried; unauthenticated upload spooling; DB connections held during downloads; SSRF through a node's `base_url`; re-registration trusted blindly; purge races; deregistration undone by re-registering.
- **Frontend and deployment:** 1 high (HDD bind mount auto-created when the disk is absent), 7 medium (open redirect after login, upload spool on the root disk, `down -v` data-loss risk, UFW SSH lock-out, upload queue lost on navigation, no Range support, HDD permissions).
- Fixes are specified as contract amendments v1.1 (§5, items 1–12). Re-test: end-to-end 50/50.

## Round 3: fix verification (Fable)
Confirmed most fixes. Found regressions introduced by the fixes:
- **High:**
  - **H1:** the worker held DB locks across whole transfers, so revoke, purge and heartbeat hung and could exhaust the connection pool.
  - **H2:** request-size limits covered only uploads, so any JSON route could be sent a multi-GB body.
- **Medium:**
  - The deploy script stopped syncing `.env.example`.
  - Re-PUT and verify timeouts on slow nodes.
  - The only replica was deleted on a single-byte mismatch when the primary copy was lost.
  - An approved node vanished from the list.
  - The worker could not receive tuning settings.
- **Low:** over-replication on retry, DNS-rebinding gap, Dell UFW command, purge lock ordering.

Fixes: transfer leases (migration 0003; no lock held during network I/O), 1 MiB cap on non-upload bodies, size-scaled verify timeouts with back-off, keeping the only copy when the primary is unreadable, `awaiting_registration`, `deploy/tuning.env`, pinned resolved node IPs, and SSH connection reuse for the deploy scripts. Recorded as contract amendments v1.2 (§5, items 13–20).

## Final state (2026-12-23)
| Suite | Result |
|---|---|
| Backend unit/integration (`backend/scripts/test.sh`) | 198 passed |
| SeaweedFS integration (`-m seaweed`) | 4 passed |
| Node agent (Python 3.11 / 3.12 / 3.14) | 58 passed |
| Frontend lint, type check, production build | clean |
| ruff, shellcheck | clean |
| End-to-end on Multipass (`tests/e2e/run_e2e.py`) | 51/51, two consecutive runs |

## Known gaps (not yet built)
- No off-box backups (Restic, Phase 8). `deploy/scripts/backup-db.sh` dumps the database locally only.
- No metrics or alerts (Phase 9).
- No TLS; LAN-only HTTP. One admin account.
- Not yet run on the real Dell, HDD or phones (Phases 10–13). The Termux path and ADB option B are documented but untested.
