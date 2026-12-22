"""Request/response models (contract sections 1 and 2) and ORM -> API converters."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from pydantic import BaseModel, Field, field_validator

from .config import Settings
from .models import STORED, File, Node
from .nodeurl import NodeUrlError, normalize_base_url
from .replication import node_is_online

NODE_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# --------------------------------------------------------------------------- users


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=1024)


class UserOut(BaseModel):
    id: str
    username: str
    is_admin: bool


# --------------------------------------------------------------------------- files


class ReplicaOut(BaseModel):
    node_id: str
    node_name: str
    status: str
    updated_at: str


class FileOut(BaseModel):
    id: str
    name: str
    folder: str
    size: int
    mime: str
    sha256: str
    created_at: str
    updated_at: str
    deleted_at: str | None
    copies: int
    replicas: list[ReplicaOut]


class FolderListing(BaseModel):
    folder: str
    parent: str | None
    folders: list[str]
    files: list[FileOut]


class FileList(BaseModel):
    files: list[FileOut]


class FilePatch(BaseModel):
    name: str | None = None
    folder: str | None = None


def file_out(f: File) -> FileOut:
    replicas = sorted(f.replicas, key=lambda r: r.node.name)
    stored = sum(1 for r in replicas if r.status == STORED and r.node.deregistered_at is None)
    return FileOut(
        id=str(f.id),
        name=f.name,
        folder=f.folder,
        size=f.size,
        mime=f.mime,
        sha256=f.sha256,
        created_at=iso(f.created_at),
        updated_at=iso(f.updated_at),
        deleted_at=iso(f.deleted_at),
        copies=1 + stored,
        replicas=[
            ReplicaOut(
                node_id=str(r.node_id),
                node_name=r.node.name,
                status=r.status,
                updated_at=iso(r.updated_at),
            )
            for r in replicas
        ],
    )


# --------------------------------------------------------------------------- HDD


class HddEntry(BaseModel):
    name: str
    type: str
    size: int | None
    modified: str | None


class HddListing(BaseModel):
    path: str
    parent: str | None
    entries: list[HddEntry]


# --------------------------------------------------------------------------- nodes


class NodeOut(BaseModel):
    id: str
    name: str
    base_url: str
    status: str
    capacity_bytes: int
    used_bytes: int
    free_bytes: int
    quota_bytes: int | None
    blob_count: int
    agent_version: str
    last_seen_at: str | None
    registered_at: str | None
    replica_count: int
    revoked: bool = False
    revoked_at: str | None = None
    # Approved after a revoke, but the agent has not registered (got a new token) yet.
    awaiting_registration: bool = False


class NodeList(BaseModel):
    nodes: list[NodeOut]


def node_out(n: Node, settings: Settings, replica_count: int) -> NodeOut:
    return NodeOut(
        id=str(n.id),
        name=n.name,
        base_url=n.base_url,
        status="online" if node_is_online(n, settings) else "offline",
        revoked=n.revoked_at is not None,
        revoked_at=iso(n.revoked_at),
        awaiting_registration=n.deregistered_at is not None and n.revoked_at is None,
        capacity_bytes=n.capacity_bytes,
        used_bytes=n.used_bytes,
        free_bytes=n.free_bytes,
        quota_bytes=n.quota_bytes,
        blob_count=n.blob_count,
        agent_version=n.agent_version,
        last_seen_at=iso(n.last_seen_at),
        registered_at=iso(n.registered_at),
        replica_count=replica_count,
    )


BIGINT_MAX = 2**63 - 1


class StatsIn(BaseModel):
    capacity_bytes: int = Field(ge=0, le=BIGINT_MAX)
    used_bytes: int = Field(ge=0, le=BIGINT_MAX)
    free_bytes: int = Field(ge=0, le=BIGINT_MAX)
    quota_bytes: int | None = Field(default=None, ge=0, le=BIGINT_MAX)
    blob_count: int = Field(ge=0, le=BIGINT_MAX)


def _validate_base_url(v: str) -> str:
    """Syntax only (contract 5.1); the host policy needs settings and runs in the router."""
    try:
        return normalize_base_url(v)
    except NodeUrlError as e:
        raise ValueError(str(e)) from e


class RegisterIn(StatsIn):
    name: str
    enroll_token: str = Field(max_length=1024)
    base_url: str
    agent_version: str = Field(default="", max_length=64)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NODE_NAME_RE.fullmatch(v):
            raise ValueError("name must match ^[a-z0-9][a-z0-9-]{0,62}$")
        return v

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _validate_base_url(v)


class HeartbeatIn(StatsIn):
    base_url: str
    agent_version: str = Field(default="", max_length=64)

    @field_validator("base_url")
    @classmethod
    def _url(cls, v: str) -> str:
        return _validate_base_url(v)


class RegisterOut(BaseModel):
    node_id: str
    node_token: str


class HeartbeatOut(BaseModel):
    ok: bool
    node_id: str
    server_time: str
