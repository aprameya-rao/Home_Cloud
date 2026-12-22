import hashlib

from sqlalchemy import select

from app.models import AuditEvent

from .conftest import upload


def test_upload_get_download(client, blobstore):
    data = b"hello world\n" * 100
    r = upload(client, "hello.txt", data, folder="/docs")
    assert r.status_code == 201, r.text
    f = r.json()
    assert f["name"] == "hello.txt" and f["folder"] == "/docs" and f["size"] == len(data)
    assert f["sha256"] == hashlib.sha256(data).hexdigest()
    assert f["mime"] == "text/plain" and f["deleted_at"] is None
    assert f["copies"] == 1 and f["replicas"] == []
    assert f["created_at"].endswith("Z")

    assert client.get(f"/api/files/{f['id']}").json() == f
    r = client.get(f"/api/files/{f['id']}/content")
    assert r.status_code == 200 and r.content == data
    assert r.headers["content-type"].startswith("text/plain")
    assert r.headers["content-disposition"].startswith("attachment;")
    assert r.headers["x-content-type-options"] == "nosniff"
    r = client.get(f"/api/files/{f['id']}/content?inline=1")
    assert r.headers["content-disposition"].startswith("inline;")


def test_mime_fallback_and_unicode_disposition(client):
    r = upload(client, "Fotó €.jpg", b"\xff\xd8\xff", ctype="application/octet-stream")
    assert r.status_code == 201
    f = r.json()
    assert f["mime"] == "image/jpeg"
    r = client.get(f"/api/files/{f['id']}/content")
    cd = r.headers["content-disposition"]
    assert "filename*=UTF-8''Fot%C3%B3%20%E2%82%AC.jpg" in cd
    assert 'filename="Fot_ _.jpg"' in cd
    r = upload(client, "blob.unknownext", b"x", ctype="application/octet-stream")
    assert r.json()["mime"] == "application/octet-stream"


def test_upload_validation(client):
    assert upload(client, "a.txt", b"x", folder="a/b").status_code == 400
    assert upload(client, "a.txt", b"x", folder="/a/../b").status_code == 400
    assert upload(client, "..", b"x").status_code == 400
    assert upload(client, "a\\b", b"x").status_code == 400


def test_upload_conflict_and_too_large(client, settings):
    assert upload(client, "a.txt", b"1").status_code == 201
    assert upload(client, "a.txt", b"2").status_code == 409
    assert upload(client, "a.txt", b"2", folder="/other").status_code == 201
    big = b"x" * (settings.max_upload_bytes + 1)
    assert upload(client, "big.bin", big).status_code == 413
    huge_cl = client.post(
        "/api/files", content=b"x",
        headers={"Content-Length": str(settings.max_upload_bytes * 4),
                 "Content-Type": "multipart/form-data; boundary=x"},
    )
    assert huge_cl.status_code == 413


def test_folder_listing(client):
    for folder, name in [("/", "root.txt"), ("/a", "1.txt"), ("/a/b", "2.txt"),
                         ("/a/b/c", "3.txt"), ("/a/B2", "4.txt"), ("/z_%", "5.txt")]:
        assert upload(client, name, b"x", folder=folder).status_code == 201
    r = client.get("/api/files").json()
    assert r["folder"] == "/" and r["parent"] is None
    assert r["folders"] == ["a", "z_%"]
    assert [f["name"] for f in r["files"]] == ["root.txt"]
    r = client.get("/api/files?folder=/a").json()
    assert r["parent"] == "/" and r["folders"] == ["b", "B2"]
    assert [f["name"] for f in r["files"]] == ["1.txt"]
    r = client.get("/api/files?folder=/a/b/").json()
    assert r["folder"] == "/a/b" and r["parent"] == "/a" and r["folders"] == ["c"]
    assert client.get("/api/files?folder=/nope").json()["files"] == []
    assert client.get("/api/files?folder=/a/../etc").status_code == 400


def test_rename_move_and_conflicts(client, db):
    a = upload(client, "a.txt", b"a").json()
    upload(client, "b.txt", b"b")
    r = client.patch(f"/api/files/{a['id']}", json={"name": "b.txt"})
    assert r.status_code == 409
    r = client.patch(f"/api/files/{a['id']}", json={"name": "c.txt"})
    assert r.status_code == 200 and r.json()["name"] == "c.txt"
    r = client.patch(f"/api/files/{a['id']}", json={"folder": "/x/y"})
    assert r.status_code == 200 and r.json()["folder"] == "/x/y"
    assert client.get("/api/files?folder=/x").json()["folders"] == ["y"]
    assert client.patch(f"/api/files/{a['id']}", json={"folder": "x"}).status_code == 400
    assert client.patch(f"/api/files/{a['id']}", json={"name": "../e"}).status_code == 400
    assert client.patch("/api/files/not-a-uuid", json={"name": "q"}).status_code == 404
    actions = db.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
    assert "file.rename" in actions and "file.move" in actions


def test_delete_hides_file(client, blobstore):
    f = upload(client, "a.txt", b"a").json()
    assert client.delete(f"/api/files/{f['id']}").status_code == 204
    assert client.get(f"/api/files/{f['id']}").status_code == 404
    assert client.get(f"/api/files/{f['id']}/content").status_code == 404
    assert client.delete(f"/api/files/{f['id']}").status_code == 404
    assert client.get("/api/files").json()["files"] == []
    # the primary copy is untouched by a soft delete
    assert blobstore.open(f["id"]).size == 1
    # the name is free again
    assert upload(client, "a.txt", b"new").status_code == 201


def test_search(client):
    upload(client, "Holiday Photo.JPG", b"1", folder="/p")
    upload(client, "holiday-notes.txt", b"2")
    upload(client, "100%_done.txt", b"3")
    upload(client, "other.txt", b"4")
    gone = upload(client, "holiday-old.txt", b"5").json()
    client.delete(f"/api/files/{gone['id']}")
    names = sorted(f["name"] for f in client.get("/api/search?q=HOLIDAY").json()["files"])
    assert names == ["Holiday Photo.JPG", "holiday-notes.txt"]
    hits = client.get("/api/search?q=%25_").json()["files"]
    assert [f["name"] for f in hits] == ["100%_done.txt"]
    assert client.get("/api/search?q=").json() == {"files": []}


def test_download_503_when_no_copy(client, blobstore):
    f = upload(client, "a.txt", b"a").json()
    blobstore.delete(f["id"])
    assert client.get(f"/api/files/{f['id']}/content").status_code == 503


def test_overview(client, make_node):
    from .conftest import register

    upload(client, "a.txt", b"12345")
    gone = upload(client, "b.txt", b"12").json()
    client.delete(f"/api/files/{gone['id']}")
    node = make_node()
    register(client, node)
    o = client.get("/api/overview").json()
    assert o["files"] == {"count": 1, "bytes": 5, "trashed": 1}
    assert o["replication"] == {"target": 1, "fully_replicated": 0, "pending": 1}
    assert o["nodes"]["total"] == 1 and o["nodes"]["online"] == 1
    assert o["nodes"]["free_bytes"] == node.free and o["nodes"]["capacity_bytes"] == 10_000_000
    assert o["primary"] == {"blobstore": "ok", "hdd": "ok"}
    assert [f["name"] for f in o["recent_files"]] == ["a.txt"]
