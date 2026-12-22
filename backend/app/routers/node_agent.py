"""Node-facing API (contract section 2). Bearer-token auth, no cookies, no CSRF header."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..db import set_lock_timeout
from ..deps import DB, SettingsDep, audit, client_ip
from ..models import Node, utcnow
from ..nodeurl import NodeUrlError, check_node_base_url
from ..replication import check_blob_count, on_reregister
from ..schemas import HeartbeatIn, HeartbeatOut, RegisterIn, RegisterOut, iso
from ..security import constant_time_equals, new_token, token_hash

router = APIRouter(prefix="/api/node-agent", tags=["node-agent"])
log = logging.getLogger(__name__)


def _checked_url(url: str, settings) -> str:  # noqa: ANN001
    try:
        return check_node_base_url(url, settings)
    except NodeUrlError as e:
        raise HTTPException(422, f"base_url: {e}") from e


def _apply_stats(node: Node, body: HeartbeatIn | RegisterIn, base_url: str) -> None:
    node.base_url = base_url
    node.agent_version = body.agent_version
    node.capacity_bytes = body.capacity_bytes
    node.used_bytes = body.used_bytes
    node.free_bytes = body.free_bytes
    node.quota_bytes = body.quota_bytes
    node.blob_count = body.blob_count
    node.last_seen_at = utcnow()
    node.status = "online"


@router.post("/register", response_model=RegisterOut)
def register(body: RegisterIn, request: Request, db: DB, settings: SettingsDep) -> RegisterOut:
    enroll = settings.node_enroll_token.get_secret_value()
    if not constant_time_equals(body.enroll_token, enroll):
        log.warning("node registration with a bad enroll token from %s", client_ip(request))
        raise HTTPException(401, "Invalid enrollment token")
    base_url = _checked_url(body.base_url, settings)

    node = db.scalar(select(Node).where(Node.name == body.name).with_for_update())
    if node is not None and node.revoked_at is not None:
        log.warning("registration of revoked node %r from %s refused", body.name,
                    client_ip(request))
        raise HTTPException(403, "node revoked")
    rotated = node is not None
    if node is None:
        node = Node(id=uuid.uuid4(), name=body.name, registered_at=utcnow())
        db.add(node)
    elif node.deregistered_at is not None:
        node.deregistered_at = None
        node.registered_at = utcnow()
    token = new_token()
    node.node_token = token
    node.token_hash = token_hash(token)
    _apply_stats(node, body, base_url)
    if rotated:
        db.flush()
        on_reregister(db, node)
    audit(db, "node.register", actor=f"node:{body.name}", target=node.id, ip=client_ip(request),
          detail={"name": body.name, "base_url": base_url, "rotated": rotated})
    try:
        db.commit()
    except IntegrityError as e:  # concurrent first registration with the same name
        db.rollback()
        raise HTTPException(409, "Registration conflict; retry") from e
    log.info("node %s registered (rotated=%s) at %s", body.name, rotated, base_url)
    return RegisterOut(node_id=str(node.id), node_token=token)


@router.post("/heartbeat", response_model=HeartbeatOut)
def heartbeat(body: HeartbeatIn, request: Request, db: DB, settings: SettingsDep
              ) -> HeartbeatOut:
    auth = request.headers.get("authorization", "")
    scheme, _, token = auth.partition(" ")
    if scheme.lower() != "bearer" or not token or len(token) > 512:
        raise HTTPException(401, "Missing or invalid node token")
    set_lock_timeout(db, settings.lock_timeout_seconds)
    node = db.scalar(
        select(Node).where(
            Node.token_hash == token_hash(token.strip()), Node.deregistered_at.is_(None),
            Node.revoked_at.is_(None),
        ).with_for_update()
    )
    if node is None:
        raise HTTPException(401, "Unknown node token; re-register")
    base_url = _checked_url(body.base_url, settings)
    was_offline = node.status != "online"
    _apply_stats(node, body, base_url)
    check_blob_count(db, node, body.blob_count)
    db.commit()
    if was_offline:
        log.info("node %s is back online", node.name)
    return HeartbeatOut(ok=True, node_id=str(node.id), server_time=iso(utcnow()))
