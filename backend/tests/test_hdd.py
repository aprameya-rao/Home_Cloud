import os

import pytest
from fastapi.testclient import TestClient

from app.main import create_app

from .conftest import login


@pytest.fixture
def tree(hdd_root, tmp_path):
    (hdd_root / "Photos" / "2020").mkdir(parents=True)
    (hdd_root / "Photos" / "b.jpg").write_bytes(b"jpegdata")
    (hdd_root / "Photos" / "A.png").write_bytes(b"png")
    (hdd_root / "Photos" / ".thumbs").mkdir()
    (hdd_root / "Photos" / ".DS_Store").write_bytes(b"x")
    (hdd_root / "zeta.txt").write_text("hello")
    (hdd_root / "Music").mkdir()
    secret = tmp_path / "secret"
    secret.mkdir()
    (secret / "passwd").write_text("root:x")
    os.symlink(secret, hdd_root / "escape_dir")
    os.symlink(secret / "passwd", hdd_root / "escape_file")
    os.symlink(hdd_root / "zeta.txt", hdd_root / "inner_link.txt")
    os.symlink(hdd_root / "nowhere", hdd_root / "broken")
    return hdd_root


def test_list_root(client, tree):
    r = client.get("/api/hdd")
    assert r.status_code == 200
    body = r.json()
    assert body["path"] == "/" and body["parent"] is None
    names = [(e["name"], e["type"]) for e in body["entries"]]
    assert names == [("Music", "dir"), ("Photos", "dir"), ("inner_link.txt", "file"),
                     ("zeta.txt", "file")]
    zeta = body["entries"][-1]
    assert zeta["size"] == 5 and zeta["modified"].endswith("Z")


def test_list_subdir_dirs_first_hidden_omitted(client, tree):
    body = client.get("/api/hdd?path=/Photos").json()
    assert body["parent"] == "/"
    assert [e["name"] for e in body["entries"]] == ["2020", "A.png", "b.jpg"]


def test_content(client, tree):
    r = client.get("/api/hdd/content?path=/Photos/b.jpg")
    assert r.status_code == 200 and r.content == b"jpegdata"
    assert r.headers["content-type"] == "image/jpeg"
    assert r.headers["content-disposition"].startswith("attachment;")
    r = client.get("/api/hdd/content?path=/Photos/b.jpg&inline=1")
    assert r.headers["content-disposition"].startswith("inline;")
    assert client.get("/api/hdd/content?path=/inner_link.txt").content == b"hello"


@pytest.mark.parametrize(
    "url,status",
    [
        ("/api/hdd?path=/escape_dir", 403),
        ("/api/hdd/content?path=/escape_file", 403),
        ("/api/hdd/content?path=/escape_dir/passwd", 403),
        ("/api/hdd?path=/../", 400),
        ("/api/hdd?path=/Photos/../..", 400),
        ("/api/hdd/content?path=/../secret/passwd", 400),
        ("/api/hdd/content?path=Photos/b.jpg", 400),
        ("/api/hdd/content?path=/Photos%5Cb.jpg", 400),
        ("/api/hdd/content?path=/Photos/%00", 400),
        ("/api/hdd/content?path=/Photos/.DS_Store", 404),
        ("/api/hdd?path=/Photos/.thumbs", 404),
        ("/api/hdd?path=/missing", 404),
        ("/api/hdd/content?path=/missing.txt", 404),
        ("/api/hdd/content?path=/broken", 404),
        ("/api/hdd/content?path=/Photos", 400),
        ("/api/hdd?path=/zeta.txt", 400),
    ],
)
def test_traversal_and_errors(client, tree, url, status):
    assert client.get(url).status_code == status


def test_hdd_unavailable(settings, blobstore, clean_db, tmp_path):
    app = create_app(settings.model_copy(update={"hdd_path": str(tmp_path / "gone")}),
                     blobstore=blobstore)
    with TestClient(app, headers={"X-HomeCloud": "1"}) as c:
        login(c)
        assert c.get("/api/hdd").status_code == 503
        assert c.get("/api/hdd/content?path=/a").status_code == 503
        assert c.get("/api/overview").json()["primary"]["hdd"] == "unavailable"


def test_hdd_disabled(settings, blobstore, clean_db):
    app = create_app(settings.model_copy(update={"hdd_path": ""}), blobstore=blobstore)
    with TestClient(app, headers={"X-HomeCloud": "1"}) as c:
        login(c)
        assert c.get("/api/hdd").status_code == 404
        assert c.get("/api/hdd/content?path=/a").status_code == 404
        assert c.get("/api/overview").json()["primary"]["hdd"] == "disabled"
