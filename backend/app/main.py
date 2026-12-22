"""FastAPI application factory.

Run with ``uvicorn --factory app.main:create_app``.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import func, select
from sqlalchemy.exc import OperationalError
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .blobstore import BlobStore, blobstore_from_settings
from .config import VERSION, Settings, get_settings
from .db import is_lock_timeout, make_engine, make_sessionmaker
from .deps import SESSION_COOKIE
from .models import AuditEvent, User, UserSession, utcnow
from .nodeclient import NodeClientFactory, make_node_client_factory
from .routers import auth, files, hdd, node_agent, nodes, system, trash
from .security import LoginThrottle, hash_password, token_hash

log = logging.getLogger("homecloud")

CSRF_HEADER = b"x-homecloud"
_SAFE_METHODS = {"GET", "HEAD"}
# Multipart framing overhead tolerated on top of HC_MAX_UPLOAD_BYTES before refusing early.
_MULTIPART_SLACK = 1024 * 1024
_UPLOAD_TOO_LARGE = "File is larger than the upload limit"
_BODY_TOO_LARGE = "Request body is too large"
# At most this many validation errors are returned in a 422.
_MAX_VALIDATION_ERRORS = 20


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    # httpx logs full request URLs at INFO; keep it quiet.
    logging.getLogger("httpx").setLevel(logging.WARNING)


class HomeCloudMiddleware:
    """Pure ASGI middleware.

    * CSRF: non-GET/HEAD requests under ``/api`` (except ``/api/node-agent/``) must carry
      ``X-HomeCloud: 1``.
    * ``POST /api/files`` (contract 5.9): the session cookie is validated before any of the
      body is read (``401``), an oversized ``Content-Length`` is refused up front, and the
      body is counted as it is received (``413`` past the limit, also for chunked bodies).
    * Every other request (JSON APIs, including the unauthenticated login and node-agent
      routes): the same ``Content-Length`` check and counting, with ``HC_MAX_JSON_BYTES``.
    * Emits the ``hc_session`` cookie requested by handlers via ``request.state``.
    """

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope["path"]
        method: str = scope["method"]
        headers = dict(scope["headers"])
        if (
            path.startswith("/api")
            and method not in _SAFE_METHODS
            and not path.startswith("/api/node-agent/")
            and headers.get(CSRF_HEADER) != b"1"
        ):
            await _json(send, 403, "Missing X-HomeCloud header")
            return
        if method == "POST" and path.rstrip("/") == "/api/files":
            if not await anyio.to_thread.run_sync(_session_valid, scope, headers):
                await _json(send, 401, "Not authenticated")
                return
            limit = self.settings.max_upload_bytes + _MULTIPART_SLACK
            detail = _UPLOAD_TOO_LARGE
        else:
            limit = self.settings.max_json_bytes
            detail = _BODY_TOO_LARGE
        cl = headers.get(b"content-length", b"")
        if cl.isdigit() and int(cl) > limit:
            await _json(send, 413, detail)
            return
        receive = _counting_receive(receive, limit, detail)

        state = scope.setdefault("state", {})
        settings = self.settings

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start" and "hc_set_cookie" in state:
                token, max_age = state["hc_set_cookie"]
                cookie = _cookie_header(token, max_age, settings.cookie_secure)
                message = {**message, "headers": [*message.get("headers", []),
                                                  (b"set-cookie", cookie)]}
            await send(message)

        await self.app(scope, receive, send_wrapper)


def _session_cookie(headers: dict[bytes, bytes]) -> str | None:
    raw = headers.get(b"cookie", b"").decode("latin-1")
    for part in raw.split(";"):
        k, _, v = part.strip().partition("=")
        if k == SESSION_COOKIE and v:
            return v
    return None


def _session_valid(scope: Scope, headers: dict[bytes, bytes]) -> bool:
    token = _session_cookie(headers)
    if not token or len(token) > 256:
        return False
    factory = scope["app"].state.sessionmaker
    with factory() as db:
        return bool(db.scalar(
            select(func.count(UserSession.id)).where(
                UserSession.token_hash == token_hash(token), UserSession.expires_at > utcnow()
            )
        ))


def _counting_receive(receive: Receive, limit: int, detail: str) -> Receive:
    received = 0

    async def wrapped() -> Message:
        nonlocal received
        message = await receive()
        if message["type"] == "http.request":
            received += len(message.get("body", b""))
            if received > limit:
                # FastAPI re-raises HTTPExceptions raised while reading the body.
                raise HTTPException(413, detail)
        return message

    return wrapped


def _cookie_header(token: str, max_age: int, secure: bool) -> bytes:
    parts = [f"{SESSION_COOKIE}={token}", "Path=/", "HttpOnly", "SameSite=Strict",
             f"Max-Age={max_age}"]
    if max_age == 0:
        parts.append("Expires=Thu, 01 Jan 1970 00:00:00 GMT")
    if secure:
        parts.append("Secure")
    return "; ".join(parts).encode("latin-1")


async def _json(send: Send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """422 without echoing the submitted values (``input``/``ctx`` are dropped)."""
    errors = [
        {"type": e.get("type"), "loc": list(e.get("loc", ())), "msg": str(e.get("msg", ""))[:300]}
        for e in exc.errors()[:_MAX_VALIDATION_ERRORS]
    ]
    return JSONResponse({"detail": errors}, status_code=422)


async def _db_operational_error(_: Request, exc: OperationalError) -> JSONResponse:
    if is_lock_timeout(exc):
        log.warning("request gave up waiting for a database lock")
        return JSONResponse({"detail": "Busy; please retry"}, status_code=503,
                            headers={"Retry-After": "2"})
    log.error("database error: %s", type(exc.orig).__name__ if exc.orig else exc)
    return JSONResponse({"detail": "Database unavailable"}, status_code=503)


def warn_if_no_node_allowlist(settings: Settings) -> None:
    if not settings.allowed_networks:
        log.warning(
            "HC_NODE_ALLOWED_NETWORKS is empty: node base_urls may point at any non-loopback "
            "host (including container networks) and host names are not pinned. Set it to "
            "the node subnet(s) in production."
        )


def bootstrap_admin(app: FastAPI) -> None:
    settings: Settings = app.state.settings
    with app.state.sessionmaker() as db:
        if db.scalar(select(func.count(User.id))):
            return
        password = settings.admin_password.get_secret_value() if settings.admin_password else ""
        if not settings.admin_username or len(password) < 12:
            raise RuntimeError(
                "No users exist: set HC_ADMIN_USERNAME and HC_ADMIN_PASSWORD (>= 12 characters)"
            )
        user = User(username=settings.admin_username, password_hash=hash_password(password),
                    is_admin=True)
        db.add(user)
        db.flush()
        db.add(AuditEvent(action="user.bootstrap", user_id=user.id, actor="system",
                          target=str(user.id), detail={"username": user.username}))
        db.commit()
        log.info("created initial admin user %r", settings.admin_username)


def create_app(
    settings: Settings | None = None,
    blobstore: BlobStore | None = None,
    node_client_factory: NodeClientFactory | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    warn_if_no_node_allowlist(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        bootstrap_admin(app)
        yield
        app.state.engine.dispose()

    docs = settings.enable_api_docs
    app = FastAPI(title="HomeCloud", version=VERSION, lifespan=lifespan,
                  docs_url="/api/docs" if docs else None,
                  openapi_url="/api/openapi.json" if docs else None, redoc_url=None)
    if settings.upload_tmp_dir:
        # Starlette spools multipart files with tempfile.SpooledTemporaryFile(), which has
        # no dir argument; point the process-wide temp dir at the upload spool.
        os.makedirs(settings.upload_tmp_dir, mode=0o700, exist_ok=True)
        tempfile.tempdir = settings.upload_tmp_dir
    engine = make_engine(settings.database_url)
    app.state.settings = settings
    app.state.engine = engine
    app.state.sessionmaker = make_sessionmaker(engine)
    app.state.blobstore = blobstore or blobstore_from_settings(settings)
    app.state.node_client_factory = node_client_factory or make_node_client_factory(settings)
    app.state.login_throttle = LoginThrottle(
        max_failures=settings.login_max_failures,
        window_seconds=settings.login_window_seconds,
        ip_max_failures=settings.login_ip_max_failures,
    )
    app.state.password_semaphore = threading.BoundedSemaphore(
        settings.login_max_concurrent_hashes
    )

    for r in (system, auth, files, trash, hdd, nodes, node_agent):
        app.include_router(r.router)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(OperationalError, _db_operational_error)
    app.add_middleware(HomeCloudMiddleware, settings=settings)
    return app
