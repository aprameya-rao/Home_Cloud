"""Read-only browsing of the existing HDD data (contract section 1.4)."""

from __future__ import annotations

import mimetypes
import os
import stat
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from .. import paths
from ..db import release_db
from ..deps import DB, CurrentUser, SettingsDep
from ..schemas import HddEntry, HddListing, iso
from .files import content_headers

router = APIRouter(prefix="/api/hdd", tags=["hdd"])


def _root(hdd_path: str) -> str:
    if not hdd_path:
        raise HTTPException(404, "The HDD source is disabled")
    if not (os.path.isdir(hdd_path) and os.access(hdd_path, os.R_OK | os.X_OK)):
        raise HTTPException(503, "The HDD is not available")
    return os.path.realpath(hdd_path)


def _hidden_target(root: str, real: str, hidden: frozenset[str]) -> bool:
    """True if ``real`` (already inside ``root``) lies in a hidden root entry (5.8)."""
    if real == root:
        return False
    top = os.path.relpath(real, root).split(os.sep, 1)[0]
    return paths.is_hidden(top) or top.casefold() in hidden


def _utf8(name: str) -> bool:
    try:
        name.encode("utf-8")
    except UnicodeEncodeError:  # undecodable bytes surface as lone surrogates
        return False
    return True


def _resolve(root: str, path: str, hidden: frozenset[str]) -> tuple[str, str]:
    try:
        norm = paths.normalize_folder(path)
    except paths.PathError as e:
        raise HTTPException(400, str(e)) from e
    segments = paths.split_segments(norm)
    if any(paths.is_hidden(s) for s in segments):
        raise HTTPException(404, "Not found")
    if segments and segments[0].casefold() in hidden:
        raise HTTPException(404, "Not found")
    try:
        real = paths.resolve_within(root, norm)
    except paths.HddEscapeError as e:
        raise HTTPException(403, "Path leaves the HDD root") from e
    if _hidden_target(root, real, hidden):  # e.g. a symlink into a hidden directory
        raise HTTPException(404, "Not found")
    return norm, real


@router.get("", response_model=HddListing)
def list_dir(
    _: CurrentUser, db: DB, settings: SettingsDep, path: Annotated[str, Query()] = "/"
) -> HddListing:
    release_db(db)  # filesystem work below; no DB needed
    root = _root(settings.hdd_path)
    hidden = settings.hdd_hidden_names
    norm, real = _resolve(root, path, hidden)
    if not os.path.exists(real):
        raise HTTPException(404, "Not found")
    if not os.path.isdir(real):
        raise HTTPException(400, "Not a directory")
    try:
        scan = list(os.scandir(real))
    except PermissionError as e:
        raise HTTPException(403, "Permission denied") from e
    except OSError as e:
        raise HTTPException(503, "The HDD is not readable") from e

    dirs: list[HddEntry] = []
    files: list[HddEntry] = []
    for entry in scan:
        if paths.is_hidden(entry.name) or not _utf8(entry.name):
            continue
        if norm == "/" and entry.name.casefold() in hidden:
            continue
        try:
            paths.validate_name(entry.name)
        except paths.PathError:
            continue
        if entry.is_symlink():
            target = os.path.realpath(entry.path)
            if not paths.is_inside(root, target) or _hidden_target(root, target, hidden):
                continue  # never reveal links that point outside the root or into hidden
        try:
            st = entry.stat(follow_symlinks=True)
        except OSError:
            continue  # broken link or vanished entry
        modified = iso(datetime.fromtimestamp(st.st_mtime, UTC))
        if stat.S_ISDIR(st.st_mode):
            dirs.append(HddEntry(name=entry.name, type="dir", size=None, modified=modified))
        elif stat.S_ISREG(st.st_mode):
            files.append(HddEntry(name=entry.name, type="file", size=st.st_size, modified=modified))

    def key(e: HddEntry) -> tuple[str, str]:
        return (e.name.casefold(), e.name)

    return HddListing(
        path=norm,
        parent=paths.parent_of(norm),
        entries=sorted(dirs, key=key) + sorted(files, key=key),
    )


@router.get("/content")
def content(
    _: CurrentUser,
    db: DB,
    settings: SettingsDep,
    path: Annotated[str, Query()],
    inline: Annotated[bool, Query()] = False,
) -> FileResponse:
    release_db(db)  # never pin a DB connection for the duration of a download
    root = _root(settings.hdd_path)
    norm, real = _resolve(root, path, settings.hdd_hidden_names)
    if norm == "/":
        raise HTTPException(400, "Not a file")
    try:
        st = os.stat(real)
    except FileNotFoundError as e:
        raise HTTPException(404, "Not found") from e
    except OSError as e:
        raise HTTPException(503, "The HDD is not readable") from e
    if not stat.S_ISREG(st.st_mode):
        raise HTTPException(400, "Not a file")
    if not os.access(real, os.R_OK):
        raise HTTPException(403, "Permission denied")
    name = paths.split_segments(norm)[-1]
    mime = mimetypes.guess_type(name, strict=False)[0] or "application/octet-stream"
    headers = content_headers(mime, name, inline, None)
    return FileResponse(real, media_type=mime, headers=headers, stat_result=st)
