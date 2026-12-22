import uuid

from sqlalchemy import select, text

from app import replication
from app.models import Replica

from .conftest import register, upload


def _replicas(db, file_id):
    db.expire_all()
    return db.scalars(select(Replica).where(Replica.file_id == uuid.UUID(file_id))).all()


def _ready(clean_db):
    with clean_db.begin() as c:
        c.execute(text("UPDATE replicas SET next_attempt_at = NULL WHERE status = 'pending'"))


def test_upload_places_on_node_with_most_free_space(client, make_node, worker):
    small = make_node(name="hc-node1", free=1000)
    big = make_node(name="hc-node2", free=9000)
    register(client, small)
    register(client, big)
    data = b"replicate me" * 50
    f = upload(client, "a.txt", data).json()
    assert [(r["node_name"], r["status"]) for r in f["replicas"]] == [("hc-node2", "pending")]
    assert f["copies"] == 1

    worker.tick()
    f = client.get(f"/api/files/{f['id']}").json()
    assert f["replicas"][0]["status"] == "stored" and f["copies"] == 2
    assert big.blobs[f["sha256"]] == data and small.blobs == {}
    assert client.get("/api/nodes").json()["nodes"][1]["replica_count"] == 1
    o = client.get("/api/overview").json()
    assert o["replication"] == {"target": 1, "fully_replicated": 1, "pending": 0}


def test_put_sends_content_length_not_chunked(client, make_node, worker):
    node = make_node()
    register(client, node)
    data = b"z" * (3 * 1024 * 1024 + 7)  # several 1 MiB chunks
    f = upload(client, "big.bin", data, ctype="application/octet-stream")
    assert f.status_code == 201
    worker.tick()
    assert node.put_headers, "no PUT received"
    h = {k.lower(): v for k, v in node.put_headers[-1].items()}
    assert h["content-length"] == str(len(data))
    assert "transfer-encoding" not in h
    assert node.blobs[f.json()["sha256"]] == data


def test_reconcile_when_node_appears_later(client, make_node, worker):
    f = upload(client, "a.txt", b"early").json()
    assert f["replicas"] == []
    node = make_node()
    register(client, node)
    worker.tick()
    f = client.get(f"/api/files/{f['id']}").json()
    assert [r["status"] for r in f["replicas"]] == ["stored"]
    assert f["sha256"] in node.blobs


def test_node_down_keeps_pending_then_fails(client, make_node, worker, db, clean_db, settings):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"data").json()
    node.stop()  # heartbeat still fresh, but the network is gone
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "pending" and r.attempts == 1 and "unreachable" in r.last_error
    assert r.next_attempt_at is not None
    worker.tick()  # backoff: not retried yet
    assert _replicas(db, f["id"])[0].attempts == 1

    for _ in range(settings.replica_max_attempts):
        _ready(clean_db)
        worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "failed" and r.attempts == settings.replica_max_attempts


def test_node_recovers(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"data").json()
    node.stop()
    worker.tick()
    node.start()  # same port
    _ready(clean_db)
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"


def test_507_and_400_fail_immediately(client, make_node, worker, db):
    node = make_node(quota=3)
    register(client, node)
    f = upload(client, "a.txt", b"too big for quota").json()
    worker.tick()
    (r,) = _replicas(db, f["id"])
    assert r.status == "failed" and "507" in r.last_error
    worker.tick()  # a failed node is not chosen again for that file
    assert len(_replicas(db, f["id"])) == 1

    node.force_status = 400
    g = upload(client, "b.txt", b"x").json()
    worker.tick()
    assert _replicas(db, g["id"])[0].status == "failed"


def test_offline_node_not_used(client, make_node, worker, db, clean_db):
    node = make_node()
    register(client, node)
    with clean_db.begin() as c:
        c.execute(text("UPDATE nodes SET last_seen_at = now() - interval '5 minutes'"))
    f = upload(client, "a.txt", b"data").json()
    assert f["replicas"] == []
    worker.tick()
    assert _replicas(db, f["id"]) == []
    assert ("PUT", f"/v1/blobs/{f['sha256']}") not in node.requests


def test_download_falls_back_to_replica(client, make_node, worker, blobstore):
    node = make_node()
    register(client, node)
    data = b"precious bytes"
    f = upload(client, "a.txt", data).json()
    worker.tick()
    blobstore.delete(f["id"])  # the Dell copy is lost
    r = client.get(f"/api/files/{f['id']}/content")
    assert r.status_code == 200 and r.content == data
    node.stop()
    assert client.get(f"/api/files/{f['id']}/content").status_code == 503


def test_verify_missing_then_reconcile(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"verify me").json()
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"

    del node.blobs[f["sha256"]]  # blob disappears from the node
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory)
    assert _replicas(db, f["id"])[0].status == "missing"
    worker.tick()  # reconcile re-queues it on the only node; the transfer restores it
    (r,) = _replicas(db, f["id"])
    assert r.status == "stored" and f["sha256"] in node.blobs

    node.corrupt.add(f["sha256"])
    replication.verify_sample(worker.factory, worker.settings, worker.client_factory)
    assert _replicas(db, f["id"])[0].status == "missing"


def test_deregister_marks_missing_and_replaces(client, make_node, worker, db):
    n1 = make_node(name="hc-node1", free=9000)
    n2 = make_node(name="hc-node2", free=1000)
    i1 = register(client, n1)
    register(client, n2)
    f = upload(client, "a.txt", b"data").json()
    worker.tick()
    assert f["sha256"] in n1.blobs
    client.delete(f"/api/nodes/{i1['node_id']}")
    assert {r.node.name: r.status for r in _replicas(db, f["id"])} == {"hc-node1": "missing"}
    assert f["sha256"] in n1.blobs  # deregistration never deletes node blobs
    worker.tick()
    statuses = {r.node.name: r.status for r in _replicas(db, f["id"])}
    assert statuses == {"hc-node1": "missing", "hc-node2": "stored"}
    assert client.get(f"/api/files/{f['id']}").json()["copies"] == 2


def test_purge_respects_shared_blobs(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    same = b"identical content"
    a = upload(client, "a.txt", same).json()
    b = upload(client, "b.txt", same).json()
    c = upload(client, "c.txt", b"unique").json()
    worker.tick()
    assert len(node.blobs) == 2

    client.delete(f"/api/files/{a['id']}")
    assert client.delete(f"/api/trash/{a['id']}").status_code == 204
    assert a["sha256"] in node.blobs  # b still needs it

    client.delete(f"/api/files/{b['id']}")
    assert client.delete(f"/api/trash/{b['id']}").status_code == 204
    assert a["sha256"] not in node.blobs

    client.delete(f"/api/files/{c['id']}")
    node.stop()  # node unreachable: purge still succeeds, blob is left behind
    assert client.delete(f"/api/trash/{c['id']}").status_code == 204
    assert _replicas(db, c["id"]) == []


def test_worker_survives_bad_rows(client, make_node, worker, db, monkeypatch):
    node = make_node()
    register(client, node)
    f1 = upload(client, "a.txt", b"one").json()
    f2 = upload(client, "b.txt", b"two").json()
    real = replication._push
    names = {f1["id"]: "a.txt", f2["id"]: "b.txt"}
    calls = []

    def flaky(claim, *a, **kw):
        name = names[str(claim.file_id)]
        calls.append(name)
        if name == "a.txt":
            raise RuntimeError("boom")
        return real(claim, *a, **kw)

    monkeypatch.setattr(replication, "_push", flaky)
    worker.tick()
    assert sorted(calls) == ["a.txt", "b.txt"]
    r1 = _replicas(db, f1["id"])[0]
    assert r1.status == "pending" and r1.attempts == 1
    assert _replicas(db, f2["id"])[0].status == "stored"


def test_trashed_file_not_replicated_until_restored(client, make_node, worker, db):
    node = make_node()
    register(client, node)
    f = upload(client, "a.txt", b"x").json()
    client.delete(f"/api/files/{f['id']}")
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "pending"
    client.post(f"/api/trash/{f['id']}/restore")
    worker.tick()
    assert _replicas(db, f["id"])[0].status == "stored"
