"""Review fixes, API side (contract 5.1, 5.7-5.11, findings 4, 5, 6, 11, 12, 13, 14)."""

import hashlib
import logging
import os
import tempfile

import anyio
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import worker as worker_mod
from app.blobstore import BlobStoreError, LocalDirBlobStore
from app.config import get_settings
from app.deps import audit
from app.main import create_app
from app.models import File
from app.nodeclient import NodeClient, NodeUnavailable, make_node_client_factory
from app.routers.files import parse_range
from app.security import LoginThrottle

from .conftest import ENROLL, login, upload

MP = "multipart/form-data; boundary=BOUNDARY"


def _multipart_chunks(total: int, chunk: int, consumed: list):
    yield (b'--BOUNDARY\r\nContent-Disposition: form-data; name="file"; filename="a.bin"\r\n'
           b"Content-Type: application/octet-stream\r\n\r\n")
    sent = 0
    while sent < total:
        consumed.append(chunk)
        sent += chunk
        yield b"x" * chunk
    yield b"\r\n--BOUNDARY--\r\n"


# ----------------------------------------------------------------- finding 4: uploads


def test_upload_requires_session_before_body_is_read(anon):
    consumed: list = []
    r = anon.post("/api/files", content=_multipart_chunks(4 * 1024 * 1024, 65536, consumed),
                  headers={"Content-Type": MP})
    assert r.status_code == 401 and consumed == []
    anon.cookies.set("hc_session", "not-a-real-session")
    r = anon.post("/api/files", content=_multipart_chunks(1024, 1024, consumed),
                  headers={"Content-Type": MP})
    assert r.status_code == 401 and consumed == []


def test_upload_csrf_checked_before_body(client):
    consumed: list = []
    r = client.post("/api/files", content=_multipart_chunks(1024, 1024, consumed),
                    headers={"Content-Type": MP, "X-HomeCloud": ""})
    assert r.status_code == 403 and consumed == []


def test_chunked_upload_cut_off_at_limit(client, app, settings, db):
    """Raw ASGI (TestClient buffers request bodies): reading stops right after the limit."""
    cookie = client.cookies.get("hc_session")
    chunk = 1024 * 1024
    parts = list(_multipart_chunks(settings.max_upload_bytes * 4, chunk, []))
    pulled = []
    sent = []

    async def receive():
        if not parts:
            return {"type": "http.request", "body": b"", "more_body": False}
        body = parts.pop(0)
        pulled.append(len(body))
        return {"type": "http.request", "body": body, "more_body": bool(parts)}

    async def send(message):
        sent.append(message)

    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST",
        "scheme": "http", "path": "/api/files", "raw_path": b"/api/files", "query_string": b"",
        "root_path": "", "client": ("127.0.0.1", 1), "server": ("testserver", 80),
        "headers": [(b"host", b"testserver"), (b"x-homecloud", b"1"),
                    (b"content-type", MP.encode()), (b"transfer-encoding", b"chunked"),
                    (b"cookie", f"hc_session={cookie}".encode())],
    }
    anyio.run(app, scope, receive, send)
    assert sent[0]["type"] == "http.response.start" and sent[0]["status"] == 413
    assert sum(pulled) <= settings.max_upload_bytes + 3 * chunk  # stopped early
    assert parts  # the rest was never read
    assert db.scalars(select(File)).all() == []


def test_chunked_upload_under_limit_works(client):
    consumed: list = []
    r = client.post("/api/files", content=_multipart_chunks(3 * 65536, 65536, consumed),
                    headers={"Content-Type": MP})
    assert r.status_code == 201, r.text
    assert r.json()["size"] == 3 * 65536


def test_upload_tmp_dir_setting(settings, blobstore, clean_db, tmp_path):
    spool = tmp_path / "spool"
    before = tempfile.tempdir
    try:
        create_app(settings.model_copy(update={"upload_tmp_dir": str(spool)}),
                   blobstore=blobstore)
        assert tempfile.gettempdir() == str(spool) and spool.is_dir()
        assert oct(spool.stat().st_mode & 0o777) == "0o700"
    finally:
        tempfile.tempdir = before


# ----------------------------------------------------------------- finding 5: pool


class _ProbeStore(LocalDirBlobStore):
    def __init__(self, root, engine_ref):
        super().__init__(root)
        self.engine_ref = engine_ref
        self.seen: list[int] = []

    def open(self, key, start=None, end=None):
        reader = super().open(key, start, end)
        inner = reader.iter_chunks
        store = self

        def probing():
            for chunk in inner():
                store.seen.append(store.engine_ref[0].pool.checkedout())
                yield chunk

        reader.iter_chunks = probing
        return reader


def test_download_releases_db_connection(settings, clean_db, tmp_path, hdd_root):
    ref: list = []
    store = _ProbeStore(str(tmp_path / "blobs"), ref)
    app = create_app(settings, blobstore=store)
    ref.append(app.state.engine)
    with TestClient(app, headers={"X-HomeCloud": "1"}) as c:
        assert login(c).status_code == 200
        f = upload(c, "big.bin", b"z" * (3 * 1024 * 1024)).json()
        r = c.get(f"/api/files/{f['id']}/content")
        assert r.status_code == 200 and len(r.content) == 3 * 1024 * 1024
        assert store.seen and all(n == 0 for n in store.seen), store.seen

        # HDD downloads too
        (hdd_root / "a.bin").write_bytes(b"h" * 1024)
        seen = []
        orig = app.state.engine.pool.checkedout
        from starlette import responses

        real_send = responses.FileResponse.__call__

        async def spy(self, scope, receive, send):
            seen.append(orig())
            return await real_send(self, scope, receive, send)

        responses.FileResponse.__call__ = spy
        try:
            assert c.get("/api/hdd/content?path=/a.bin").status_code == 200
        finally:
            responses.FileResponse.__call__ = real_send
        assert seen == [0]


# ----------------------------------------------------------------- finding 6: SSRF


@pytest.fixture
def strict_client(settings, blobstore, clean_db):
    s = settings.model_copy(update={"node_allow_loopback": False})
    with TestClient(create_app(s, blobstore=blobstore), headers={"X-HomeCloud": "1"}) as c:
        yield c


def _reg(c, url, name="hc-node1"):
    return c.post("/api/node-agent/register", json={
        "name": name, "enroll_token": ENROLL, "base_url": url, "agent_version": "x",
        "capacity_bytes": 1, "used_bytes": 0, "free_bytes": 1, "quota_bytes": None,
        "blob_count": 0})


def test_base_url_policy(strict_client):
    for bad in ["http://10.0.0.5:8700/?", "http://10.0.0.5:8700/#", "http://10.0.0.5:8700?a=1",
                "http://10.0.0.5:8700/v1", "http://u@10.0.0.5:8700", "http://127.0.0.1:8700",
                "http://[::1]:8700", "http://localhost:8700", "http://postgres:5432",
                "http://seaweedfs:8888", "http://backend:8000", "http://0.0.0.0:1",
                "http://[::ffff:127.0.0.1]:80", "http://10.0.0.5:8700/..%2f",
                "http://10.0.0.5:8700\\@evil"]:
        assert _reg(strict_client, bad).status_code == 422, bad
    r = _reg(strict_client, "http://10.0.0.5:8700/")
    assert r.status_code == 200
    tok = r.json()["node_token"]
    hb = {"base_url": "http://127.0.0.1:9", "agent_version": "x", "capacity_bytes": 1,
          "used_bytes": 0, "free_bytes": 1, "quota_bytes": None, "blob_count": 0}
    r = strict_client.post("/api/node-agent/heartbeat", json=hb,
                           headers={"Authorization": f"Bearer {tok}"})
    assert r.status_code == 422


def test_allowed_networks(settings, blobstore, clean_db):
    s = settings.model_copy(update={"node_allowed_networks": "192.168.252.0/24, fd00::/8",
                                    "node_allow_loopback": False})
    with TestClient(create_app(s, blobstore=blobstore), headers={"X-HomeCloud": "1"}) as c:
        assert _reg(c, "http://192.168.252.20:8700").status_code == 200
        assert _reg(c, "http://[fd00::5]:8700", "hc-node2").status_code == 200
        assert _reg(c, "http://10.0.0.5:8700", "hc-node3").status_code == 422
        assert _reg(c, "http://unresolvable.invalid:8700", "hc-node4").status_code == 422


def test_invalid_allowed_networks_fails_startup(settings):
    with pytest.raises(ValueError):
        settings.__class__(**{**settings.model_dump(), "node_allowed_networks": "nope",
                              "node_enroll_token": ENROLL})


def test_node_client_sets_path_component():
    c = NodeClient("http://10.0.0.5:8700/", "t")
    assert str(c.url("/v1/blobs/" + "a" * 64)) == "http://10.0.0.5:8700/v1/blobs/" + "a" * 64
    c.close()


def test_factory_rechecks_stored_url(settings):
    s = settings.model_copy(update={"node_allow_loopback": False})
    factory = make_node_client_factory(s)

    class N:
        base_url = "http://127.0.0.1:8700"
        node_token = "t"

    with pytest.raises(NodeUnavailable):
        factory(N())


# ----------------------------------------------------------------- finding 11: HDD


def test_hdd_hidden_names(client, hdd_root):
    (hdd_root / "homecloud" / "files").mkdir(parents=True)
    (hdd_root / "homecloud" / "files" / "x").write_bytes(b"seaweed")
    (hdd_root / "lost+found").mkdir()
    (hdd_root / "Photos").mkdir()
    (hdd_root / "Photos" / "homecloud").mkdir()  # only hidden at the root
    os.symlink(hdd_root / "homecloud", hdd_root / "sneaky")
    names = [e["name"] for e in client.get("/api/hdd").json()["entries"]]
    assert names == ["Photos"]
    for p in ["/homecloud", "/HomeCloud", "/lost+found", "/sneaky", "/sneaky/files"]:
        assert client.get("/api/hdd", params={"path": p}).status_code == 404, p
    for p in ["/homecloud/files/x", "/sneaky/files/x"]:
        assert client.get("/api/hdd/content", params={"path": p}).status_code == 404, p
    assert [e["name"] for e in client.get("/api/hdd?path=/Photos").json()["entries"]] == [
        "homecloud"]


def test_hdd_skips_non_utf8_names(client, hdd_root, monkeypatch):
    (hdd_root / "ok.txt").write_text("ok")
    from app.routers import hdd

    real = os.scandir

    class Fake:
        name = "bad\udcff.txt"
        path = str(hdd_root / "ok.txt")

        def is_symlink(self):
            return False

        def stat(self, follow_symlinks=True):
            return os.stat(self.path)

    def scandir(p):
        return [*real(p), Fake()]

    monkeypatch.setattr(hdd.os, "scandir", scandir)
    r = client.get("/api/hdd")
    assert r.status_code == 200
    assert [e["name"] for e in r.json()["entries"]] == ["ok.txt"]


# ----------------------------------------------------------------- finding 12: login


def test_login_throttled_per_ip_across_usernames(anon, settings):
    for i in range(settings.login_ip_max_failures):
        assert login(anon, username=f"user{i}", password="wrong-password").status_code == 401
    assert login(anon, username="someone-new", password="wrong-password").status_code == 429
    assert login(anon).status_code == 429  # even the right password, from this ip


def test_login_throttle_unit():
    t = LoginThrottle(max_failures=5, window_seconds=300, ip_max_failures=3)
    for u in ("a", "b", "c"):
        t.record_failure("1.1.1.1", u)
    assert t.is_blocked("1.1.1.1", "zzz") and not t.is_blocked("2.2.2.2", "a")


def test_login_hash_concurrency_bound(anon, app, monkeypatch):
    from app.routers import auth

    monkeypatch.setattr(auth, "_HASH_WAIT_SECONDS", 0.05)
    sem = app.state.password_semaphore
    held = 0
    while sem.acquire(blocking=False):
        held += 1
    try:
        assert login(anon).status_code == 429
    finally:
        for _ in range(held):
            sem.release()
    assert login(anon).status_code == 200


def test_audit_log_escapes_username(caplog, db):
    with caplog.at_level(logging.INFO, logger="homecloud.audit"):
        audit(db, "login.failure", actor="evil\naudit action=login.success actor=admin")
    db.rollback()
    (rec,) = [r for r in caplog.records if r.name == "homecloud.audit"]
    assert "\n" not in rec.getMessage() and "\\n" in rec.getMessage()


# ----------------------------------------------------------------- finding 13: small items


def test_engine_hides_parameters(app):
    assert app.state.engine.hide_parameters is True


def test_stats_bounded(client, make_node):
    node = make_node()
    body = {"name": node.name, "enroll_token": ENROLL, "base_url": node.url,
            "agent_version": "x", "capacity_bytes": 2**63, "used_bytes": 0, "free_bytes": 0,
            "quota_bytes": None, "blob_count": 0}
    assert client.post("/api/node-agent/register", json=body).status_code == 422
    body["capacity_bytes"] = 2**63 - 1
    assert client.post("/api/node-agent/register", json=body).status_code == 200


class _FailingPutStore(LocalDirBlobStore):
    def put(self, key, fileobj, size):
        super().put(key, fileobj, size)  # bytes landed, then the store reports failure
        raise BlobStoreError("connection reset")


def test_failed_primary_put_leaves_no_orphan(settings, clean_db, tmp_path):
    store = _FailingPutStore(str(tmp_path / "blobs"))
    with TestClient(create_app(settings, blobstore=store), headers={"X-HomeCloud": "1"}) as c:
        login(c)
        assert upload(c, "a.txt", b"data").status_code == 503
    assert [p for p in os.listdir(store.root) if not p.startswith(".")] == []


def _commit_patch(monkeypatch, succeed_first: bool):
    real = Session.commit
    state = {"armed": True}

    def commit(self):
        if state["armed"] and any(isinstance(o, File) for o in self.identity_map.values()):
            state["armed"] = False
            if succeed_first:
                real(self)
            raise RuntimeError("connection lost during COMMIT")
        return real(self)

    monkeypatch.setattr(Session, "commit", commit)


def test_upload_commit_error_but_committed_keeps_primary(client, blobstore, db, monkeypatch):
    _commit_patch(monkeypatch, succeed_first=True)
    with pytest.raises(RuntimeError):
        upload(client, "a.txt", b"keep me")
    (row,) = db.scalars(select(File)).all()
    assert b"".join(blobstore.open(str(row.id)).iter_chunks()) == b"keep me"


def test_upload_commit_failed_removes_primary(client, blobstore, db, monkeypatch):
    _commit_patch(monkeypatch, succeed_first=False)
    with pytest.raises(RuntimeError):
        upload(client, "a.txt", b"drop me")
    assert db.scalars(select(File)).all() == []
    assert [p for p in os.listdir(blobstore.root) if not p.startswith(".")] == []


def test_api_docs_disabled_by_default(anon, settings, blobstore, clean_db):
    assert anon.get("/api/docs").status_code == 404
    assert anon.get("/api/openapi.json").status_code == 404
    s = settings.model_copy(update={"enable_api_docs": True})
    with TestClient(create_app(s, blobstore=blobstore)) as c:
        assert c.get("/api/openapi.json").status_code == 200
        assert c.get("/api/docs").status_code == 200


def test_worker_starts_with_minimal_env(monkeypatch, database_url):
    for k in list(os.environ):
        if k.startswith("HC_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv("HC_DATABASE_URL", database_url)
    monkeypatch.setenv("HC_SEAWEED_FILER_URL", "http://seaweedfs:8888")
    monkeypatch.setenv("HC_NODE_ENROLL_TOKEN", ENROLL)
    monkeypatch.setenv("HC_REPLICATION_TARGET", "1")
    monkeypatch.setenv("HC_LOG_LEVEL", "INFO")
    monkeypatch.setenv("HC_NODE_ALLOWED_NETWORKS", "192.168.252.0/24")
    monkeypatch.setenv("HC_HDD_PATH", "")
    get_settings.cache_clear()
    ran = []
    monkeypatch.setattr(worker_mod.Worker, "run", lambda self: ran.append(self))
    try:
        worker_mod.main()
    finally:
        get_settings.cache_clear()
    assert ran and ran[0].settings.admin_password is None


# ----------------------------------------------------------------- finding 14: Range


def test_parse_range():
    assert parse_range(None, 10) is None
    assert parse_range("bytes=0-0", 10) == (0, 0)
    assert parse_range("bytes=5-", 10) == (5, 9)
    assert parse_range("bytes=-3", 10) == (7, 9)
    assert parse_range("bytes=2-100", 10) == (2, 9)
    assert parse_range("bytes=0-1,3-4", 10) is None
    assert parse_range("items=0-1", 10) is None
    assert parse_range("bytes=5-2", 10) is None


def test_content_range_requests(client):
    data = bytes(range(256)) * 40
    f = upload(client, "a.mp4", data, ctype="video/mp4").json()
    url = f"/api/files/{f['id']}/content?inline=1"
    r = client.get(url)
    assert r.status_code == 200 and r.headers["accept-ranges"] == "bytes"
    r = client.get(url, headers={"Range": "bytes=0-0"})
    assert r.status_code == 206 and r.content == data[:1]
    assert r.headers["content-range"] == f"bytes 0-0/{len(data)}"
    assert r.headers["content-length"] == "1"
    assert r.headers["content-disposition"].startswith("inline;")
    assert r.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in r.headers["content-security-policy"]
    r = client.get(url, headers={"Range": "bytes=1000-"})
    assert r.status_code == 206 and r.content == data[1000:]
    r = client.get(url, headers={"Range": "bytes=-5"})
    assert r.status_code == 206 and r.content == data[-5:]
    r = client.get(url, headers={"Range": f"bytes={len(data)}-"})
    assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{len(data)}"
    r = client.get(url, headers={"Range": "bytes=0-1,5-6"})
    assert r.status_code == 200 and r.content == data
    etag = r.headers["etag"]
    assert etag == f'"{hashlib.sha256(data).hexdigest()}"'
    r = client.get(url, headers={"Range": "bytes=0-9", "If-Range": etag})
    assert r.status_code == 206
    r = client.get(url, headers={"Range": "bytes=0-9", "If-Range": '"other"'})
    assert r.status_code == 200


