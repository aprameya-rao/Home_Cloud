import uuid

from sqlalchemy import select

from app.models import AuditEvent, File, User
from app.security import hash_password

from .conftest import login, upload


def test_trash_list_restore(client):
    a = upload(client, "a.txt", b"a").json()
    b = upload(client, "b.txt", b"b").json()
    client.delete(f"/api/files/{a['id']}")
    client.delete(f"/api/files/{b['id']}")
    t = client.get("/api/trash").json()["files"]
    assert [f["name"] for f in t] == ["b.txt", "a.txt"]  # newest deletion first
    assert all(f["deleted_at"] for f in t)

    r = client.post(f"/api/trash/{a['id']}/restore")
    assert r.status_code == 200 and r.json()["deleted_at"] is None
    assert client.get(f"/api/files/{a['id']}").status_code == 200
    assert client.post(f"/api/trash/{a['id']}/restore").status_code == 404


def test_restore_conflict(client):
    a = upload(client, "a.txt", b"a").json()
    client.delete(f"/api/files/{a['id']}")
    upload(client, "a.txt", b"other")
    assert client.post(f"/api/trash/{a['id']}/restore").status_code == 409


def test_purge_admin_only(client, db, blobstore, anon):
    a = upload(client, "a.txt", b"a").json()
    assert client.delete(f"/api/trash/{a['id']}").status_code == 404  # not in trash
    client.delete(f"/api/files/{a['id']}")

    db.add(User(username="bob", password_hash=hash_password("bob-password-123"), is_admin=False))
    db.commit()
    client.post("/api/auth/logout")
    client.cookies.clear()
    assert login(client, "bob", "bob-password-123").status_code == 200
    assert client.delete(f"/api/trash/{a['id']}").status_code == 403
    client.post("/api/auth/logout")
    client.cookies.clear()
    login(client)

    assert client.delete(f"/api/trash/{a['id']}").status_code == 204
    assert db.get(File, uuid.UUID(a["id"])) is None
    assert client.get("/api/trash").json()["files"] == []
    import pytest

    from app.blobstore import BlobNotFound

    with pytest.raises(BlobNotFound):
        blobstore.open(a["id"])
    assert db.scalars(select(AuditEvent).where(AuditEvent.action == "file.purge")).one()
