from __future__ import annotations

import hashlib
import logging
import mimetypes
import re
import uuid
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi import File as FormFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from .. import paths
from ..blobstore import CHUNK, BlobStoreError
from ..db import release_db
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
from ..models import ACTIVE_REPLICA_STATUSES, STORED, File, Node, Replica, utcnow
from ..nodeclient import NodeUnavailable
from ..replication import (
    _add_replicas,
    _candidate_nodes,
    mark_corrupt,
    node_online_clause,
    place_new_file,
    request_replication,
)
from ..schemas import FileList, FileOut, FilePatch, FolderListing, file_out

router = APIRouter(prefix="/api", tags=["files"])
log = logging.getLogger(__name__)

_MIME_PART = r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]{0,126}"
_MIME_RE = re.compile(f"{_MIME_PART}/{_MIME_PART}")
_CONTENT_CSP = (
    "sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; "
    "style-src 'unsafe-inline'"
)


# --------------------------------------------------------------------------- helpers


def bad_path(e: paths.PathError) -> HTTPException:
    return HTTPException(400, str(e))


def parse_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError as e:
        raise HTTPException(404, "File not found") from e


def load_file(db: Session, file_id: str, *, trashed: bool = False, lock: bool = False) -> File:
    stmt = select(File).where(File.id == parse_uuid(file_id))
    stmt = stmt.where(File.deleted_at.is_not(None) if trashed else File.deleted_at.is_(None))
    if lock:
        stmt = stmt.with_for_update()
    f = db.scalars(stmt.options(selectinload(File.replicas))).first()
    if f is None:
        raise HTTPException(404, "File not found")
    return f


def name_taken(db: Session, folder: str, name: str, exclude: uuid.UUID | None = None) -> bool:
    stmt = select(func.count(File.id)).where(
        File.folder == folder, File.name == name, File.deleted_at.is_(None)
    )
    if exclude is not None:
        stmt = stmt.where(File.id != exclude)
    return bool(db.scalar(stmt))


def pick_mime(content_type: str | None, name: str) -> str:
    ct = (content_type or "").split(";", 1)[0].strip().lower()
    if ct and ct != "application/octet-stream" and _MIME_RE.fullmatch(ct):
        return ct
    guessed, _ = mimetypes.guess_type(name, strict=False)
    return guessed or "application/octet-stream"


def content_disposition(kind: str, filename: str) -> str:
    fallback = "".join(
        c if 0x20 <= ord(c) < 0x7F and c not in '"\\;' else "_" for c in filename
    ) or "download"
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(filename, safe='')}"


def inline_allowed(mime: str) -> bool:
    """Only types that cannot run script may be shown inline; everything else downloads."""
    mime = mime.lower()
    if mime == "image/svg+xml":
        return False
    return (
        mime in ("application/pdf", "text/plain")
        or mime.startswith(("image/", "audio/", "video/"))
    )


def content_headers(mime: str, filename: str, inline: bool, size: int | None) -> dict[str, str]:
    """Headers for user content served from the app origin (stored-XSS hardening).

    Always ``nosniff`` plus a sandboxing CSP. ``inline`` is honoured only for
    :func:`inline_allowed` types; script-capable or unknown types are forced to
    ``attachment``.
    """
    kind = "inline" if inline and inline_allowed(mime) else "attachment"
    headers = {
        "Content-Disposition": content_disposition(kind, filename),
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": _CONTENT_CSP,
        "Cache-Control": "private, no-store",
    }
    if size is not None:
        headers["Content-Length"] = str(size)
    return headers


_RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


class RangeNotSatisfiable(Exception):
    pass


def parse_range(header: str | None, size: int) -> tuple[int, int] | None:
    """A single ``bytes=a-b`` / ``a-`` / ``-n`` range -> inclusive (start, end).

    ``None`` means "serve the whole body" (no, malformed or multi-range header).
    Raises :class:`RangeNotSatisfiable` for a well-formed range outside the content.
    """
    if not header:
        return None
    m = _RANGE_RE.fullmatch(header.strip())
    if not m or (not m.group(1) and not m.group(2)):
        return None
    first, last = m.group(1), m.group(2)
    if first:
        start = int(first)
        end = int(last) if last else size - 1
        if last and end < start:
            return None
        if start >= size:
            raise RangeNotSatisfiable
        return start, min(end, size - 1)
    n = int(last)
    if n == 0 or size == 0:
        raise RangeNotSatisfiable
    return max(0, size - n), size - 1


class ReplicaCorrupt(Exception):
    """A node replica did not match the file's size/sha256 while it was being served."""


# --------------------------------------------------------------------------- listing


@router.get("/files", response_model=FolderListing)
def list_folder(_: CurrentUser, db: DB, folder: str = "/") -> FolderListing:
    try:
        folder = paths.normalize_folder(folder)
    except paths.PathError as e:
        raise bad_path(e) from e
    files = db.scalars(
        select(File)
        .where(File.folder == folder, File.deleted_at.is_(None))
        .options(selectinload(File.replicas))
        .order_by(File.name)
    ).all()
    below = db.scalars(
        select(File.folder)
        .where(
            File.deleted_at.is_(None),
            File.folder.startswith(paths.descendant_prefix(folder), autoescape=True),
        )
        .distinct()
    ).all()
    return FolderListing(
        folder=folder,
        parent=paths.parent_of(folder),
        folders=paths.child_folder_names(folder, list(below)),
        files=[file_out(f) for f in files],
    )


# --------------------------------------------------------------------------- upload


@router.post("/files", status_code=201, response_model=FileOut)
def upload(
    request: Request,
    user: CurrentUser,
    db: DB,
    settings: SettingsDep,
    blobstore: BlobStoreDep,
    file: Annotated[UploadFile, FormFile()],
    folder: Annotated[str, Form()] = "/",
) -> FileOut:
    try:
        folder = paths.normalize_folder(folder)
        name = paths.validate_name(file.filename or "")
    except paths.PathError as e:
        raise bad_path(e) from e

    # Hash and measure the (already spooled) upload in chunks; never read it all at once.
    sha = hashlib.sha256()
    size = 0
    src = file.file
    src.seek(0)
    while chunk := src.read(CHUNK):
        size += len(chunk)
        if size > settings.max_upload_bytes:
            raise HTTPException(413, "File is larger than the upload limit")
        sha.update(chunk)
    digest = sha.hexdigest()

    if name_taken(db, folder, name):
        raise HTTPException(409, "A file with this name already exists in the folder")

    file_id = uuid.uuid4()
    src.seek(0)
    try:
        blobstore.put(str(file_id), src, size)
    except BlobStoreError as e:
        log.error("upload: primary store write failed: %s", e)
        _discard_blob(blobstore, file_id)  # a partial object may exist
        raise HTTPException(503, "Primary storage is unavailable") from e
    except BaseException:
        _discard_blob(blobstore, file_id)
        raise

    now = utcnow()
    row = File(
        id=file_id, name=name, folder=folder, size=size, mime=pick_mime(file.content_type, name),
        sha256=digest, created_at=now, updated_at=now, uploaded_by=user.id,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError as e:
        db.rollback()
        _discard_blob(blobstore, file_id)
        raise HTTPException(409, "A file with this name already exists in the folder") from e
    place_new_file(db, settings, row)
    audit(db, "file.upload", user=user, target=file_id, ip=client_ip(request),
          detail={"path": paths.join(folder, name), "size": size, "sha256": digest})
    try:
        db.commit()
    except Exception:
        db.rollback()
        # The commit may have succeeded even though we saw an error (e.g. the connection
        # dropped after COMMIT was sent). Only delete the primary copy if the row is
        # definitely absent; an orphan object is better than a row without bytes.
        if _file_row_absent(request.app.state.sessionmaker, file_id):
            _discard_blob(blobstore, file_id)
        else:
            log.error("upload %s: commit outcome unknown; keeping the primary copy", file_id)
        raise
    db.refresh(row)
    return file_out(row)


def _file_row_absent(factory, file_id: uuid.UUID) -> bool:  # noqa: ANN001
    try:
        with factory() as s:
            return s.get(File, file_id) is None
    except Exception:
        return False


def _discard_blob(blobstore, file_id: uuid.UUID) -> None:  # noqa: ANN001
    try:
        blobstore.delete(str(file_id))
    except Exception as e:
        log.warning("could not remove orphaned primary object %s: %s", file_id, e)


# --------------------------------------------------------------------------- single file


@router.get("/files/{file_id}", response_model=FileOut)
def get_file(file_id: str, _: CurrentUser, db: DB) -> FileOut:
    return file_out(load_file(db, file_id))


@router.get("/files/{file_id}/content")
def get_content(
    file_id: str,
    request: Request,
    _: CurrentUser,
    db: DB,
    settings: SettingsDep,
    blobstore: BlobStoreDep,
    node_clients: NodeClientFactoryDep,
    inline: Annotated[bool, Query()] = False,
) -> Response:
    f = load_file(db, file_id)
    etag = f'"{f.sha256}"'
    try:
        rng = parse_range(request.headers.get("range"), f.size)
    except RangeNotSatisfiable:
        release_db(db)
        return Response(status_code=416, headers={"Content-Range": f"bytes */{f.size}",
                                                  "Accept-Ranges": "bytes"})
    if_range = request.headers.get("if-range")
    if rng is not None and if_range is not None and if_range.strip() != etag:
        rng = None

    try:
        reader = blobstore.open(str(f.id), *(rng or (None, None)))
    except BlobStoreError as e:
        log.warning("download %s: primary copy unavailable (%s); trying replicas", f.id, e)
    else:
        release_db(db)  # never pin a DB connection for the duration of a download
        if rng is None:
            headers = content_headers(f.mime, f.name, inline, f.size)
            headers.update({"Accept-Ranges": "bytes", "ETag": etag})
            return StreamingResponse(reader.iter_chunks(), media_type=f.mime, headers=headers)
        start, end = rng
        headers = content_headers(f.mime, f.name, inline, end - start + 1)
        headers.update({"Accept-Ranges": "bytes", "ETag": etag,
                        "Content-Range": f"bytes {start}-{end}/{f.size}"})
        return StreamingResponse(reader.iter_chunks(), status_code=206, media_type=f.mime,
                                 headers=headers)

    nodes = db.scalars(
        select(Node)
        .join(Replica, Replica.node_id == Node.id)
        .where(Replica.file_id == f.id, Replica.status == STORED, node_online_clause(settings))
        .order_by(Node.free_bytes.desc())
    ).all()
    release_db(db)
    factory = request.app.state.sessionmaker
    headers = content_headers(f.mime, f.name, inline, f.size)  # replicas: full body only
    for node in nodes:
        try:
            client = node_clients(node)
        except NodeUnavailable as e:
            log.warning("download %s: node %s refused (%s)", f.id, node.name, e)
            continue
        try:
            node_reader = client.open_blob(f.sha256)
        except NodeUnavailable as e:
            log.warning("download %s: node %s unavailable (%s)", f.id, node.name, e)
            client.close()
            continue
        if node_reader is None:
            client.close()
            continue
        if node_reader.size != f.size:
            node_reader.close()
            client.close()
            mark_corrupt(factory, node_clients, node.id, f.sha256,
                         f"download: size {node_reader.size} != {f.size}",
                         blobstore=blobstore, settings=settings)
            continue
        log.info("download %s: serving replica from node %s", f.id, node.name)
        return StreamingResponse(
            _verified_stream(f, node, node_reader, client, factory, node_clients,
                             blobstore, settings),
            media_type=f.mime, headers=headers,
        )
    raise HTTPException(503, "No copy of this file is currently reachable")


def _verified_stream(f: File, node: Node, reader, client, factory, node_clients,  # noqa: ANN001, ANN202
                     blobstore, settings):  # noqa: ANN001
    """Hash a node replica while streaming it (contract 5.5).

    The last chunk is held back until the whole body has been hashed; on a size or hash
    mismatch the replica is marked missing and an exception aborts the response, so the
    client sees a truncated body (connection closed before completion), never a complete
    corrupt one.
    """
    digest = hashlib.sha256()
    seen = 0
    held: bytes | None = None
    try:
        for chunk in reader.iter_chunks():
            seen += len(chunk)
            digest.update(chunk)
            if seen > f.size:
                break
            if held:
                yield held
            held = chunk
        if seen != f.size or digest.hexdigest() != f.sha256:
            reader.close()
            mark_corrupt(factory, node_clients, node.id, f.sha256,
                         "download: replica hash mismatch", blobstore=blobstore,
                         settings=settings)
            raise ReplicaCorrupt(f"replica of {f.id} on node {node.name} is corrupt")
        if held:
            yield held
    finally:
        client.close()


@router.post("/files/{file_id}/replicate", response_model=FileOut)
def replicate(
    file_id: str, request: Request, user: AdminUser, db: DB, settings: SettingsDep
) -> FileOut:
    """Admin (contract 5.4): re-pend this file's failed/missing replicas now."""
    f = load_file(db, file_id, lock=True)
    repended = request_replication(db, f)
    active = sum(1 for r in f.replicas if r.status in ACTIVE_REPLICA_STATUSES
                 and r.node.deregistered_at is None and r.node.revoked_at is None)
    added = 0
    if settings.replication_target > active:
        db.flush()
        added = _add_replicas(db, f, _candidate_nodes(db, settings, f.id),
                              settings.replication_target - active)
    audit(db, "file.replicate", user=user, target=f.id, ip=client_ip(request),
          detail={"repended": repended, "added": added})
    db.commit()
    db.expire_all()
    return file_out(load_file(db, file_id))


@router.patch("/files/{file_id}", response_model=FileOut)
def patch_file(
    file_id: str, body: FilePatch, request: Request, user: CurrentUser, db: DB
) -> FileOut:
    f = load_file(db, file_id, lock=True)
    try:
        new_name = paths.validate_name(body.name) if body.name is not None else f.name
        new_folder = paths.normalize_folder(body.folder) if body.folder is not None else f.folder
    except paths.PathError as e:
        raise bad_path(e) from e
    if (new_name, new_folder) == (f.name, f.folder):
        return file_out(f)
    if name_taken(db, new_folder, new_name, exclude=f.id):
        raise HTTPException(409, "A file with this name already exists in the target folder")
    old = paths.join(f.folder, f.name)
    action = "file.move" if new_folder != f.folder else "file.rename"
    f.name, f.folder, f.updated_at = new_name, new_folder, utcnow()
    audit(db, action, user=user, target=f.id, ip=client_ip(request),
          detail={"from": old, "to": paths.join(new_folder, new_name)})
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        raise HTTPException(409, "A file with this name already exists in the target folder") from e
    return file_out(f)


@router.delete("/files/{file_id}", status_code=204)
def delete_file(file_id: str, request: Request, user: CurrentUser, db: DB) -> Response:
    f = load_file(db, file_id, lock=True)
    f.deleted_at = utcnow()
    f.updated_at = f.deleted_at
    audit(db, "file.delete", user=user, target=f.id, ip=client_ip(request),
          detail={"path": paths.join(f.folder, f.name)})
    db.commit()
    return Response(status_code=204)


# --------------------------------------------------------------------------- search


@router.get("/search", response_model=FileList)
def search(
    _: CurrentUser, db: DB, q: Annotated[str, Query(max_length=255)] = ""
) -> FileList:
    q = q.strip()
    if not q:
        return FileList(files=[])
    rows = db.scalars(
        select(File)
        .where(File.deleted_at.is_(None), File.name.icontains(q, autoescape=True))
        .options(selectinload(File.replicas))
        .order_by(File.name, File.folder)
        .limit(100)
    ).all()
    return FileList(files=[file_out(f) for f in rows])
