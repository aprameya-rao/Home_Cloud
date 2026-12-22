from __future__ import annotations

import logging
import os

from fastapi import APIRouter, Request
from sqlalchemy import func, select, text
from sqlalchemy.orm import selectinload

from ..config import VERSION
from ..deps import DB, BlobStoreDep, CurrentUser, SettingsDep
from ..models import STORED, File, Node, Replica
from ..replication import node_online_clause
from ..schemas import file_out

router = APIRouter(prefix="/api", tags=["system"])
log = logging.getLogger(__name__)


def hdd_status(hdd_path: str) -> str:
    if not hdd_path:
        return "disabled"
    if os.path.isdir(hdd_path) and os.access(hdd_path, os.R_OK | os.X_OK):
        return "ok"
    return "unavailable"


@router.get("/health")
def health(request: Request, blobstore: BlobStoreDep) -> dict:
    db_status = "ok"
    try:
        with request.app.state.sessionmaker() as s:
            s.execute(text("SELECT 1"))
    except Exception as e:
        log.warning("health: database check failed: %s", type(e).__name__)
        db_status = "error"
    try:
        bs = "ok" if blobstore.health() else "error"
    except Exception:
        bs = "error"
    return {"status": "ok", "version": VERSION, "db": db_status, "blobstore": bs}


@router.get("/overview")
def overview(_: CurrentUser, db: DB, settings: SettingsDep, blobstore: BlobStoreDep) -> dict:
    live = File.deleted_at.is_(None)
    count, total = db.execute(
        select(func.count(File.id), func.coalesce(func.sum(File.size), 0)).where(live)
    ).one()
    trashed = db.scalar(select(func.count(File.id)).where(File.deleted_at.is_not(None)))

    target = settings.replication_target
    stored_count = (
        select(func.count(Replica.id))
        .join(Node, Node.id == Replica.node_id)
        .where(
            Replica.file_id == File.id,
            Replica.status == STORED,
            Node.deregistered_at.is_(None),
        )
        .scalar_subquery()
    )
    fully = db.scalar(select(func.count(File.id)).where(live, stored_count >= target))

    registered = Node.deregistered_at.is_(None)
    total_nodes = db.scalar(select(func.count(Node.id)).where(registered))
    online = node_online_clause(settings)
    on_count, cap, used, free = db.execute(
        select(
            func.count(Node.id),
            func.coalesce(func.sum(Node.capacity_bytes), 0),
            func.coalesce(func.sum(Node.used_bytes), 0),
            func.coalesce(func.sum(Node.free_bytes), 0),
        ).where(online)
    ).one()

    try:
        bs = "ok" if blobstore.health() else "error"
    except Exception:
        bs = "error"

    recent = db.scalars(
        select(File)
        .where(live)
        .options(selectinload(File.replicas))
        .order_by(File.created_at.desc())
        .limit(10)
    ).all()
    return {
        "files": {"count": count, "bytes": int(total), "trashed": trashed},
        "replication": {
            "target": target,
            "fully_replicated": fully,
            "pending": count - fully,
        },
        "nodes": {
            "total": total_nodes,
            "online": on_count,
            "capacity_bytes": int(cap),
            "used_bytes": int(used),
            "free_bytes": int(free),
        },
        "primary": {"blobstore": bs, "hdd": hdd_status(settings.hdd_path)},
        "recent_files": [file_out(f).model_dump() for f in recent],
    }
