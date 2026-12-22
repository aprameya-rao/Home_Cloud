import uuid

from sqlalchemy import select, text

from app.models import AuditEvent, Node
from app.security import token_hash

from .conftest import ENROLL, register


def _stats(**kw):
    s = {"capacity_bytes": 100, "used_bytes": 1, "free_bytes": 50, "quota_bytes": None,
         "blob_count": 0}
    s.update(kw)
    return s


def test_register_and_heartbeat(client, db):
    r = client.post("/api/node-agent/register", json={
        "name": "hc-node1", "enroll_token": ENROLL, "base_url": "http://10.0.0.5:8700/",
        "agent_version": "0.1.0", **_stats()})
    assert r.status_code == 200
    node_id, token = r.json()["node_id"], r.json()["node_token"]
    node = db.get(Node, uuid.UUID(node_id))
    assert node.token_hash == token_hash(token) and node.node_token == token
    assert node.base_url == "http://10.0.0.5:8700"

    r = client.post("/api/node-agent/heartbeat", headers={"Authorization": f"Bearer {token}"},
                    json={"base_url": "http://10.0.0.6:8700", "agent_version": "0.1.1",
                          **_stats(free_bytes=40, blob_count=3)})
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["node_id"] == node_id and body["server_time"].endswith("Z")

    r = client.get("/api/nodes")
    assert token not in r.text  # never exposed
    nodes = r.json()["nodes"]
    assert len(nodes) == 1
    n = nodes[0]
    assert n["name"] == "hc-node1" and n["status"] == "online" and n["free_bytes"] == 40
    assert n["base_url"] == "http://10.0.0.6:8700" and n["agent_version"] == "0.1.1"
    assert n["blob_count"] == 3 and n["replica_count"] == 0 and n["quota_bytes"] is None
    assert "node_token" not in n and "token_hash" not in n
    assert db.scalars(select(AuditEvent).where(AuditEvent.action == "node.register")).one()


def test_heartbeat_bad_token(client):
    for headers in [{}, {"Authorization": "Bearer nope"}, {"Authorization": "Basic x"}]:
        r = client.post("/api/node-agent/heartbeat", headers=headers,
                        json={"base_url": "http://a:1", "agent_version": "x", **_stats()})
        assert r.status_code == 401


def test_register_validation(client):
    base = {"name": "hc-node1", "enroll_token": ENROLL, "base_url": "http://a:1",
            "agent_version": "x", **_stats()}
    assert client.post("/api/node-agent/register",
                       json={**base, "enroll_token": "wrong" * 6}).status_code == 401
    for bad in ["HC-node", "-x", "a_b", "", "a" * 64, "node\n"]:
        assert client.post("/api/node-agent/register",
                           json={**base, "name": bad}).status_code == 422, bad
    for bad in ["ftp://a", "a:1", "http://", "javascript:alert(1)", "http://u:p@a:1"]:
        assert client.post("/api/node-agent/register",
                           json={**base, "base_url": bad}).status_code == 422, bad
    assert client.post("/api/node-agent/register",
                       json={**base, "free_bytes": -1}).status_code == 422


def test_reregister_rotates_token(client, make_node):
    node = make_node()
    first = register(client, node)
    second = register(client, node)
    assert first["node_id"] == second["node_id"] and first["node_token"] != second["node_token"]
    hb = {"base_url": node.url, "agent_version": "x", **_stats()}
    assert client.post("/api/node-agent/heartbeat", json=hb, headers={
        "Authorization": f"Bearer {first['node_token']}"}).status_code == 401
    assert client.post("/api/node-agent/heartbeat", json=hb, headers={
        "Authorization": f"Bearer {second['node_token']}"}).status_code == 200


def test_offline_detection(client, make_node, worker, clean_db):
    node = make_node()
    register(client, node)
    with clean_db.begin() as c:
        c.execute(text("UPDATE nodes SET last_seen_at = now() - interval '5 minutes'"))
    # shown offline even before the worker runs
    assert client.get("/api/nodes").json()["nodes"][0]["status"] == "offline"
    worker.tick()
    with clean_db.connect() as c:
        assert c.execute(text("SELECT status FROM nodes")).scalar() == "offline"
    o = client.get("/api/overview").json()
    assert o["nodes"]["total"] == 1 and o["nodes"]["online"] == 0
    r = client.post("/api/node-agent/heartbeat", headers={"Authorization": f"Bearer {node.token}"},
                    json={"base_url": node.url, "agent_version": "x", **_stats()})
    assert r.status_code == 200
    assert client.get("/api/nodes").json()["nodes"][0]["status"] == "online"


def test_deregister_revokes_until_approved(client, make_node, db, worker):
    node = make_node()
    info = register(client, node)
    assert client.delete("/api/nodes/not-a-uuid").status_code == 404
    assert client.delete(f"/api/nodes/{info['node_id']}").status_code == 204
    (n,) = client.get("/api/nodes").json()["nodes"]  # still listed, so it can be approved
    assert n["revoked"] is True and n["revoked_at"].endswith("Z") and n["status"] == "offline"
    assert client.delete(f"/api/nodes/{info['node_id']}").status_code == 404
    r = client.post("/api/node-agent/heartbeat", headers={"Authorization": f"Bearer {node.token}"},
                    json={"base_url": node.url, "agent_version": "x", **_stats()})
    assert r.status_code == 401
    body = {"name": node.name, "enroll_token": ENROLL, "base_url": node.url,
            "agent_version": "x", **_stats()}
    for _ in range(2):  # the agent keeps trying: still refused, not undone after 10 s
        r = client.post("/api/node-agent/register", json=body)
        assert r.status_code == 403 and r.json() == {"detail": "node revoked"}
        worker.tick()

    # a revoked node never receives replicas
    from .conftest import upload
    f = upload(client, "a.txt", b"x").json()
    worker.tick()
    assert client.get(f"/api/files/{f['id']}").json()["replicas"] == []

    r = client.post(f"/api/nodes/{info['node_id']}/approve")
    assert r.status_code == 200 and r.json()["revoked_at"] is None
    again = register(client, node)
    assert again["node_id"] == info["node_id"]
    (n,) = client.get("/api/nodes").json()["nodes"]
    assert n["status"] == "online" and n["revoked"] is False
    actions = db.scalars(select(AuditEvent.action)).all()
    assert "node.revoke" in actions and "node.approve" in actions


def test_approve_requires_admin_and_csrf(client, make_node, anon):
    node = make_node()
    info = register(client, node)
    client.delete(f"/api/nodes/{info['node_id']}")
    r = client.post(f"/api/nodes/{info['node_id']}/approve", headers={"X-HomeCloud": ""})
    assert r.status_code == 403
    assert client.post(f"/api/nodes/{uuid.uuid4()}/approve").status_code == 404
