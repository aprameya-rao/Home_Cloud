"""Review fixes, replication side (contract 5.3-5.6, findings 1, 3, 7, 8, 9, 13)."""

import threading
import time
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import event, select, text, update

from app import replication
from app.models import File, Node, PendingBlobDelete, Replica, utcnow
from app.routers.files import ReplicaCorrupt

from .conftest import register, upload


def _replicas(db, file_id):
    db.expire_all()
    return db.scalars(select(Replica).where(Replica.file_id == uuid.UUID(file_id))).all()


def _ready(clean_db):
    with clean_db.begin() as c:
        c.execute(text("UPDATE replicas SET next_attempt_at = NULL WHERE status = 'pending'"))


def _hb(client, node, **stats):
    body = {"base_url": node.url, "agent_version": "x", "capacity_bytes": 10_000_000,
            "used_bytes": node.used, "free_bytes": node.free, "quota_bytes": None,
            "blob_count": len(node.blobs)}
    body.update(stats)
    r = client.post("/api/node-agent/heartbeat", json=body,
                    headers={"Authorization": f"Bearer {node.token}"})
    assert r.status_code == 200, r.text


def _no_sample(worker):
    worker._last_verify = time.monotonic()  # suppress the periodic sample in this tick


# ----------------------------------------------------------------- finding 1: bit rot loop


def test_verify_corrupt_deletes_blob_then_repairs(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    data = b"rotting bytes" * 10
    f = upload(client, "a.txt", data).json()
    worker.tick()
    sha = f["sha256"]
    node.blobs[sha] = b"X" * len(data)  # bit rot, same size
    node.corrupt.add(sha)
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory,
                              worker.blobstore)
    (r,) = _replicas(db, f["id"])
    assert r.status == "missing" and "mismatch" in r.last_error
    # The primary copy is readable, so the corrupt node copy is deleted (5.5, v1.2).
    assert ("DELETE", f"/v1/blobs/{sha}") in node.requests and sha not in node.blobs

    _no_sample(worker)
    worker.tick()  # reconcile re-pends; PUT gets 201 with the good bytes
    (r,) = _replicas(db, f["id"])
    assert r.status == "stored" and node.blobs[sha] == data
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory)
    assert _replicas(db, f["id"])[0].status == "stored"  # no more loop


def test_corrupt_blob_delete_failure_repaired_by_put(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    data = b"precious" * 8
    f = upload(client, "a.txt", data).json()
    worker.tick()
    sha = f["sha256"]
    node.blobs[sha] = b"Y" * len(data)
    node.corrupt.add(sha)
    node.fail_delete = True
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory,
                              worker.blobstore)
    (r,) = _replicas(db, f["id"])
    assert r.status == "missing"
    assert node.blobs[sha] != data
    assert db.scalars(select(PendingBlobDelete)).all()  # the failed DELETE is queued

    node.fail_delete = False
    _no_sample(worker)
    worker.tick()  # re-pend; the agent replaces the damaged copy on PUT (5.6) -> 201
    (r,) = _replicas(db, f["id"])
    assert r.status == "stored"
    assert node.blobs[sha] == data
    db.expire_all()
    assert db.scalars(select(PendingBlobDelete)).all() == []  # needed again: dropped


# ----------------------------------------------------------------- finding 2: fallback


def test_fallback_hash_mismatch_aborts_and_marks_missing(client, make_node, worker, blobstore,
                                                         db):
    node = make_node()
    register(client, node)
    data = b"A" * 3000
    f = upload(client, "a.txt", data).json()
    worker.tick()
    blobstore.delete(f["id"])
    node.blobs[f["sha256"]] = b"B" * 3000  # same size, wrong bytes
    with pytest.raises(ReplicaCorrupt):
        client.get(f"/api/files/{f['id']}/content")
    (r,) = _replicas(db, f["id"])
    assert r.status == "missing" and "hash mismatch" in r.last_error
    # The primary copy is unreadable: the node copy is kept, not deleted (5.5, v1.2).
    assert f["sha256"] in node.blobs
    assert ("DELETE", f"/v1/blobs/{f['sha256']}") not in node.requests
    assert client.get(f"/api/files/{f['id']}/content").status_code == 503


def test_fallback_size_mismatch_is_refused(client, make_node, worker, blobstore, db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"0123456789").json()
    worker.tick()
    blobstore.delete(f["id"])
    node.blobs[f["sha256"]] = b"short"
    r = client.get(f"/api/files/{f['id']}/content")
    assert r.status_code == 503
    assert _replicas(db, f["id"])[0].status == "missing"


def test_fallback_ignores_range(client, make_node, worker, blobstore):
    node = make_node()
    register(client, node)
    data = b"0123456789" * 100
    f = upload(client, "a.txt", data).json()
    worker.tick()
    blobstore.delete(f["id"])
    r = client.get(f"/api/files/{f['id']}/content", headers={"Range": "bytes=0-0"})
    assert r.status_code == 200 and r.content == data


# ----------------------------------------------------------------- finding 3a: failed retry


def test_failed_replica_retried_after_interval(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    node.force_status = 507
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "failed" and r.next_attempt_at > utcnow() + timedelta(minutes=50)
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "failed"  # not yet

    node.force_status = None
    with clean_db.begin() as c:
        c.execute(text("UPDATE replicas SET next_attempt_at = now() - interval '1 second'"))
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"


def test_failed_replica_retried_when_headroom_grows(client, make_node, worker, db):
    node = make_node(free=1000)
    register(client, node, free_bytes=1000)
    node.force_status = 507
    f = upload(client, "a.txt", b"needs space").json()
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "failed" and r.fail_headroom_bytes == 1000
    node.force_status = None
    _hb(client, node, free_bytes=2000)  # small rise: not enough
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "failed"
    _hb(client, node, free_bytes=1000 + 65 * 1024 * 1024)
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"


def test_failed_replica_retried_on_reregister(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    node.force_status = 507
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "failed"
    node.force_status = None
    register(client, node)
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"


def test_admin_replicate_endpoint(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    node.force_status = 400
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "failed"
    node.force_status = None
    assert client.post(f"/api/files/{f['id']}/replicate",
                       headers={"X-HomeCloud": ""}).status_code == 403
    r = client.post(f"/api/files/{f['id']}/replicate")
    assert r.status_code == 200 and r.json()["replicas"][0]["status"] == "pending"
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"
    assert client.post(f"/api/files/{uuid.uuid4()}/replicate").status_code == 404


# ----------------------------------------------------------------- finding 3b: reconcile


def test_reconcile_skips_files_without_candidates(client, make_node, worker, db, clean_db,
                                                  settings):
    x = upload(client, "x.txt", b"x").json()  # oldest, will have no candidate
    y = upload(client, "y.txt", b"y").json()
    node = make_node()
    register(client, node)
    nid = uuid.UUID(node.node_id)
    with clean_db.begin() as c:
        c.execute(text("DELETE FROM replicas"))
    with worker.factory() as s:
        s.add(Replica(file_id=uuid.UUID(x["id"]), node_id=nid, status="failed",
                      next_attempt_at=utcnow() + timedelta(hours=1)))
        s.commit()
        assert replication.reconcile(s, settings, batch=1) == 1
    assert [r.status for r in _replicas(db, y["id"])] == ["pending"]


def test_reconcile_uses_constant_queries(client, make_node, worker, db, settings, app):
    for i in range(25):
        upload(client, f"f{i}.txt", f"data {i}".encode())
    node = make_node()
    register(client, node)
    count = 0

    def on_exec(*a, **kw):
        nonlocal count
        count += 1

    engine = app.state.engine
    event.listen(engine, "before_cursor_execute", on_exec)
    try:
        with worker.factory() as s:
            added = replication.reconcile(s, settings)
    finally:
        event.remove(engine, "before_cursor_execute", on_exec)
    assert added == 25 and count < 12


# ----------------------------------------------------------------- finding 7: re-verify


def test_reregister_triggers_priority_reverify(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"check me").json()
    worker.tick()
    del node.blobs[f["sha256"]]  # the node lost its data dir and re-enrolled
    register(client, node)
    (r,) = _replicas(db, f["id"])
    assert r.status == "stored" and r.verify_priority is True
    _no_sample(worker)
    n_verify = sum(1 for m, _ in node.requests if m == "POST")
    worker.tick()  # priority verify runs every tick
    assert sum(1 for m, _ in node.requests if m == "POST") == n_verify + 1
    # verified as absent -> missing -> re-pended -> stored again on the next tick
    _no_sample(worker)
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored" and f["sha256"] in node.blobs


def test_heartbeat_low_blob_count_triggers_reverify(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    ids = [upload(client, f"{i}.txt", f"blob {i}".encode()).json()["id"] for i in range(5)]
    worker.tick()
    _hb(client, node, blob_count=5)
    assert not any(_replicas(db, i)[0].verify_priority for i in ids)
    _hb(client, node, blob_count=0)
    assert all(_replicas(db, i)[0].verify_priority for i in ids)


def test_priority_replicas_verified_before_sample(client, make_node, worker, db, settings):
    node = make_node()
    register(client, node)
    a = upload(client, "a.txt", b"a").json()
    b = upload(client, "b.txt", b"b").json()
    worker.tick()
    with worker.factory() as s:
        s.execute(update(Replica).where(Replica.file_id == uuid.UUID(b["id"]))
                  .values(verify_priority=True))
        s.commit()
    worker.settings = settings.model_copy(update={"verify_sample_size": 1})
    node.requests.clear()
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory)
    assert node.requests == [("POST", f"/v1/blobs/{b['sha256']}/verify")]
    assert _replicas(db, b["id"])[0].verify_priority is False
    assert a  # untouched


# ----------------------------------------------------------------- finding 8: purge race


def test_purge_keeps_blob_needed_by_pending_replica(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    same = b"shared bytes"
    a = upload(client, "a.txt", same).json()
    worker.tick()
    b = upload(client, "b.txt", same).json()  # pending on the node, PUT not done yet
    assert _replicas(db, b["id"])[0].status == "pending"
    client.delete(f"/api/files/{a['id']}")
    assert client.delete(f"/api/trash/{a['id']}").status_code == 204
    assert a["sha256"] in node.blobs
    assert ("DELETE", f"/v1/blobs/{a['sha256']}") not in node.requests


def test_transfer_rechecks_blob_after_put(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    node.drop_after_put = True  # a purge deleted it between our PUT and our commit
    f = upload(client, "a.txt", b"vanishing").json()
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "pending" and "not present after PUT" in r.last_error


def test_purge_waits_for_blob_lock(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    a = upload(client, "a.txt", b"locked").json()
    worker.tick()
    client.delete(f"/api/files/{a['id']}")
    result = {}
    with worker.factory() as s:
        replication.lock_blob(s, uuid.UUID(node.node_id), a["sha256"])  # e.g. a transfer
        t = threading.Thread(
            target=lambda: result.setdefault("r", client.delete(f"/api/trash/{a['id']}")))
        t.start()
        time.sleep(0.7)
        assert t.is_alive() and a["sha256"] in node.blobs
        s.commit()
    t.join(10)
    assert result["r"].status_code == 204 and a["sha256"] not in node.blobs


# ----------------------------------------------------------------- finding 9: tombstones


def test_purge_with_node_down_queues_delete(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    c = upload(client, "c.txt", b"unique").json()
    worker.tick()
    client.delete(f"/api/files/{c['id']}")
    node.stop()
    assert client.delete(f"/api/trash/{c['id']}").status_code == 204
    (t,) = db.scalars(select(PendingBlobDelete)).all()
    assert t.sha256 == c["sha256"]
    worker.tick()  # still down: attempt recorded, kept
    db.expire_all()
    (t,) = db.scalars(select(PendingBlobDelete)).all()
    assert t.attempts == 1 and t.last_error
    node.start()
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE pending_blob_deletes SET next_attempt_at = NULL"))
    worker.tick()
    assert c["sha256"] not in node.blobs
    db.expire_all()
    assert db.scalars(select(PendingBlobDelete)).all() == []


def test_offline_node_purge_queues_without_network(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    c = upload(client, "c.txt", b"unique").json()
    worker.tick()
    client.delete(f"/api/files/{c['id']}")
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE nodes SET last_seen_at = now() - interval '5 minutes'"))
    node.requests.clear()
    assert client.delete(f"/api/trash/{c['id']}").status_code == 204
    assert node.requests == []
    assert len(db.scalars(select(PendingBlobDelete)).all()) == 1


def test_queued_delete_dropped_when_blob_needed_again(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    data = b"comes back"
    a = upload(client, "a.txt", data).json()
    worker.tick()
    client.delete(f"/api/files/{a['id']}")
    node.stop()
    client.delete(f"/api/trash/{a['id']}")
    node.start()
    b = upload(client, "b.txt", data).json()  # same content uploaded again
    _no_sample(worker)
    worker.tick()  # transfer stores b; the tombstone is then dropped, blob kept
    assert _replicas(db, b["id"])[0].status == "stored"
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE pending_blob_deletes SET next_attempt_at = NULL"))
    worker.tick()
    assert data == node.blobs[a["sha256"]]
    db.expire_all()
    assert db.scalars(select(PendingBlobDelete)).all() == []


# ----------------------------------------------------------------- finding 13: worker


def test_verify_timeout_advances_sample(client, make_node, worker, db, settings):
    n1 = make_node(name="hc-node1", free=9000)
    n2 = make_node(name="hc-node2", free=1000)
    register(client, n1)
    register(client, n2)
    worker.settings = settings.model_copy(update={"replication_target": 2,
                                                  "verify_sample_size": 1})
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    n1.stop()
    checked = [replication.verify_sample(worker.factory, worker.settings, worker.client_factory)
               for _ in range(3)]
    assert 1 in checked  # n2's replica got its turn despite n1 timing out
    reps = {r.node.name: r for r in _replicas(db, f["id"])}
    assert reps["hc-node1"].verify_attempted_at is not None


def test_stalled_node_does_not_block_others(client, make_node, worker, db, settings):
    slow = make_node(name="hc-node1", free=9000)
    register(client, slow)
    early = [upload(client, f"{i}.txt", f"early {i}".encode()).json() for i in range(5)]
    fast = make_node(name="hc-node2", free=99000)
    register(client, fast, free_bytes=99000)
    late = upload(client, "late.txt", b"late").json()
    assert _replicas(db, late["id"])[0].node.name == "hc-node2"
    slow.stop()
    n = replication.process_pending(worker.factory, worker.settings, worker.blobstore,
                                    worker.client_factory, limit=2)
    assert n == 2
    assert _replicas(db, late["id"])[0].status == "stored"
    assert all(_replicas(db, e["id"])[0].attempts <= 1 for e in early)


def test_node_busy_503_is_transient(client, make_node, worker, db, settings):
    node = make_node()
    register(client, node)
    node.force_status = 503
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "pending" and r.attempts == 0 and "busy" in r.last_error
    assert r.next_attempt_at is not None


def test_revoked_node_gets_no_replicas(client, make_node, worker, db):
    node = make_node()
    info = register(client, node)
    client.delete(f"/api/nodes/{info['node_id']}")
    with worker.factory() as s:  # even if something marks it online again
        s.execute(update(Node).values(status="online", last_seen_at=utcnow(),
                                      deregistered_at=None))
        s.commit()
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    assert _replicas(db, f["id"]) == []
    assert db.scalar(select(File).where(File.id == uuid.UUID(f["id"])))
