from __future__ import annotations

import os
from pathlib import Path

import pytest
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from alembic import command
from app.blobstore import LocalDirBlobStore
from app.config import Settings
from app.main import create_app
from app.worker import Worker

from .fakenode import FakeNode

BACKEND = Path(__file__).resolve().parent.parent
ADMIN_PASSWORD = "correct-horse-battery"
ENROLL = "enroll-token-for-tests-0123456789"
TABLES = "audit_events, pending_blob_deletes, replicas, nodes, files, sessions, users"


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("HC_TEST_DATABASE_URL")
    if not url:
        pytest.skip("HC_TEST_DATABASE_URL not set (run scripts/test.sh)")
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.attributes["database_url"] = url
    cfg.attributes["configure_logging"] = False
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def clean_db(database_url: str):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield engine
    engine.dispose()


@pytest.fixture
def hdd_root(tmp_path: Path) -> Path:
    root = tmp_path / "hdd"
    root.mkdir()
    return root


@pytest.fixture
def settings(database_url: str, hdd_root: Path) -> Settings:
    return Settings(
        database_url=database_url,
        node_enroll_token=ENROLL,
        admin_username="admin",
        admin_password=ADMIN_PASSWORD,
        hdd_path=str(hdd_root),
        max_upload_bytes=8 * 1024 * 1024,
        replication_target=1,
        node_allow_loopback=True,  # fake nodes listen on 127.0.0.1
    )


@pytest.fixture
def blobstore(tmp_path: Path) -> LocalDirBlobStore:
    return LocalDirBlobStore(str(tmp_path / "blobs"))


@pytest.fixture
def app(settings: Settings, blobstore: LocalDirBlobStore, clean_db):
    return create_app(settings, blobstore=blobstore)


@pytest.fixture
def anon(app):
    with TestClient(app, headers={"X-HomeCloud": "1"}) as c:
        yield c


def login(client: TestClient, username: str = "admin", password: str = ADMIN_PASSWORD):
    return client.post("/api/auth/login", json={"username": username, "password": password})


@pytest.fixture
def client(anon: TestClient) -> TestClient:
    r = login(anon)
    assert r.status_code == 200, r.text
    return anon


@pytest.fixture
def db(app):
    with app.state.sessionmaker() as s:
        yield s


@pytest.fixture
def worker(app, settings, blobstore) -> Worker:
    return Worker(settings, app.state.sessionmaker, blobstore, app.state.node_client_factory)


@pytest.fixture
def make_node():
    nodes: list[FakeNode] = []

    def factory(**kw) -> FakeNode:
        n = FakeNode(**kw)
        n.start()
        nodes.append(n)
        return n

    yield factory
    for n in nodes:
        n.stop()


def register(client: TestClient, node: FakeNode, name: str | None = None, **stats):
    body = {
        "name": name or node.name,
        "enroll_token": ENROLL,
        "base_url": node.url,
        "agent_version": "0.1.0",
        "capacity_bytes": 10_000_000,
        "used_bytes": node.used,
        "free_bytes": stats.pop("free_bytes", node.free),
        "quota_bytes": None,
        "blob_count": len(node.blobs),
    }
    body.update(stats)
    r = client.post("/api/node-agent/register", json=body)
    assert r.status_code == 200, r.text
    node.token = r.json()["node_token"]
    node.node_id = r.json()["node_id"]
    return r.json()


def upload(client: TestClient, name: str, data: bytes, folder: str = "/",
           ctype: str = "text/plain"):
    return client.post("/api/files", files={"file": (name, data, ctype)}, data={"folder": folder})
