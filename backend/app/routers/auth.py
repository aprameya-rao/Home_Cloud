from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import delete, select

from ..deps import (
    DB,
    SESSION_COOKIE,
    CurrentUser,
    SettingsDep,
    audit,
    clear_session_cookie,
    client_ip,
    set_session_cookie,
)
from ..models import User, UserSession, utcnow
from ..schemas import LoginIn, UserOut
from ..security import new_token, token_hash, verify_password

router = APIRouter(prefix="/api/auth", tags=["auth"])
# How long a login waits for a free password-hashing slot before answering 429.
_HASH_WAIT_SECONDS = 5.0


def user_out(u: User) -> UserOut:
    return UserOut(id=str(u.id), username=u.username, is_admin=u.is_admin)


@router.post("/login", response_model=UserOut)
def login(body: LoginIn, request: Request, db: DB, settings: SettingsDep) -> UserOut:
    throttle = request.app.state.login_throttle
    ip = client_ip(request)
    if throttle.is_blocked(ip, body.username):
        raise HTTPException(429, "Too many failed login attempts; try again later")
    user = db.scalar(select(User).where(User.username == body.username))
    db.commit()  # do not hold a DB connection while hashing
    sem = request.app.state.password_semaphore
    if not sem.acquire(timeout=_HASH_WAIT_SECONDS):
        raise HTTPException(429, "Too many concurrent login attempts; try again shortly")
    try:
        ok = verify_password(user.password_hash if user else None, body.password)
    finally:
        sem.release()
    if not ok:
        throttle.record_failure(ip, body.username)
        audit(db, "login.failure", user=user, actor=body.username[:64], ip=ip)
        db.commit()
        raise HTTPException(401, "Invalid username or password")
    throttle.reset(ip, body.username)
    token = new_token()
    ttl = timedelta(hours=settings.session_ttl_hours)
    now = utcnow()
    # Opportunistic cleanup of this user's expired sessions.
    db.execute(delete(UserSession).where(UserSession.user_id == user.id,
                                         UserSession.expires_at <= now))
    db.add(UserSession(token_hash=token_hash(token), user_id=user.id, expires_at=now + ttl, ip=ip))
    audit(db, "login.success", user=user, ip=ip)
    db.commit()
    set_session_cookie(request, token, int(ttl.total_seconds()))
    return user_out(user)


@router.post("/logout", status_code=204)
def logout(request: Request, db: DB) -> Response:
    token = request.cookies.get(SESSION_COOKIE)
    if token and len(token) <= 256:
        sess = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash(token)))
        if sess is not None:
            audit(db, "logout", user=sess.user, ip=client_ip(request))
            db.delete(sess)
            db.commit()
    clear_session_cookie(request)
    return Response(status_code=204)


@router.get("/me", response_model=UserOut)
def me(user: CurrentUser) -> UserOut:
    return user_out(user)
