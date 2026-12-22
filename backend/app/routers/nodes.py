from __future__ import annotations

import uuid

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import func, select

from ..db import set_lock_timeout
from ..deps import DB, AdminUser, CurrentUser, SettingsDep, audit, client_ip
from ..models import STORED, Node, Replica
from ..replication import revoke_node
from ..schemas import NodeList, NodeOut, node_out

router = APIRouter(prefix="/api/nodes", tags=["nodes"])


@router.get("", response_model=NodeList)
def list_nodes(_: CurrentUser, db: DB, settings: SettingsDep) -> NodeList:
    counts = dict(
        db.execute(
            select(Replica.node_id, func.count(Replica.id))
            .where(Replica.status == STORED)
            .group_by(Replica.node_id)
        ).all()
    )
    # Every node row is listed: registered ones, revoked ones (so an admin can approve them)
    # and approved ones that have not registered again yet (awaiting_registration).
    nodes = db.scalars(select(Node).order_by(Node.name)).all()
    return NodeList(nodes=[node_out(n, settings, counts.get(n.id, 0)) for n in nodes])


def _node_id(node_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(node_id)
    except ValueError as e:
        raise HTTPException(404, "Node not found") from e


@router.delete("/{node_id}", status_code=204)
def deregister(node_id: str, request: Request, user: AdminUser, db: DB, settings: SettingsDep
               ) -> Response:
    """Revoke (contract 5.2): token dropped, replicas missing, register refused (403)."""
    set_lock_timeout(db, settings.lock_timeout_seconds)
    node = db.scalar(
        select(Node).where(Node.id == _node_id(node_id), Node.revoked_at.is_(None))
        .with_for_update()
    )
    if node is None:
        raise HTTPException(404, "Node not found")
    revoke_node(db, node)
    audit(db, "node.revoke", user=user, target=node.id, ip=client_ip(request),
          detail={"name": node.name})
    db.commit()
    return Response(status_code=204)


@router.post("/{node_id}/approve", response_model=NodeOut)
def approve(node_id: str, request: Request, user: AdminUser, db: DB, settings: SettingsDep
            ) -> NodeOut:
    """Allow a revoked node to register again (it gets a new token when it does)."""
    node = db.scalar(select(Node).where(Node.id == _node_id(node_id)).with_for_update())
    if node is None:
        raise HTTPException(404, "Node not found")
    if node.revoked_at is not None:
        node.revoked_at = None
        audit(db, "node.approve", user=user, target=node.id, ip=client_ip(request),
              detail={"name": node.name})
        db.commit()
    count = db.scalar(select(func.count(Replica.id)).where(
        Replica.node_id == node.id, Replica.status == STORED)) or 0
    return node_out(node, settings, count)
