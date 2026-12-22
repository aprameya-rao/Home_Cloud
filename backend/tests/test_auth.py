from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.models import AuditEvent, UserSession
from app.security import token_hash

from .conftest import ADMIN_PASSWORD, login


def test_health_is_public(anon):
    r = anon.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": "0.1.0", "db": "ok", "blobstore": "ok"}


def test_protected_endpoints_need_login(anon):
    for path in ["/api/auth/me", "/api/overview", "/api/files", "/api/trash", "/api/nodes",
                 "/api/search?q=a", "/api/hdd"]:
        assert anon.get(path).status_code == 401, path


def test_login_me_logout(anon, db):
    r = login(anon)
    assert r.status_code == 200
    body = r.json()
    assert body["username"] == "admin" and body["is_admin"] is True and body["id"]
    cookie = r.headers["set-cookie"]
    assert "hc_session=" in cookie and "HttpOnly" in cookie
    assert "SameSite=Strict" in cookie and "Path=/" in cookie and "Secure" not in cookie
    token = anon.cookies.get("hc_session")
    # only the hash is stored
    stored = db.scalars(select(UserSession.token_hash)).all()
    assert stored == [token_hash(token)]
    assert anon.get("/api/auth/me").json()["username"] == "admin"

    r = anon.post("/api/auth/logout")
    assert r.status_code == 204
    assert "Max-Age=0" in r.headers["set-cookie"]
    anon.cookies.clear()
    anon.cookies.set("hc_session", token)
    assert anon.get("/api/auth/me").status_code == 401
    actions = db.scalars(select(AuditEvent.action).order_by(AuditEvent.id)).all()
    assert actions[-2:] == ["login.success", "logout"]


def test_bad_credentials(anon, db):
    assert login(anon, password="wrong-password").status_code == 401
    assert login(anon, username="nobody").status_code == 401
    events = db.scalars(select(AuditEvent).where(AuditEvent.action == "login.failure")).all()
    assert len(events) == 2


def test_login_throttle(anon):
    for _ in range(5):
        assert login(anon, password="nope-nope").status_code == 401
    # throttled even with the right password
    assert login(anon).status_code == 429
    # other usernames from the same IP are not affected
    assert login(anon, username="other", password="x").status_code == 401


def test_csrf_header_required(app):
    with TestClient(app) as c:
        r = c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD})
        assert r.status_code == 403
        r = c.post("/api/auth/login", json={"username": "admin", "password": ADMIN_PASSWORD},
                   headers={"X-HomeCloud": "1"})
        assert r.status_code == 200
        assert c.post("/api/auth/logout").status_code == 403
        assert c.delete("/api/files/00000000-0000-0000-0000-000000000000").status_code == 403
        assert c.get("/api/auth/me").status_code == 200  # GET needs no header
        # node-agent endpoints are exempt (bearer auth instead)
        assert c.post("/api/node-agent/heartbeat", json={}).status_code != 403


def test_session_expiry(client, clean_db):
    with clean_db.begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    assert client.get("/api/auth/me").status_code == 401


def test_session_slides(client, db, settings):
    db.execute(text("UPDATE sessions SET expires_at = now() + interval '1 hour'"))
    db.commit()
    r = client.get("/api/auth/me")
    assert r.status_code == 200
    assert "hc_session=" in r.headers.get("set-cookie", "")
    db.expire_all()
    s = db.scalars(select(UserSession)).one()
    remaining = s.expires_at - db.scalar(text("select now()"))
    assert remaining > timedelta(hours=settings.session_ttl_hours) - timedelta(minutes=5)


def test_admin_bootstrap_requires_password(settings, blobstore, clean_db):
    import pytest

    from app.main import create_app

    bad = settings.model_copy(update={"admin_password": None})
    with pytest.raises(RuntimeError), TestClient(create_app(bad, blobstore=blobstore)):
        pass
