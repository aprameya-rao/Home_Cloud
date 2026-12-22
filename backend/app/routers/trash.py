from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import selectinload

from .. import paths
from ..blobstore import BlobStoreError
from ..db import set_lock_timeout
from ..deps import (
    DB,
    AdminUser,
    BlobStoreDep,
    CurrentUser,
    NodeClientFactoryDep,
    SettingsDep,
    audit,
    client_ip,
)
from ..models import File, utcnow
from ..replication import delete_file_rows, purge_node_blobs
from ..schemas import FileList, FileOut, file_out
from .files import load_file, name_taken

router = APIRouter(prefix="/api/trash", tags=["trash"])
log = logging.getLogger(__name__)


@router.get("", response_model=FileList)
def list_trash(_: CurrentUser, db: DB) -> FileList:
    rows = db.scalars(
        select(File)
        .where(File.deleted_at.is_not(None))
        .options(selectinload(File.replicas))
        .order_by(File.deleted_at.desc(), File.name)
    ).all()
    return FileList(files=[file_out(f) for f in rows])


@router.post("/{file_id}/restore", response_model=FileOut)
def restore(file_id: str, request: Request, user: CurrentUser, db: DB) -> FileOut:
    f = load_file(db, file_id, trashed=True, lock=True)
    if name_taken(db, f.folder, f.name):
        raise HTTPException(409, "A file with the original name exists again; rename it first")
    f.deleted_at = None
    f.updated_at = utcnow()
    audit(db, "file.restore", user=user, target=f.id, ip=client_ip(request),
          detail={"path": paths.join(f.folder, f.name)})
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, "A file with the original name exists again") from e
    return file_out(f)


@router.delete("/{file_id}", status_code=204)
def purge(
    file_id: str,
    request: Request,
    user: AdminUser,
    db: DB,
    blobstore: BlobStoreDep,
    node_clients: NodeClientFactoryDep,
    settings: SettingsDep,
) -> Response:
    set_lock_timeout(db, settings.lock_timeout_seconds)
    f = load_file(db, file_id, trashed=True, lock=True)
    try:
        blobstore.delete(str(f.id))
    except BlobStoreError as e:
        log.error("purge %s: primary store delete failed: %s", f.id, e)
        raise HTTPException(503, "Primary storage is unavailable; nothing was purged") from e
    warnings = purge_node_blobs(db, f, node_clients, settings)
    detail = {"path": paths.join(f.folder, f.name), "sha256": f.sha256, "size": f.size}
    if warnings:
        detail["warnings"] = warnings
    audit(db, "file.purge", user=user, target=f.id, ip=client_ip(request), detail=detail)
    delete_file_rows(db, f)
    db.commit()
    return Response(status_code=204)
