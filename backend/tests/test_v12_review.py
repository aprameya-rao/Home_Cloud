"""Verification review fixes (contract v1.2): H1, H2, M3, M4, M5, L1, L2, L4."""

from __future__ import annotations

import os
import socket
import threading
import time
import uuid

import httpx
from sqlalchemy import select, text

from app import nodeurl, replication
from app.models import PendingBlobDelete, Replica
from app.nodeclient import NodeClient, NodeUnavailable, PinnedTransport, make_node_client_factory
from app.worker import Worker

from .conftest import ENROLL, register, upload


def _rows(db):
    db.expire_all()
    return db.scalars(select(Replica)).all()


def _hb_body(node, **stats):
    body = {"base_url": node.url, "agent_version": "x", "capacity_bytes": 10_000_000,
            "used_bytes": node.used, "free_bytes": node.free, "quota_bytes": None,
            "blob_count": len(node.blobs)}
    body.update(stats)
    return body


def _hb(client, node, **stats):
    return client.post("/api/node-agent/heartbeat", json=_hb_body(node, **stats),
                       headers={"Authorization": f"Bearer {node.token}"})


class SlowPutFactory:
    """Node clients whose PUT first sleeps ``delay`` seconds (a big blob to a slow phone)."""

    def __init__(self, inner, delay: float):
        self.inner, self.delay = inner, delay
        self.started = threading.Event()

    def __call__(self, node):
        c = self.inner(node)
        orig = c.put_blob

        def slow(sha, chunks, size):
            self.started.set()
            time.sleep(self.delay)
            return orig(sha, chunks, size)

        c.put_blob = slow
        return c


def _timed(fn):
    t = time.monotonic()
    r = fn()
    return r, time.monotonic() - t


# ----------------------------------------------------------------- H1: no locks across PUT


def test_slow_put_does_not_block_heartbeat_or_revoke(app, client, settings, blobstore,
                                                     make_node, db):
    node = make_node()
    register(client, node)
    f = upload(client, "big.bin", b"x" * 1000).json()
    slow = SlowPutFactory(app.state.node_client_factory, 4.0)
    w = Worker(settings, app.state.sessionmaker, blobstore, slow)
    t = threading.Thread(target=w.tick)
    t.start()
    try:
        assert slow.started.wait(5)
        with app.state.sessionmaker() as s:  # the worker holds no transaction during the PUT
            idle = s.scalar(text("SELECT count(*) FROM pg_stat_activity "
                                 "WHERE state = 'idle in transaction'"))
        assert idle == 0
        r, took = _timed(lambda: _hb(client, node))
        assert r.status_code == 200 and took < 1.0
        r, took = _timed(lambda: client.get("/api/nodes"))
        assert r.status_code == 200 and took < 1.0
        r, took = _timed(lambda: client.delete(f"/api/nodes/{node.node_id}"))
        assert r.status_code == 204 and took < 1.0
    finally:
        t.join(15)
    (row,) = _rows(db)
    # Revoked while the PUT ran: not marked stored; the blob that landed is queued for delete.
    assert row.status == "missing" and row.claim_token is None
    q = db.scalars(select(PendingBlobDelete)).all()
    assert [(str(p.node_id), p.sha256) for p in q] == [(node.node_id, f["sha256"])]


def test_slow_put_does_not_block_purge_and_purged_blob_is_removed(app, client, settings,
                                                                  blobstore, make_node, db):
    node = make_node()
    register(client, node)
    f = upload(client, "big.bin", b"y" * 1000).json()
    slow = SlowPutFactory(app.state.node_client_factory, 3.0)
    w = Worker(settings, app.state.sessionmaker, blobstore, slow)
    t = threading.Thread(target=w.tick)
    t.start()
    try:
        assert slow.started.wait(5)
        assert client.delete(f"/api/files/{f['id']}").status_code == 204
        r, took = _timed(lambda: client.delete(f"/api/trash/{f['id']}"))
        assert r.status_code == 204 and took < 1.0
    finally:
        t.join(15)
    # The PUT landed after the purge; the same tick queued and executed its delete.
    assert f["sha256"] not in node.blobs
    assert _rows(db) == []
    assert db.scalars(select(PendingBlobDelete)).all() == []


def test_expired_lease_is_reclaimed_and_stale_completion_ignored(client, make_node, worker,
                                                                 db, clean_db):
    node = make_node()
    register(client, node)
    upload(client, "a.txt", b"lease")
    done: list = []
    claim = replication._claim(worker.factory, worker.settings, uuid.UUID(node.node_id), done)
    assert claim is not None
    # Leased: not eligible again while the lease runs.
    assert replication._claim(worker.factory, worker.settings, uuid.UUID(node.node_id), []) \
        is None
    with clean_db.begin() as c:  # the first worker died; its lease ran out
        c.execute(text("UPDATE replicas SET claimed_until = now() - interval '1 second'"))
    worker.tick()
    (row,) = _rows(db)
    assert row.status == "stored"
    # A late completion with the stale claim changes nothing.
    push = replication._push(claim, worker.blobstore, worker.client_factory)
    replication._finish(worker.factory, worker.settings, worker.client_factory, claim, push)
    (row,) = _rows(db)
    assert row.status == "stored"
    assert db.scalars(select(PendingBlobDelete)).all() == []  # still needed: not queued


def test_heartbeat_gives_up_on_lock_with_503(app, client, settings, make_node):
    node = make_node()
    register(client, node)
    settings.lock_timeout_seconds = 0.3
    with app.state.sessionmaker() as s:
        s.execute(text("SELECT id FROM nodes FOR UPDATE"))
        r, took = _timed(lambda: _hb(client, node))
        s.rollback()
    assert r.status_code == 503 and r.headers.get("retry-after") == "2"
    assert took < 2.0
    assert _hb(client, node).status_code == 200


# ----------------------------------------------------------------- H2: JSON body limits


def test_json_body_content_length_over_limit_is_413(anon, settings):
    big = b'{"username":"a","password":"' + b"A" * (settings.max_json_bytes + 10) + b'"}'
    for path in ("/api/auth/login", "/api/node-agent/register", "/api/node-agent/heartbeat"):
        r = anon.post(path, content=big, headers={"content-type": "application/json"})
        assert r.status_code == 413, path


def test_json_body_chunked_over_limit_is_413(anon, settings):
    def gen():
        yield b'{"base_url":"'
        for _ in range(settings.max_json_bytes // 65536 + 2):
            yield b"B" * 65536
        yield b'"}'

    r = anon.post("/api/node-agent/heartbeat", content=gen(),
                  headers={"content-type": "application/json",
                           "authorization": "Bearer whatever"})
    assert r.status_code == 413
    r = anon.post("/api/auth/login", content=gen(), headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_validation_error_does_not_echo_input(anon):
    marker = "SECRET-MARKER-" + "z" * 2000
    r = anon.post("/api/node-agent/register",
                  json={"name": marker, "enroll_token": marker, "base_url": 5})
    assert r.status_code == 422
    assert "SECRET-MARKER" not in r.text
    detail = r.json()["detail"]
    assert detail and set(detail[0]) == {"type", "loc", "msg"}


def test_small_json_still_works(client):
    assert client.get("/api/nodes").status_code == 200


# ----------------------------------------------------------------- M3: verify timeout


def test_verify_timeout_scales_with_size():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["read"] = request.extensions["timeout"]["read"]
        return httpx.Response(200, json={"ok": True})

    c = NodeClient("http://10.0.0.5:8700", "t", timeout=30.0,
                   transport=httpx.MockTransport(handler), hash_rate=1024 * 1024)
    c.verify_blob("a" * 64, 0)
    assert seen["read"] == 30.0
    c.verify_blob("a" * 64, 600 * 1024 * 1024)
    assert seen["read"] == 630.0


class VerifyTimeoutFactory:
    def __init__(self, inner):
        self.inner, self.calls, self.sizes = inner, 0, []

    def __call__(self, node):
        c = self.inner(node)

        def v(sha, size=0):
            self.calls += 1
            self.sizes.append(size)
            raise NodeUnavailable("POST verify: ReadTimeout")

        c.verify_blob = v
        return c


def test_priority_verify_backs_off_after_timeout(app, client, settings, blobstore, make_node,
                                                 db, worker, clean_db):
    node = make_node()
    register(client, node)
    upload(client, "big.bin", b"x" * 1000)
    worker.tick()
    register(client, node)  # re-registration -> priority re-verify (5.3)
    f = VerifyTimeoutFactory(app.state.node_client_factory)
    w = Worker(settings, app.state.sessionmaker, blobstore, f)
    w._last_verify = time.monotonic()
    for _ in range(5):
        w.tick()
    assert f.calls == 1 and f.sizes == [1000]
    (row,) = _rows(db)
    assert row.verify_priority is True and row.verify_failures == 1
    assert row.verify_next_at is not None
    with clean_db.begin() as c:  # back-off over: tried again, back-off doubles
        c.execute(text("UPDATE replicas SET verify_next_at = now() - interval '1 second'"))
    w.tick()
    assert f.calls == 2
    (row,) = _rows(db)
    assert row.verify_failures == 2
    # A successful verify resets it.
    with clean_db.begin() as c:
        c.execute(text("UPDATE replicas SET verify_next_at = NULL"))
    replication.verify_priority(worker.factory, settings, worker.client_factory, blobstore)
    (row,) = _rows(db)
    assert row.verify_failures == 0 and row.verify_next_at is None
    assert row.verify_priority is False


# ----------------------------------------------------------------- M4: keep copy if primary lost


def test_corrupt_replica_kept_while_primary_unreadable(client, make_node, worker, blobstore,
                                                       db):
    node = make_node()
    register(client, node)
    fid = upload(client, "only.bin", b"A" * 5000).json()["id"]
    worker.tick()
    sha = next(iter(node.blobs))
    os.unlink(os.path.join(blobstore.root, fid))  # primary copy lost
    node.blobs[sha] = b"A" * 4999 + b"B"  # one flipped byte on the node
    node.corrupt.add(sha)
    worker.tick(force_verify=True)
    worker.tick()
    assert sha in node.blobs  # the only (partly) surviving copy was not deleted
    assert ("DELETE", f"/v1/blobs/{sha}") not in node.requests
    (row,) = _rows(db)
    assert row.status in ("missing", "pending", "failed")
    assert db.scalars(select(PendingBlobDelete)).all() == []


# ----------------------------------------------------------------- M5: approve keeps it listed


def test_approved_node_stays_listed_until_it_registers(client, make_node, worker):
    node = make_node()
    info = register(client, node)
    assert client.delete(f"/api/nodes/{info['node_id']}").status_code == 204
    r = client.post(f"/api/nodes/{info['node_id']}/approve")
    assert r.status_code == 200 and r.json()["awaiting_registration"] is True
    (n,) = client.get("/api/nodes").json()["nodes"]
    assert n["id"] == info["node_id"] and n["revoked"] is False
    assert n["awaiting_registration"] is True and n["status"] == "offline"
    # Not used for placement until it registers and heartbeats.
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    assert client.get(f"/api/files/{f['id']}").json()["replicas"] == []
    # It can be revoked again before it registers.
    assert client.delete(f"/api/nodes/{info['node_id']}").status_code == 204
    assert client.post(f"/api/nodes/{info['node_id']}/approve").status_code == 200
    register(client, node)
    (n,) = client.get("/api/nodes").json()["nodes"]
    assert n["awaiting_registration"] is False and n["status"] == "online"
    worker.tick()
    assert client.get(f"/api/files/{f['id']}").json()["replicas"][0]["status"] == "stored"


# ----------------------------------------------------------------- L1: failed retries


def test_failed_retry_does_not_over_replicate(client, make_node, worker, db):
    n1 = make_node(name="hc-node1", free=9_000_000)
    n2 = make_node(name="hc-node2", free=5_000_000)
    register(client, n1)
    register(client, n2)
    n1.force_status = 507
    upload(client, "a.txt", b"hello")
    worker.tick()  # n1 -> failed
    worker.tick()  # reconcile -> n2 pending -> stored
    n1.force_status = None
    db.execute(text("UPDATE replicas SET next_attempt_at = now() - interval '1 second' "
                    "WHERE status = 'failed'"))
    db.commit()
    worker.tick()
    worker.tick()
    rows = db.execute(text("SELECT n.name, r.status FROM replicas r "
                           "JOIN nodes n ON n.id = r.node_id ORDER BY 1")).all()
    assert [tuple(r) for r in rows] == [("hc-node2", "stored")]
    assert n1.blobs == {}


def test_permanent_rejection_not_retried_on_timer(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    node.force_status = 400
    upload(client, "a.txt", b"x")
    worker.tick()
    (row,) = _rows(db)
    assert row.status == "failed" and row.fail_permanent is True
    node.force_status = None
    with clean_db.begin() as c:
        c.execute(text("UPDATE replicas SET next_attempt_at = now() - interval '1 second'"))
    worker.tick()
    assert _rows(db)[0].status == "failed"
    register(client, node)  # re-registration retries it
    worker.tick()
    assert _rows(db)[0].status == "stored"


# ----------------------------------------------------------------- L2: DNS pinning


def test_pinned_transport_connects_to_checked_ip_keeping_host():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["host"] = request.url.host
        seen["header"] = request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, json={"status": "ok"})

    c = NodeClient("http://node.example:8700", "t",
                   transport=PinnedTransport("10.1.2.3", httpx.MockTransport(handler)))
    c.health()
    assert seen == {"host": "10.1.2.3", "header": "node.example:8700", "sni": "node.example"}


def test_factory_pins_resolved_address_when_allowlist_set(settings, monkeypatch):
    settings.node_allowed_networks = "10.1.0.0/16"
    calls = []

    def fake_getaddrinfo(host, *a, **kw):
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.1.2.3", 0))]

    monkeypatch.setattr(nodeurl.socket, "getaddrinfo", fake_getaddrinfo)
    node = type("N", (), {"base_url": "http://node.example:8700", "node_token": "t"})()
    client = make_node_client_factory(settings)(node)
    assert calls == ["node.example"]
    assert isinstance(client._client._transport, PinnedTransport)
    assert client._client._transport.ip == "10.1.2.3"
    client.close()

    def rebound(host, *a, **kw):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("172.17.0.2", 0))]

    monkeypatch.setattr(nodeurl.socket, "getaddrinfo", rebound)
    try:
        make_node_client_factory(settings)(node)
        raise AssertionError("expected refusal")
    except NodeUnavailable as e:
        assert "HC_NODE_ALLOWED_NETWORKS" in str(e)


# ----------------------------------------------------------------- L4


def test_purge_queues_delete_for_revoked_node(client, make_node, worker, db):
    node = make_node()
    info = register(client, node)
    f = upload(client, "a.txt", b"revoked copy").json()
    worker.tick()
    assert f["sha256"] in node.blobs
    assert client.delete(f"/api/nodes/{info['node_id']}").status_code == 204
    client.delete(f"/api/files/{f['id']}")
    assert client.delete(f"/api/trash/{f['id']}").status_code == 204
    q = db.scalars(select(PendingBlobDelete)).all()
    assert [(str(p.node_id), p.sha256) for p in q] == [(info["node_id"], f["sha256"])]
    worker.tick()
    assert f["sha256"] in node.blobs  # still revoked: no token, no delete
    client.post(f"/api/nodes/{info['node_id']}/approve")
    register(client, node)
    worker.tick()
    assert f["sha256"] not in node.blobs
    db.expire_all()
    assert db.scalars(select(PendingBlobDelete)).all() == []


def test_mark_corrupt_waits_for_locked_stored_row(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"locked row").json()
    worker.tick()
    with worker.factory() as s:
        s.execute(text("SELECT id FROM replicas FOR UPDATE"))
        t = threading.Thread(target=replication.mark_corrupt, args=(
            worker.factory, worker.client_factory, uuid.UUID(node.node_id), f["sha256"],
            "test"), kwargs={"blobstore": worker.blobstore, "settings": worker.settings})
        t.start()
        time.sleep(0.5)
        assert t.is_alive()
        s.commit()
    t.join(10)
    (row,) = _rows(db)
    assert row.status == "missing"
    assert f["sha256"] not in node.blobs  # primary readable: corrupt copy deleted


def test_register_body_still_accepted(anon, make_node):
    node = make_node()
    r = anon.post("/api/node-agent/register", json={
        "name": node.name, "enroll_token": ENROLL, "base_url": node.url, "agent_version": "x",
        "capacity_bytes": 1, "used_bytes": 0, "free_bytes": 1, "quota_bytes": None,
        "blob_count": 0})
    assert r.status_code == 200
