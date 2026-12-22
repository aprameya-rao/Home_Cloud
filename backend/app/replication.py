"""Replica placement, reconciliation, transfer, verification and purge (contract sections 4, 5).

Concurrency rule for node blobs: anything that deletes a blob on a node, or that records a
blob as ``stored`` after a PUT, holds the transaction-scoped advisory lock for
``(node_id, sha256)`` (:func:`lock_blob`). Deleters re-check "still needed" (``stored`` *or*
``pending`` rows of any file with that sha on that node) under the lock; the transfer path
re-checks the blob with ``HEAD`` under the lock before marking it ``stored``.

Transfers never hold a transaction (row lock or advisory lock) across the node ``PUT``: the
worker claims a pending row with a lease (``claim_token``/``claimed_until``) in a short
transaction, pushes the bytes with no transaction open, then completes in a second short
transaction that re-locks the row and checks the lease is still its own and the row still
wants the blob. If it no longer does (purged, revoked), a node-blob delete is queued.

Lock order: replica rows, then blob locks.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import ColumnElement, and_, case, func, literal, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, aliased, sessionmaker

from .blobstore import BlobNotFound, BlobStore, BlobStoreError
from .config import Settings
from .db import is_lock_timeout, set_lock_timeout
from .models import (
    ACTIVE_REPLICA_STATUSES,
    FAILED,
    MISSING,
    PENDING,
    STORED,
    File,
    Node,
    PendingBlobDelete,
    Replica,
    utcnow,
)
from .nodeclient import NodeClientFactory, NodeUnavailable, PutResult

log = logging.getLogger(__name__)

MAX_BACKOFF_SECONDS = 600
# A failed replica is retried early once the node's headroom grew by max(file size, this).
FAILED_RETRY_HEADROOM_STEP = 64 * 1024 * 1024
# Transfer lease: generous, assuming at least this throughput. An expired lease only lets
# another worker claim the row again; completion always checks the claim token.
LEASE_MIN_BYTES_PER_SECOND = 256 * 1024
LEASE_SLACK_SECONDS = 120
# HEAD after PUT runs under the blob lock: keep it short.
HEAD_TIMEOUT_SECONDS = 10.0
DEFAULT_LOCK_TIMEOUT_SECONDS = 5.0
# Node rejections that will not change on a timer (the bytes or request are refused).
TRANSIENT_4XX = (408, 409, 425, 429)


# --------------------------------------------------------------------------- node state


def online_cutoff(settings: Settings, now: datetime | None = None) -> datetime:
    return (now or utcnow()) - timedelta(seconds=settings.node_offline_after_seconds)


def node_active_clause() -> ColumnElement[bool]:
    """Registered and not revoked (may be offline)."""
    return and_(Node.deregistered_at.is_(None), Node.revoked_at.is_(None))


def node_online_clause(settings: Settings, now: datetime | None = None) -> ColumnElement[bool]:
    return and_(
        node_active_clause(),
        Node.status == "online",
        Node.last_seen_at >= online_cutoff(settings, now),
    )


def node_is_online(node: Node, settings: Settings, now: datetime | None = None) -> bool:
    return (
        node.deregistered_at is None
        and node.revoked_at is None
        and node.status == "online"
        and node.last_seen_at >= online_cutoff(settings, now)
    )


def node_headroom(node: Node) -> int:
    if node.quota_bytes is None:
        return node.free_bytes
    return min(node.free_bytes, node.quota_bytes - node.used_bytes)


def _headroom_sql():
    return case(
        (Node.quota_bytes.is_(None), Node.free_bytes),
        else_=func.least(Node.free_bytes, Node.quota_bytes - Node.used_bytes),
    )


def mark_offline(session: Session, settings: Settings) -> int:
    res = session.execute(
        update(Node)
        .where(Node.status == "online", Node.last_seen_at < online_cutoff(settings))
        .values(status="offline")
    )
    session.commit()
    if res.rowcount:
        log.info("marked %d node(s) offline", res.rowcount)
    return res.rowcount or 0


def lock_blob(session: Session, node_id: uuid.UUID, sha256: str) -> None:
    """Transaction-scoped advisory lock serialising deletes/stores of one node blob."""
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"{node_id}:{sha256}"}
    )


def blob_still_needed(
    session: Session, node_id: uuid.UUID, sha256: str, exclude_file: uuid.UUID | None = None
) -> bool:
    stmt = (
        select(func.count(Replica.id))
        .join(File, File.id == Replica.file_id)
        .where(
            Replica.node_id == node_id,
            Replica.status.in_((STORED, PENDING)),
            File.sha256 == sha256,
        )
    )
    if exclude_file is not None:
        stmt = stmt.where(File.id != exclude_file)
    return bool(session.scalar(stmt))


# --------------------------------------------------------------------------- placement


def _candidate_nodes(session: Session, settings: Settings, file_id: uuid.UUID) -> list[Node]:
    """Online nodes with no pending/stored/failed replica row for this file, most free first."""
    taken = select(Replica.node_id).where(
        Replica.file_id == file_id, Replica.status.in_((PENDING, STORED, FAILED))
    )
    return list(
        session.scalars(
            select(Node)
            .where(node_online_clause(settings), Node.id.not_in(taken))
            .order_by(Node.free_bytes.desc(), Node.name)
        )
    )


def _repend(row: Replica, now: datetime) -> None:
    row.status = PENDING
    row.attempts = 0
    row.last_error = None
    row.next_attempt_at = None
    row.fail_headroom_bytes = None
    row.fail_permanent = False
    row.claim_token = None
    row.claimed_until = None
    row.verify_failures = 0
    row.verify_next_at = None
    row.updated_at = now


def _add_replicas(
    session: Session, file: File, nodes: list[Node], wanted: int,
    existing: dict[uuid.UUID, Replica] | None = None,
) -> int:
    added = 0
    if existing is None:
        existing = {
            r.node_id: r
            for r in session.scalars(select(Replica).where(Replica.file_id == file.id))
        }
    now = utcnow()
    for node in nodes:
        if added >= wanted:
            break
        row = existing.get(node.id)
        if row is None:
            session.add(Replica(file_id=file.id, node_id=node.id, status=PENDING))
        elif row.status == MISSING:
            _repend(row, now)
        else:
            continue
        added += 1
    return added


def place_new_file(session: Session, settings: Settings, file: File) -> int:
    """Create pending replica rows for a freshly uploaded file (caller commits)."""
    if settings.replication_target <= 0:
        return 0
    return _add_replicas(
        session, file, _candidate_nodes(session, settings, file.id), settings.replication_target
    )


def _active_count_subquery():
    return (
        select(func.count(Replica.id))
        .join(Node, Node.id == Replica.node_id)
        .where(
            Replica.file_id == File.id,
            Replica.status.in_(ACTIVE_REPLICA_STATUSES),
            node_active_clause(),
        )
        .scalar_subquery()
    )


def revive_failed(session: Session, settings: Settings) -> int:
    """Re-pend failed replicas whose retry time has come or whose node gained headroom (5.4).

    Only as many as the file still needs: a file that already has ``HC_REPLICATION_TARGET``
    active replicas elsewhere gets no retry, and its due failed rows are dropped (superseded).
    Permanently rejected rows (``fail_permanent``) are not retried on the timer, only when
    the node's headroom grows, it re-registers, or an admin asks.
    """
    now = utcnow()
    target = settings.replication_target
    grown = _headroom_sql() >= Replica.fail_headroom_bytes + func.greatest(
        File.size, FAILED_RETRY_HEADROOM_STEP
    )
    r2, n2 = aliased(Replica), aliased(Node)
    active = (
        select(func.count(r2.id))
        .join(n2, n2.id == r2.node_id)
        .where(
            r2.file_id == Replica.file_id,
            r2.status.in_(ACTIVE_REPLICA_STATUSES),
            n2.deregistered_at.is_(None),
            n2.revoked_at.is_(None),
        )
        .scalar_subquery()
    )
    rows = session.execute(
        select(Replica.id, Replica.file_id, active)
        .join(Node, Node.id == Replica.node_id)
        .join(File, File.id == Replica.file_id)
        .where(
            Replica.status == FAILED,
            File.deleted_at.is_(None),
            node_online_clause(settings, now),
            or_(
                and_(
                    Replica.fail_permanent.is_(False),
                    or_(Replica.next_attempt_at.is_(None), Replica.next_attempt_at <= now),
                ),
                and_(Replica.fail_headroom_bytes.is_not(None), grown),
            ),
        )
        .order_by(Replica.file_id, Node.free_bytes.desc(), Node.name)
    ).all()
    revive: list[uuid.UUID] = []
    superseded: list[uuid.UUID] = []
    used: dict[uuid.UUID, int] = {}
    for rid, fid, have in rows:
        if have + used.get(fid, 0) < target:
            revive.append(rid)
            used[fid] = used.get(fid, 0) + 1
        elif have >= target:
            superseded.append(rid)
        # else: the file's need is covered by rows revived just now; keep this one failed.
    if revive:
        session.execute(
            update(Replica)
            .where(Replica.id.in_(revive))
            .values(status=PENDING, attempts=0, next_attempt_at=None, fail_headroom_bytes=None,
                    fail_permanent=False, claim_token=None, claimed_until=None, updated_at=now)
            .execution_options(synchronize_session=False)
        )
        log.info("reconcile: retrying %d failed replica(s)", len(revive))
    if superseded:
        session.execute(
            Replica.__table__.delete().where(
                Replica.id.in_(superseded), Replica.status == FAILED
            )
        )
        log.info("reconcile: dropped %d superseded failed replica(s)", len(superseded))
    return len(revive)


def reconcile(session: Session, settings: Settings, batch: int = 500) -> int:
    """Add pending rows for live files with fewer active replicas than the target.

    Only files that have at least one candidate node are selected (in SQL), so files that
    cannot be placed anywhere never starve the others. Constant number of queries per call.
    """
    target = settings.replication_target
    if target <= 0:
        return 0
    revived = revive_failed(session, settings)
    now = utcnow()
    taken = (
        select(Replica.id)
        .where(
            Replica.file_id == File.id,
            Replica.node_id == Node.id,
            Replica.status.in_((PENDING, STORED, FAILED)),
        )
        .correlate(File, Node)
    )
    candidate = (
        select(Node.id)
        .where(node_online_clause(settings, now), ~taken.exists())
        .correlate(File)
        .exists()
    )
    files = list(
        session.scalars(
            select(File)
            .where(File.deleted_at.is_(None), _active_count_subquery() < target, candidate)
            .order_by(File.created_at)
            .limit(batch)
        )
    )
    added = 0
    if files:
        nodes = list(
            session.scalars(
                select(Node)
                .where(node_online_clause(settings, now))
                .order_by(Node.free_bytes.desc(), Node.name)
            )
        )
        rows: dict[uuid.UUID, dict[uuid.UUID, Replica]] = {}
        for r in session.scalars(
            select(Replica).where(Replica.file_id.in_([f.id for f in files]))
        ):
            rows.setdefault(r.file_id, {})[r.node_id] = r
        active_nodes = {n.id for n in session.scalars(select(Node).where(node_active_clause()))}
        for f in files:
            existing = rows.get(f.id, {})
            have = sum(
                1 for r in existing.values()
                if r.status in ACTIVE_REPLICA_STATUSES and r.node_id in active_nodes
            )
            need = target - have
            if need <= 0:
                continue
            cands = [
                n for n in nodes
                if existing.get(n.id) is None or existing[n.id].status == MISSING
            ]
            added += _add_replicas(session, f, cands, need, existing)
    session.commit()
    if added:
        log.info("reconcile: added %d pending replica(s)", added)
    return added + revived


def request_replication(session: Session, file: File) -> int:
    """Admin: re-pend this file's failed/missing replicas on active nodes now (caller commits)."""
    now = utcnow()
    n = 0
    for r in file.replicas:
        if r.status in (FAILED, MISSING) and r.node.deregistered_at is None \
                and r.node.revoked_at is None:
            _repend(r, now)
            n += 1
    return n


# --------------------------------------------------------------------------- transfers


def _backoff(attempts: int, settings: Settings) -> timedelta:
    base = max(settings.worker_interval_seconds, 1.0)
    return timedelta(seconds=min(base * (2 ** max(attempts - 1, 0)), MAX_BACKOFF_SECONDS))


def _record_error(
    replica: Replica, settings: Settings, message: str, final: bool = False,
    node: Node | None = None, permanent: bool = False,
) -> None:
    now = utcnow()
    replica.attempts += 1
    replica.last_error = message[:1000]
    replica.updated_at = now
    if final or permanent or replica.attempts >= settings.replica_max_attempts:
        replica.status = FAILED
        replica.fail_permanent = permanent
        replica.next_attempt_at = now + timedelta(seconds=settings.replica_failed_retry_seconds)
        replica.fail_headroom_bytes = node_headroom(node) if node is not None else None
    else:
        replica.next_attempt_at = now + _backoff(replica.attempts, settings)


def _lease_seconds(settings: Settings, size: int) -> float:
    one_try = (settings.node_connect_timeout_seconds + settings.node_timeout_seconds
               + size / LEASE_MIN_BYTES_PER_SECOND)
    return 2 * one_try + LEASE_SLACK_SECONDS


@dataclass
class _Claim:
    replica_id: uuid.UUID
    token: uuid.UUID
    file_id: uuid.UUID
    sha256: str
    size: int
    node: Node  # detached snapshot (base_url, token) used for the PUT


@dataclass
class _PushResult:
    error: str | None = None  # primary copy problem; nothing was sent
    unreachable: str | None = None  # network error talking to the node
    put: PutResult | None = None
    attempted: bool = False  # bytes may have reached the node


def _eligible_pending(settings: Settings, now: datetime):
    return (
        select(Replica)
        .join(Node, Node.id == Replica.node_id)
        .join(File, File.id == Replica.file_id)
        .where(
            Replica.status == PENDING,
            or_(Replica.next_attempt_at.is_(None), Replica.next_attempt_at <= now),
            or_(Replica.claimed_until.is_(None), Replica.claimed_until < now),
            File.deleted_at.is_(None),
            node_online_clause(settings, now),
        )
    )


def _claim(
    factory: sessionmaker[Session], settings: Settings, node_id: uuid.UUID,
    done: list[uuid.UUID],
) -> _Claim | None:
    """Lease one eligible pending replica on ``node_id`` (short transaction)."""
    with factory() as session:
        now = utcnow()
        stmt = (
            _eligible_pending(settings, now)
            .where(Replica.node_id == node_id)
            .order_by(Replica.created_at)
            .limit(1)
            .with_for_update(of=Replica, skip_locked=True)
        )
        if done:
            stmt = stmt.where(Replica.id.not_in(done))
        replica = session.scalars(stmt).first()
        if replica is None:
            session.rollback()
            return None
        done.append(replica.id)
        file = session.get(File, replica.file_id)
        node = session.get(Node, replica.node_id)
        token = uuid.uuid4()
        replica.claim_token = token
        replica.claimed_until = now + timedelta(seconds=_lease_seconds(settings, file.size))
        claim = _Claim(replica.id, token, file.id, file.sha256, file.size, node)
        session.commit()
        session.expunge(node)
        return claim


def _push(claim: _Claim, blobstore: BlobStore, client_factory: NodeClientFactory
          ) -> _PushResult:
    """Stream the primary copy to the node. No database transaction is open here."""
    try:
        reader = blobstore.open(str(claim.file_id))
    except BlobNotFound:
        return _PushResult(error="primary copy missing")
    except BlobStoreError as e:
        return _PushResult(error=f"primary copy unreadable: {e}")
    try:
        with client_factory(claim.node) as client:
            put = client.put_blob(claim.sha256, reader.iter_chunks(), claim.size)
    except NodeUnavailable as e:
        return _PushResult(unreachable=f"node unreachable: {e}", attempted=True)
    finally:
        reader.close()
    return _PushResult(put=put, attempted=True)


def _finish(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    claim: _Claim, push: _PushResult,
) -> tuple[str, bool]:
    """Record the outcome of a push (short transaction). Returns (status, unreachable)."""
    node_id, sha = claim.node.id, claim.sha256
    with factory() as session:
        replica = session.scalars(
            select(Replica).where(Replica.id == claim.replica_id).with_for_update(of=Replica)
        ).first()
        ours = replica is not None and replica.claim_token == claim.token
        if ours:
            replica.claim_token = None
            replica.claimed_until = None
        if not ours or replica.status != PENDING:
            # Purged, revoked or re-claimed meanwhile. If nothing wants the blob on this
            # node any more, make sure what we may have written there is removed.
            if push.attempted:
                lock_blob(session, node_id, sha)
                if not blob_still_needed(session, node_id, sha):
                    _enqueue_delete(session, node_id, sha,
                                    "transfer completed after the replica was dropped")
            session.commit()
            return ("dropped" if replica is None else replica.status), False
        node = session.get(Node, node_id)
        unreachable = False
        now = utcnow()
        result = push.put
        if push.error is not None:
            _record_error(replica, settings, push.error, node=node)
        elif push.unreachable is not None:
            _record_error(replica, settings, push.unreachable, node=node)
            unreachable = True
        elif result.status_code in (200, 201):
            # Serialise with purge/verify deleters, then make sure the blob survived.
            lock_blob(session, node_id, sha)
            try:
                with client_factory(node) as client:
                    present = client.head_blob(
                        sha, timeout=min(settings.node_timeout_seconds, HEAD_TIMEOUT_SECONDS))
            except NodeUnavailable as e:
                _record_error(replica, settings, f"HEAD after PUT failed: {e}", node=node)
                unreachable = True
            else:
                if present != claim.size:
                    _record_error(replica, settings,
                                  "blob not present after PUT (concurrent delete)", node=node)
                else:
                    replica.status = STORED
                    replica.last_error = None
                    replica.next_attempt_at = None
                    replica.fail_headroom_bytes = None
                    replica.fail_permanent = False
                    replica.verify_priority = False
                    replica.verify_failures = 0
                    replica.verify_next_at = None
                    replica.verified_at = now
                    replica.verify_attempted_at = now
                    replica.updated_at = now
        elif result.status_code == 503:
            # Node at its connection cap: transient. No attempt counted, short delay.
            delay = min(max(result.retry_after or 5.0, 1.0), 60.0)
            replica.last_error = f"node busy (HTTP 503); retrying in {delay:.0f}s"
            replica.next_attempt_at = now + timedelta(seconds=delay)
            replica.updated_at = now
            unreachable = True  # skip this node for the rest of the round
        elif result.status_code == 507:
            _record_error(
                replica, settings, f"node rejected blob: HTTP 507 {result.detail}",
                final=True, node=node,
            )
        elif 400 <= result.status_code < 500 and result.status_code not in TRANSIENT_4XX:
            _record_error(
                replica, settings,
                f"node rejected blob: HTTP {result.status_code} {result.detail}",
                node=node, permanent=True,
            )
        else:
            _record_error(replica, settings,
                          f"node returned HTTP {result.status_code} {result.detail}", node=node)
        status = replica.status
        session.commit()
        return status, unreachable


def _process_one(
    factory: sessionmaker[Session], settings: Settings, blobstore: BlobStore,
    client_factory: NodeClientFactory, node_id: uuid.UUID, done: list[uuid.UUID],
) -> tuple[bool, bool]:
    """Claim and transfer one pending replica on ``node_id``. Returns (processed, unreachable)."""
    claim = _claim(factory, settings, node_id, done)
    if claim is None:
        return False, False
    try:
        push = _push(claim, blobstore, client_factory)
        status, unreachable = _finish(factory, settings, client_factory, claim, push)
    except Exception:
        log.exception("replica %s: unexpected error", claim.replica_id)
        _bump_after_crash(factory, settings, claim.replica_id, claim.token)
        return True, False
    log.info("replica %s file=%s node=%s -> %s", claim.replica_id, claim.file_id,
             claim.node.name, status)
    return True, unreachable


def process_pending(
    factory: sessionmaker[Session], settings: Settings, blobstore: BlobStore,
    client_factory: NodeClientFactory, limit: int = 20,
    should_stop: Callable[[], bool] = lambda: False,
) -> int:
    """Transfer up to ``limit`` pending replicas, round-robin across nodes.

    Rows are leased (claimed with ``FOR UPDATE SKIP LOCKED`` in a short transaction; the PUT
    runs with no transaction open). A node is dropped from this call's
    rotation when it is unreachable or has used ``HC_WORKER_NODE_BUDGET_SECONDS``, so one
    slow or stalled node cannot hold up transfers to the others.
    """
    with factory() as session:
        rows = session.execute(
            _eligible_pending(settings, utcnow())
            .with_only_columns(Replica.node_id, func.min(Replica.created_at))
            .group_by(Replica.node_id)
            .order_by(func.min(Replica.created_at))
        ).all()
    rotation = deque(r[0] for r in rows)
    spent: dict[uuid.UUID, float] = {}
    done: list[uuid.UUID] = []
    count = 0
    while rotation and count < limit and not should_stop():
        nid = rotation.popleft()
        started = time.monotonic()
        processed, unreachable = _process_one(
            factory, settings, blobstore, client_factory, nid, done
        )
        if not processed:
            continue
        count += 1
        spent[nid] = spent.get(nid, 0.0) + time.monotonic() - started
        if unreachable:
            log.info("node %s unreachable; skipping its other transfers this round", nid)
        elif spent[nid] < settings.worker_node_budget_seconds:
            rotation.append(nid)
    return count


def _bump_after_crash(
    factory: sessionmaker[Session], settings: Settings, rid: uuid.UUID, token: uuid.UUID,
) -> None:
    try:
        with factory() as session:
            r = session.scalars(
                select(Replica).where(Replica.id == rid).with_for_update(of=Replica)
            ).first()
            if r is not None and r.status == PENDING and r.claim_token == token:
                r.claim_token = None
                r.claimed_until = None
                _record_error(r, settings, "internal error during transfer")
            session.commit()
    except Exception:
        log.exception("replica %s: could not record error", rid)


# --------------------------------------------------------------------------- verification


def _rows_for_blob(node_id: uuid.UUID, sha256: str, statuses: tuple[str, ...],
                   wait: bool = False):
    """UPDATE for the replica rows of one node blob.

    By default rows locked by another transaction are skipped (bookkeeping only). With
    ``wait`` they are waited for (bounded by the caller's ``lock_timeout``): used when a row
    must not stay ``stored``. Callers using ``wait`` must not hold the blob lock.
    """
    ids = (
        select(Replica.id)
        .join(File, File.id == Replica.file_id)
        .where(Replica.node_id == node_id, Replica.status.in_(statuses), File.sha256 == sha256)
        .order_by(Replica.id)
        .with_for_update(of=Replica, skip_locked=not wait)
    )
    return update(Replica).where(Replica.id.in_(ids)).execution_options(
        synchronize_session=False
    )


def _lock_timeout(settings: Settings | None) -> float:
    return settings.lock_timeout_seconds if settings is not None else DEFAULT_LOCK_TIMEOUT_SECONDS


def _mark_missing(
    factory: sessionmaker[Session], settings: Settings | None, node_id: uuid.UUID,
    sha256: str, reason: str,
) -> bool:
    """Mark every stored row of this node blob missing, waiting for locked rows. False if a
    lock could not be had in time (the rows stay stored; the next verify retries)."""
    now = utcnow()
    with factory() as session:
        set_lock_timeout(session, _lock_timeout(settings))
        try:
            session.execute(
                _rows_for_blob(node_id, sha256, (STORED,), wait=True).values(
                    status=MISSING, last_error=reason[:1000], verify_priority=False,
                    verify_failures=0, verify_next_at=None, verify_attempted_at=now,
                    updated_at=now)
            )
            session.commit()
        except OperationalError as e:
            session.rollback()
            if not is_lock_timeout(e):
                raise
            log.warning("node %s: blob %s: replica rows busy; will retry (%s)", node_id,
                        sha256, reason)
            return False
    return True


def primary_readable(factory: sessionmaker[Session], blobstore: BlobStore | None,
                     sha256: str) -> bool:
    """True if some file with this content has a readable primary copy of the right size."""
    if blobstore is None:
        return False
    with factory() as session:
        files = session.execute(select(File.id, File.size).where(File.sha256 == sha256)).all()
    for fid, size in files:
        try:
            reader = blobstore.open(str(fid))
        except BlobStoreError:
            continue
        try:
            if reader.size == size:
                return True
        finally:
            reader.close()
    return False


def mark_corrupt(
    factory: sessionmaker[Session], client_factory: NodeClientFactory,
    node_id: uuid.UUID, sha256: str, reason: str,
    blobstore: BlobStore | None = None, settings: Settings | None = None,
) -> None:
    """The node's copy of ``sha256`` is corrupt: mark its replicas missing (5.5, v1.2).

    The node copy is deleted only while the primary copy is readable (so a repair is
    possible); otherwise it is kept as possibly partly recoverable data. Re-pending is left
    to reconciliation; the node agent replaces a damaged copy on the next PUT (5.6). A
    failed DELETE is queued in ``pending_blob_deletes``.
    """
    if not _mark_missing(factory, settings, node_id, sha256, reason):
        return
    log.warning("node %s: blob %s is corrupt (%s); marked missing", node_id, sha256, reason)
    if not primary_readable(factory, blobstore, sha256):
        log.warning("node %s: blob %s: primary copy not readable; keeping the node copy",
                    node_id, sha256)
        return
    with factory() as session:
        set_lock_timeout(session, _lock_timeout(settings))
        lock_blob(session, node_id, sha256)
        if blob_still_needed(session, node_id, sha256):
            # A pending transfer will re-PUT it, and the agent repairs on PUT (5.6).
            session.commit()
            return
        node = session.get(Node, node_id)
        if node is None:
            session.commit()
            return
        try:
            with client_factory(node) as client:
                client.delete_blob(sha256)
        except (NodeUnavailable, ValueError) as e:
            log.warning("could not delete corrupt blob %s on %s (queued): %s", sha256,
                        node.name, e)
            _enqueue_delete(session, node_id, sha256, f"corrupt copy: {e}")
        session.commit()


def _verify_blob(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    node_id: uuid.UUID, sha256: str, size: int = 0, blobstore: BlobStore | None = None,
) -> bool:
    """Verify one node blob; updates every stored row of that (node, sha). True if checked."""
    with factory() as session:
        node = session.get(Node, node_id)
        session.expunge_all()
    if node is None:
        return False
    now = utcnow()
    try:
        with client_factory(node) as client:
            result = client.verify_blob(sha256, size)
    except Exception as e:  # unreachable/timeout/bad response: back off, advance the sample
        if not isinstance(e, NodeUnavailable):
            log.exception("verify %s on %s: unexpected error", sha256, node.name)
        else:
            log.info("verify %s on %s: node unreachable (%s)", sha256, node.name, e)
        base = max(settings.worker_interval_seconds, 1.0)
        delay = func.least(base * func.power(2, Replica.verify_failures + 1), MAX_BACKOFF_SECONDS)
        with factory() as session:
            session.execute(
                _rows_for_blob(node_id, sha256, (STORED,)).values(
                    verify_attempted_at=now,
                    verify_failures=Replica.verify_failures + 1,
                    verify_next_at=literal(now) + func.make_interval(0, 0, 0, 0, 0, 0, delay),
                )
            )
            session.commit()
        return False
    if result is not None and result.get("ok") is False:
        mark_corrupt(factory, client_factory, node_id, sha256, "verify: hash mismatch",
                     blobstore=blobstore, settings=settings)
        return True
    if result is None:
        if _mark_missing(factory, settings, node_id, sha256, "verify: blob absent"):
            log.warning("node %s: blob %s is absent; marked missing", node.name, sha256)
        return True
    with factory() as session:
        session.execute(
            _rows_for_blob(node_id, sha256, (STORED,)).values(
                verified_at=now, verify_attempted_at=now, verify_priority=False,
                verify_failures=0, verify_next_at=None)
        )
        session.commit()
    return True


def _verify_rows(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    where: list, limit: int, blobstore: BlobStore | None = None,
) -> int:
    now = utcnow()
    with factory() as session:
        rows = session.execute(
            select(Replica.node_id, File.sha256, File.size)
            .join(Node, Node.id == Replica.node_id)
            .join(File, File.id == Replica.file_id)
            .where(
                Replica.status == STORED, node_online_clause(settings, now),
                or_(Replica.verify_next_at.is_(None), Replica.verify_next_at <= now),
                *where,
            )
            .order_by(
                Replica.verify_priority.desc(),
                Replica.verify_attempted_at.asc().nulls_first(),
                func.random(),
            )
            .limit(limit)
        ).all()
    seen: set[tuple[uuid.UUID, str]] = set()
    checked = 0
    for node_id, sha, size in rows:
        if (node_id, sha) in seen:
            continue
        seen.add((node_id, sha))
        if _verify_blob(factory, settings, client_factory, node_id, sha, size, blobstore):
            checked += 1
    return checked


def verify_sample(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    blobstore: BlobStore | None = None,
) -> int:
    """Re-hash a sample of stored replicas on online nodes (priority ones first).

    ``blobstore`` lets a corrupt node copy be deleted when the primary copy is readable.
    """
    if settings.verify_sample_size <= 0:
        return 0
    return _verify_rows(factory, settings, client_factory, [], settings.verify_sample_size,
                        blobstore)


def verify_priority(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    blobstore: BlobStore | None = None,
) -> int:
    """Verify replicas flagged for priority re-verification (contract 5.3); every tick.

    Rows whose last verify timed out are retried with exponential back-off, not every tick.
    """
    return _verify_rows(factory, settings, client_factory, [Replica.verify_priority.is_(True)],
                        settings.verify_priority_batch, blobstore)


def flag_node_for_reverify(session: Session, node_id: uuid.UUID) -> int:
    res = session.execute(
        update(Replica)
        .where(Replica.node_id == node_id, Replica.status == STORED,
               Replica.verify_priority.is_(False))
        .values(verify_priority=True)
        .execution_options(synchronize_session=False)
    )
    return res.rowcount or 0


def on_reregister(session: Session, node: Node) -> None:
    """A new token for an existing node: re-verify its replicas, retry its failures (5.3, 5.4)."""
    flag_node_for_reverify(session, node.id)
    session.execute(
        update(Replica)
        .where(Replica.node_id == node.id, Replica.status == STORED)
        .values(verify_failures=0, verify_next_at=None)
        .execution_options(synchronize_session=False)
    )
    session.execute(
        update(Replica)
        .where(Replica.node_id == node.id, Replica.status == FAILED)
        .values(next_attempt_at=utcnow(), fail_permanent=False)
        .execution_options(synchronize_session=False)
    )


def check_blob_count(session: Session, node: Node, blob_count: int) -> bool:
    """Heartbeat: far fewer blobs than stored replicas expect -> priority re-verify."""
    expected = session.scalar(
        select(func.count(func.distinct(File.sha256)))
        .join(Replica, Replica.file_id == File.id)
        .where(Replica.node_id == node.id, Replica.status == STORED)
    ) or 0
    if expected - blob_count > max(2, expected // 20):
        n = flag_node_for_reverify(session, node.id)
        if n:
            log.warning("node %s reports %d blobs but %d are expected; re-verifying %d replica(s)",
                        node.name, blob_count, expected, n)
        return True
    return False


# --------------------------------------------------------------------------- purge


def _enqueue_delete(session: Session, node_id: uuid.UUID, sha256: str, error: str) -> None:
    session.execute(
        pg_insert(PendingBlobDelete)
        .values(node_id=node_id, sha256=sha256, last_error=error[:1000], attempts=0,
                created_at=utcnow())
        .on_conflict_do_nothing(constraint="uq_pending_blob_deletes_node_sha")
    )


def purge_node_blobs(
    session: Session, file: File, client_factory: NodeClientFactory,
    settings: Settings | None = None,
) -> list[str]:
    """Delete this file's node blobs that no other file still needs (caller commits).

    Holds the blob lock for each (node, sha) until the caller commits. Blobs that cannot be
    deleted now are queued in ``pending_blob_deletes`` for the worker. Returns warnings.
    """
    warnings: list[str] = []
    # Lock order everywhere: replica rows, then blob locks (the transfer path does the same).
    # Blob locks are taken in node-id order so concurrent purges cannot deadlock.
    session.execute(
        select(Replica.id).where(Replica.file_id == file.id).order_by(Replica.id)
        .with_for_update()
    )
    for r in sorted(file.replicas, key=lambda r: str(r.node_id)):
        node = r.node
        lock_blob(session, node.id, file.sha256)
        if blob_still_needed(session, node.id, file.sha256, exclude_file=file.id):
            continue
        if node.deregistered_at is not None or node.revoked_at is not None:
            # Revoked: no token to call it with. Queue the delete for when it is approved
            # and back online.
            _enqueue_delete(session, node.id, file.sha256, "node revoked at purge")
            continue
        if settings is not None and not node_is_online(node, settings):
            _enqueue_delete(session, node.id, file.sha256, "node offline at purge")
            warnings.append(f"node {node.name}: offline; delete queued")
            continue
        try:
            with client_factory(node) as client:
                client.delete_blob(file.sha256)
        except (NodeUnavailable, ValueError) as e:
            _enqueue_delete(session, node.id, file.sha256, str(e))
            warnings.append(f"node {node.name}: {e}; delete queued")
            log.warning("purge %s: could not delete blob on %s (queued): %s", file.id,
                        node.name, e)
    return warnings


def process_blob_deletes(
    factory: sessionmaker[Session], settings: Settings, client_factory: NodeClientFactory,
    limit: int = 50,
) -> int:
    """Retry queued node-blob deletions (purge tombstones). Returns the number resolved."""
    now = utcnow()
    with factory() as session:
        ids = session.scalars(
            select(PendingBlobDelete.id)
            .join(Node, Node.id == PendingBlobDelete.node_id)
            .where(
                node_online_clause(settings, now),
                or_(PendingBlobDelete.next_attempt_at.is_(None),
                    PendingBlobDelete.next_attempt_at <= now),
            )
            .order_by(PendingBlobDelete.created_at)
            .limit(limit)
        ).all()
    resolved = 0
    for pid in ids:
        with factory() as session:
            t = session.scalars(
                select(PendingBlobDelete).where(PendingBlobDelete.id == pid)
                .with_for_update(skip_locked=True)
            ).first()
            if t is None:
                session.rollback()
                continue
            lock_blob(session, t.node_id, t.sha256)
            if blob_still_needed(session, t.node_id, t.sha256):
                session.delete(t)
                session.commit()
                resolved += 1
                continue
            node = session.get(Node, t.node_id)
            try:
                with client_factory(node) as client:
                    client.delete_blob(t.sha256)
            except (NodeUnavailable, ValueError) as e:
                t.attempts += 1
                t.last_error = str(e)[:1000]
                t.next_attempt_at = utcnow() + _backoff(t.attempts, settings)
                session.commit()
                continue
            session.delete(t)
            session.commit()
            resolved += 1
            log.info("deleted queued blob %s on node %s", t.sha256, node.name)
    return resolved


# --------------------------------------------------------------------------- nodes


def revoke_node(session: Session, node: Node) -> None:
    """DELETE /api/nodes/{id}: deregister and revoke until an admin approves (5.2)."""
    now = utcnow()
    node.deregistered_at = now
    node.revoked_at = now
    node.token_hash = None
    node.node_token = None
    node.status = "offline"
    session.execute(
        update(Replica)
        .where(Replica.node_id == node.id, Replica.status.in_((PENDING, STORED)))
        .values(status=MISSING, last_error="node deregistered", updated_at=now)
        .execution_options(synchronize_session=False)
    )


deregister_node = revoke_node


def delete_file_rows(session: Session, file: File) -> None:
    session.delete(file)  # replicas cascade (ORM + ON DELETE CASCADE)
