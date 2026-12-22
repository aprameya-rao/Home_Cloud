"""SeaweedFS filer round-trip. Run with: scripts/test.sh -m seaweed (needs Docker)."""

from __future__ import annotations

import io
import os
import shutil
import subprocess
import time
import uuid

import httpx
import pytest

from app.blobstore import BlobNotFound, SeaweedFilerBlobStore

pytestmark = pytest.mark.seaweed

IMAGE = os.environ.get("HC_TEST_SEAWEED_IMAGE", "chrislusf/seaweedfs:latest")


@pytest.fixture(scope="module")
def filer_url():
    if not shutil.which("docker"):
        pytest.skip("docker not available")
    name = f"hc-backend-test-seaweed-{uuid.uuid4().hex[:8]}"
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", name, "-p", "127.0.0.1::8888", IMAGE,
         "server", "-filer", "-dir=/data", "-volume.max=5"],
        check=True, capture_output=True,
    )
    try:
        port = subprocess.run(["docker", "port", name, "8888/tcp"], check=True,
                              capture_output=True, text=True).stdout.split(":")[-1].strip()
        url = f"http://127.0.0.1:{port}"
        deadline = time.time() + 90
        store = SeaweedFilerBlobStore(url, "/homecloud/files")
        while time.time() < deadline:
            # health OK and a write succeeds (volumes allocated) => ready
            if store.health():
                try:
                    k = str(uuid.uuid4())
                    store.put(k, io.BytesIO(b"probe"), 5)
                    store.delete(k)
                    break
                except Exception:
                    pass
            time.sleep(1)
        else:
            pytest.fail("SeaweedFS did not become ready")
        yield url
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def test_put_get_delete_roundtrip(filer_url):
    store = SeaweedFilerBlobStore(filer_url, "/homecloud/files")
    assert store.health()
    key = str(uuid.uuid4())
    data = os.urandom(3 * 1024 * 1024 + 123)  # > 1 chunk, binary
    store.put(key, io.BytesIO(data), len(data))

    reader = store.open(key)
    assert reader.size == len(data)
    assert b"".join(reader.iter_chunks()) == data

    # overwrite is allowed (same key)
    store.put(key, io.BytesIO(b"v2"), 2)
    assert b"".join(store.open(key).iter_chunks()) == b"v2"

    # it lives at {prefix}/{key}
    r = httpx.get(f"{filer_url}/homecloud/files/{key}")
    assert r.status_code == 200 and r.content == b"v2"

    store.delete(key)
    with pytest.raises(BlobNotFound):
        store.open(key)
    store.delete(key)  # idempotent


def test_empty_file(filer_url):
    store = SeaweedFilerBlobStore(filer_url, "/homecloud/files")
    key = str(uuid.uuid4())
    store.put(key, io.BytesIO(b""), 0)
    assert b"".join(store.open(key).iter_chunks()) == b""
    store.delete(key)


def test_health_false_when_unreachable():
    assert not SeaweedFilerBlobStore("http://127.0.0.1:9", "/x").health()


def test_range_read(filer_url):
    """Contract 5.7: the primary copy is read with a filer Range GET."""
    store = SeaweedFilerBlobStore(filer_url, "/homecloud/files")
    key = str(uuid.uuid4())
    data = os.urandom(2 * 1024 * 1024 + 77)
    store.put(key, io.BytesIO(data), len(data))
    for start, end in [(0, 0), (5, 1_500_000), (len(data) - 10, len(data) - 1)]:
        reader = store.open(key, start, end)
        assert reader.size == end - start + 1
        assert b"".join(reader.iter_chunks()) == data[start:end + 1]
    store.delete(key)
