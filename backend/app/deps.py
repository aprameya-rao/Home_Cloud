"""Shared FastAPI dependencies: settings, current user, audit logging."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .blobstore import BlobStore
from .config import Settings
from .db import get_db
from .models import AuditEvent, User, UserSession, utcnow
from .nodeclient import NodeClientFactory
from .security import token_hash

log = logging.getLogger("homecloud.audit")

SESSION_COOKIE = "hc_session"
# Sliding expiry is only written back when it moved by at least this much.
_SLIDE_GRANULARITY = timedelta(minutes=1)


def get_settings_dep(request: Request) -> Settings:
    return request.app.state.settings


def get_blobstore(request: Request) -> BlobStore:
    return request.app.state.blobstore


def get_node_client_factory(request: Request) -> NodeClientFactory:
    return request.app.state.node_client_factory


DB = Annotated[Session, Depends(get_db)]
SettingsDep = Annotated[Settings, Depends(get_settings_dep)]
BlobStoreDep = Annotated[BlobStore, Depends(get_blobstore)]
NodeClientFactoryDep = Annotated[NodeClientFactory, Depends(get_node_client_factory)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def set_session_cookie(request: Request, token: str, max_age: int) -> None:
    """Ask the session middleware to (re)issue the cookie on this response."""
    request.state.hc_set_cookie = (token, max_age)


def clear_session_cookie(request: Request) -> None:
    request.state.hc_set_cookie = ("", 0)


def current_user(request: Request, db: DB, settings: SettingsDep) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or len(token) > 256:
        raise HTTPException(401, "Not authenticated")
    now = utcnow()
    sess = db.scalar(select(UserSession).where(UserSession.token_hash == token_hash(token)))
    if sess is None or sess.expires_at <= now:
        if sess is not None:
            db.delete(sess)
            db.commit()
        raise HTTPException(401, "Not authenticated")
    ttl = timedelta(hours=settings.session_ttl_hours)
    new_expiry = now + ttl
    if new_expiry - sess.expires_at >= _SLIDE_GRANULARITY:
        sess.expires_at = new_expiry
        db.commit()
        set_session_cookie(request, token, int(ttl.total_seconds()))
    request.state.user = sess.user
    return sess.user


CurrentUser = Annotated[User, Depends(current_user)]


def admin_user(user: CurrentUser) -> User:
    if not user.is_admin:
        raise HTTPException(403, "Admin only")
    return user


AdminUser = Annotated[User, Depends(admin_user)]


def audit(
    db: Session,
    action: str,
    *,
    user: User | None = None,
    actor: str | None = None,
    target: str | uuid.UUID | None = None,
    ip: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    """Add an audit event to the current transaction (caller commits)."""
    db.add(
        AuditEvent(
            action=action,
            user_id=user.id if user else None,
            actor=actor or (user.username if user else None),
            target=str(target) if target is not None else None,
            ip=ip,
            detail=detail,
        )
    )
    who = actor or (user.username if user else None)
    # %r escapes newlines/control characters: user-supplied names cannot forge log lines.
    log.info("audit action=%s actor=%r target=%r", action, who,
             str(target) if target is not None else None)
