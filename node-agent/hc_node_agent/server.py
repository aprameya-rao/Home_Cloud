"""HTTP API served to the primary (contract: docs/architecture/02-api-contracts.md, section 3)."""

from __future__ import annotations

import contextlib
import errno
import hashlib
import hmac
import json
import logging
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__
from .primary import NodeState
from .store import (
    CHUNK,
    BlobStore,
    HashMismatch,
    IncompleteBody,
    InsufficientStorage,
)
from .util import SHA256_RE

log = logging.getLogger("hc_node_agent.http")

BLOB_PREFIX = "/v1/blobs/"
# Error responses sent before reading a request body drain at most this much of
# it (so the client sees the response instead of a reset), else close the connection.
MAX_DISCARD = 16 << 20
# Per-recv/send timeout (backstop; the deadlines below bound whole phases).
SOCKET_TIMEOUT = 120
# A connection must deliver a complete request line + headers within this many seconds
# of becoming idle (this also closes idle keep-alive connections), ...
HEADER_TIMEOUT = 30.0
# ... and a body or response of N bytes must be transferred within
# TRANSFER_GRACE + N / MIN_TRANSFER_RATE seconds (drops slowloris-style clients).
TRANSFER_GRACE = 60.0
MIN_TRANSFER_RATE = 64 << 10
DEFAULT_MAX_CONNECTIONS = 32
# When all connection slots are busy, wait this long for one before answering 503.
SLOT_WAIT = 2.0
_BUSY_BODY = b'{"detail": "too many connections"}'
_BUSY_RESPONSE = (b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/json\r\n"
                  b"Retry-After: 5\r\nConnection: close\r\n"
                  + f"Content-Length: {len(_BUSY_BODY)}\r\n\r\n".encode() + _BUSY_BODY)


class _BodyReader:
    """Reads the request body; socket errors and timeouts become IncompleteBody."""

    def __init__(self, rfile) -> None:
        self._rfile = rfile

    def read(self, n: int) -> bytes:
        try:
            return self._rfile.read(n)
        except OSError as exc:  # includes TimeoutError / ConnectionResetError
            raise IncompleteBody(str(exc)) from None


class NodeHTTPServer(ThreadingHTTPServer):
    """Threading server with a cap on concurrent connections and per-phase deadlines.

    At most ``max_connections`` handler threads run at once; beyond that the accept
    loop waits up to SLOT_WAIT for a free slot, then answers ``503`` and closes.
    Handlers register a deadline for the phase they are in (waiting for headers,
    receiving a body, sending a blob); ``service_actions`` (run by serve_forever
    between polls) shuts down the socket of any connection past its deadline.
    """

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64
    header_timeout = HEADER_TIMEOUT
    slot_wait = SLOT_WAIT

    def __init__(self, address: tuple[str, int], store: BlobStore, state: NodeState, node_name: str,
                 max_connections: int = DEFAULT_MAX_CONNECTIONS) -> None:
        self.store = store
        self.state = state
        self.node_name = node_name
        self.max_connections = max_connections
        self._slots = threading.BoundedSemaphore(max_connections)
        self._deadlines: dict[socket.socket, float] = {}
        self._deadlines_lock = threading.Lock()
        self.rejected_connections = 0
        super().__init__(address, NodeRequestHandler)

    # ---- connection cap --------------------------------------------------

    def process_request(self, request, client_address) -> None:
        if not self._slots.acquire(timeout=self.slot_wait):
            self.rejected_connections += 1
            log.warning("too many connections (%d); rejecting %s", self.max_connections, client_address[0])
            try:
                request.setblocking(False)
                request.send(_BUSY_RESPONSE)
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._slots.release()
            raise

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.clear_deadline(request)
            self._slots.release()

    # ---- deadlines -------------------------------------------------------

    def set_deadline(self, sock: socket.socket, seconds: float) -> None:
        with self._deadlines_lock:
            self._deadlines[sock] = time.monotonic() + seconds

    def clear_deadline(self, sock: socket.socket) -> None:
        with self._deadlines_lock:
            self._deadlines.pop(sock, None)

    def service_actions(self) -> None:
        now = time.monotonic()
        with self._deadlines_lock:
            expired = [sock for sock, deadline in self._deadlines.items() if deadline <= now]
            for sock in expired:
                del self._deadlines[sock]
        for sock in expired:
            log.debug("dropping connection past its deadline")
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)

    def handle_error(self, request, client_address) -> None:
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError)):
            log.debug("connection from %s ended: %s", client_address[0], exc)
        else:
            log.exception("unhandled error serving %s", client_address[0])


class NodeRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = f"hc-node-agent/{__version__}"
    sys_version = ""
    timeout = SOCKET_TIMEOUT
    server: NodeHTTPServer

    # ---- deadlines -------------------------------------------------------

    def handle_one_request(self) -> None:
        # Waiting for (and reading) the request line and headers.
        self.server.set_deadline(self.connection, self.server.header_timeout)
        try:
            super().handle_one_request()
        finally:
            self.server.clear_deadline(self.connection)

    def _transfer_deadline(self, nbytes: int) -> None:
        """Bound the time allowed to move ``nbytes`` over this connection."""
        self.server.set_deadline(self.connection, TRANSFER_GRACE + nbytes / MIN_TRANSFER_RATE)

    def _no_deadline(self) -> None:
        """Server-side work (hashing a blob) must not count against the client."""
        self.server.clear_deadline(self.connection)

    # ---- logging ---------------------------------------------------------

    def log_message(self, format: str, *args) -> None:
        log.debug("%s %s", self.client_address[0], format % args)

    def log_request(self, code="-", size="-") -> None:
        code_i = int(code) if str(code).isdigit() else 0
        level = logging.DEBUG
        if self.command in ("PUT", "DELETE"):
            level = logging.INFO
        if code_i >= 500:
            level = logging.WARNING
        log.log(level, "%s %s %s %s", self.client_address[0], self.command, self.path, code)

    # ---- response helpers ------------------------------------------------

    def _send_json(self, status: int, obj: dict, extra_headers: dict | None = None) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, detail: str, extra_headers: dict | None = None) -> None:
        self._send_json(status, {"detail": detail}, extra_headers)

    def _empty(self, status: int, length: int = 0, headers: dict | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Length", str(length))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _discard_body(self) -> None:
        """Consume an unread request body (bounded) so the connection stays usable."""
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return
        try:
            remaining = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self.close_connection = True
            return
        if remaining < 0 or remaining > MAX_DISCARD:
            self.close_connection = True
            return
        if remaining == 0:
            return
        self._transfer_deadline(remaining)
        reader = _BodyReader(self.rfile)
        try:
            while remaining > 0:
                chunk = reader.read(min(CHUNK, remaining))
                if not chunk:
                    self.close_connection = True
                    return
                remaining -= len(chunk)
        except IncompleteBody:
            self.close_connection = True

    # ---- auth / routing --------------------------------------------------

    def _authorized(self) -> bool:
        token = self.server.state.token
        header = self.headers.get("Authorization", "")
        scheme, _, presented = header.partition(" ")
        if (token and scheme.lower() == "bearer" and presented
                and hmac.compare_digest(presented.strip().encode("utf-8"), token.encode("utf-8"))):
            return True
        self._discard_body()
        self._error(401, "missing or invalid bearer token", {"WWW-Authenticate": "Bearer"})
        return False

    def _route(self) -> None:
        path = self.path.split("?", 1)[0]
        method = self.command

        if path == "/v1/health":
            if method not in ("GET", "HEAD"):
                return self._method_not_allowed("GET, HEAD")
            self._discard_body()
            return self._send_json(200, {"status": "ok", "node_name": self.server.node_name,
                                         "agent_version": __version__})

        if path == "/v1/capacity":
            if not self._authorized():
                return None
            if method not in ("GET", "HEAD"):
                return self._method_not_allowed("GET, HEAD")
            self._discard_body()
            return self._send_json(200, self.server.store.stats())

        if path.startswith(BLOB_PREFIX):
            if not self._authorized():
                return None
            rest = path[len(BLOB_PREFIX):]
            verify = rest.endswith("/verify")
            sha = rest[: -len("/verify")] if verify else rest
            if not SHA256_RE.match(sha):
                self._discard_body()
                return self._error(400, "sha256 must be 64 lowercase hex characters")
            if verify:
                if method != "POST":
                    return self._method_not_allowed("POST")
                return self._verify(sha)
            handler = {"PUT": self._put, "GET": self._get, "HEAD": self._head, "DELETE": self._delete}.get(method)
            if handler is None:
                return self._method_not_allowed("GET, HEAD, PUT, DELETE")
            return handler(sha)

        self._discard_body()
        return self._error(404, "not found")

    def _method_not_allowed(self, allow: str) -> None:
        self._discard_body()
        self._error(405, "method not allowed", {"Allow": allow})

    def _dispatch(self) -> None:
        self._no_deadline()  # headers are in; each handler sets its own deadline
        try:
            self._route()
        except Exception:
            log.exception("error handling %s %s", self.command, self.path)
            self.close_connection = True
            try:
                self._error(500, "internal error")
            except OSError:
                pass

    do_GET = do_HEAD = do_PUT = do_DELETE = do_POST = _dispatch
    do_PATCH = do_OPTIONS = _dispatch

    # ---- blob endpoints --------------------------------------------------

    def _put(self, sha: str) -> None:
        store = self.server.store
        if self.headers.get("Transfer-Encoding"):
            self.close_connection = True
            return self._error(411, "Content-Length required (chunked bodies are not accepted)")
        length_header = self.headers.get("Content-Length")
        if length_header is None:
            return self._error(411, "Content-Length required")
        try:
            size = int(length_header)
            if size < 0:
                raise ValueError
        except ValueError:
            self.close_connection = True
            return self._error(400, "invalid Content-Length")

        body = _BodyReader(self.rfile)
        with store.sha_lock(sha):
            # Read and verify the body *before* re-hashing any stored copy (contract 5.6):
            # hashing a large blob first on a slow device would stall the upload past the
            # client's write timeout. The body goes to a temp file so that a damaged copy
            # can then be replaced with it.
            no_space: InsufficientStorage | None = None
            try:
                reservation = store.reserve(size, replacing=store.accounted_size(sha) or 0)
            except InsufficientStorage as exc:
                if store.size_of(sha) != size:
                    self._discard_body()
                    return self._error(507, str(exc))
                # Maybe an intact copy (a no-op re-PUT): verify the body without storing it.
                reservation, no_space = None, exc
            tmp = None
            try:
                self._transfer_deadline(size)
                try:
                    if reservation is None:
                        self._hash_body(sha, size, body)
                    else:
                        tmp = store.receive(sha, size, body)
                except HashMismatch:
                    return self._error(400, "content does not match sha256")
                except IncompleteBody as exc:
                    self.close_connection = True
                    log.info("PUT %s aborted by client: %s", sha[:12], exc)
                    return None
                # The whole body is in: hashing the stored copy is server-side work.
                self._no_deadline()
                existing = store.size_of(sha)
                if existing is not None and existing == size and store.is_intact(sha, size):
                    return self._send_json(200, {"sha256": sha, "size": size})
                if tmp is None:  # damaged, but no room for a repair copy
                    return self._error(507, str(no_space))
                if existing is not None:
                    log.warning("PUT %s: stored copy is damaged (%d bytes on disk); replacing it",
                                sha[:12], existing)
                store.commit(sha, size, tmp)
                tmp = None
            except OSError as exc:
                self.close_connection = True
                if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                    return self._error(507, "no space left on device")
                raise
            finally:
                if tmp is not None:
                    store.discard(tmp)
                if reservation is not None:
                    reservation.release()
                self._no_deadline()
        return self._send_json(201, {"sha256": sha, "size": size})

    @staticmethod
    def _hash_body(sha: str, size: int, body: _BodyReader) -> None:
        """Read ``size`` bytes and check their hash without storing them."""
        hasher = hashlib.sha256()
        remaining = size
        while remaining:
            chunk = body.read(min(CHUNK, remaining))
            if not chunk:
                raise IncompleteBody(f"got {size - remaining} of {size} bytes")
            hasher.update(chunk)
            remaining -= len(chunk)
        if hasher.hexdigest() != sha:
            raise HashMismatch("content does not match sha256")

    def _head(self, sha: str) -> None:
        self._discard_body()
        size = self.server.store.size_of(sha)
        if size is None:
            return self._empty(404)
        return self._empty(200, size, {"Content-Type": "application/octet-stream", "ETag": f'"{sha}"'})

    def _get(self, sha: str) -> None:
        self._discard_body()
        fh = self.server.store.open_blob(sha)
        if fh is None:
            return self._error(404, "blob not found")
        with fh:
            size = os.fstat(fh.fileno()).st_size
            self._transfer_deadline(size)
            self._empty(200, size, {"Content-Type": "application/octet-stream", "ETag": f'"{sha}"'})
            remaining = size
            try:
                while remaining > 0:
                    chunk = fh.read(min(CHUNK, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except OSError as exc:
                self.close_connection = True
                log.debug("GET %s interrupted: %s", sha[:12], exc)
                return None
            if remaining:  # file shrank under us; the response is now broken
                self.close_connection = True
        return None

    def _delete(self, sha: str) -> None:
        self._discard_body()
        if self.server.store.delete(sha):
            return self._empty(204)
        return self._error(404, "blob not found")

    def _verify(self, sha: str) -> None:
        self._discard_body()
        result = self.server.store.verify(sha)
        if result is None:
            return self._error(404, "blob not found")
        if not result["ok"]:
            log.warning("verify %s: content does not match its hash", sha[:12])
        return self._send_json(200, result)


def make_server(host: str, port: int, store: BlobStore, state: NodeState, node_name: str,
                max_connections: int = DEFAULT_MAX_CONNECTIONS) -> NodeHTTPServer:
    return NodeHTTPServer((host, port), store, state, node_name, max_connections)
