from app.security import LoginThrottle, hash_password, verify_password


def test_password_roundtrip():
    h = hash_password("a-long-password")
    assert h.startswith("$argon2id$")
    assert verify_password(h, "a-long-password")
    assert not verify_password(h, "wrong")
    assert not verify_password(None, "anything")
    assert not verify_password("garbage", "anything")


def test_throttle_window(monkeypatch):
    t = LoginThrottle(max_failures=5, window_seconds=300)
    clock = [1000.0]
    monkeypatch.setattr("app.security.time.monotonic", lambda: clock[0])
    for _ in range(4):
        t.record_failure("1.2.3.4", "Admin")
    assert not t.is_blocked("1.2.3.4", "admin")
    t.record_failure("1.2.3.4", "admin")
    assert t.is_blocked("1.2.3.4", "ADMIN")
    assert not t.is_blocked("5.6.7.8", "admin")
    clock[0] += 301
    assert not t.is_blocked("1.2.3.4", "admin")
