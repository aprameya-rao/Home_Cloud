"""A small in-memory implementation of the node agent /v1 API (contract section 3)."""

from __future__ import annotations

import hashlib
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SHA = re.compile(r"^/v1/blobs/([^/]+)(/verify)?$")


class FakeNode:
    def __init__(self, name: str = "hc-node1", free: int = 5_000_000, quota: int | None = None):
        self.name = name
        self.free = free
        self.quota = quota
        self.token: str | None = None
        self.node_id: str | None = None
        self.blobs: dict[str, bytes] = {}
        self.requests: list[tuple[str, str]] = []
        self.put_headers: list[dict] = []
        self.force_status: int | None = None  # make PUT return this status
        self.corrupt: set[str] = set()  # verify reports ok:false
        self.fail_delete: bool = False  # DELETE returns 500
        self.drop_after_put: bool = False  # simulate a concurrent delete right after a PUT
        self._server: ThreadingHTTPServer | None = None
        self.port = 0

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def used(self) -> int:
        return sum(len(b) for b in self.blobs.values())

    def start(self) -> None:
        node = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def _send(self, code: int, body: dict | bytes | None = None, length: int | None = None):
                payload = b""
                ctype = "application/json"
                if isinstance(body, dict):
                    payload = json.dumps(body).encode()
                elif isinstance(body, bytes):
                    payload = body
                    ctype = "application/octet-stream"
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                n = length if length is not None else len(payload)
                self.send_header("Content-Length", str(n))
                self.end_headers()
                if self.command != "HEAD" and payload:
                    self.wfile.write(payload)

            def _auth(self) -> bool:
                if self.headers.get("Authorization") != f"Bearer {node.token}":
                    self._send(401, {"detail": "unauthorized"})
                    return False
                return True

            def _sha(self):
                m = SHA.match(self.path)
                if not m:
                    self._send(404, {"detail": "not found"})
                    return None, None
                sha = m.group(1)
                if not re.fullmatch(r"[0-9a-f]{64}", sha):
                    self._send(400, {"detail": "bad sha"})
                    return None, None
                return sha, m.group(2)

            def do_GET(self):
                node.requests.append(("GET", self.path))
                if self.path == "/v1/health":
                    return self._send(200, {"status": "ok", "node_name": node.name,
                                            "agent_version": "fake"})
                if not self._auth():
                    return None
                if self.path == "/v1/capacity":
                    return self._send(200, {"capacity_bytes": 10_000_000, "used_bytes": node.used,
                                            "free_bytes": node.free, "quota_bytes": node.quota,
                                            "blob_count": len(node.blobs)})
                sha, extra = self._sha()
                if sha is None:
                    return None
                if sha not in node.blobs:
                    return self._send(404, {"detail": "not found"})
                return self._send(200, node.blobs[sha])

            def do_HEAD(self):
                node.requests.append(("HEAD", self.path))
                if not self._auth():
                    return None
                sha, _ = self._sha()
                if sha is None:
                    return None
                if sha not in node.blobs:
                    return self._send(404)
                return self._send(200, length=len(node.blobs[sha]))

            def do_PUT(self):
                node.requests.append(("PUT", self.path))
                if not self._auth():
                    return None
                sha, _ = self._sha()
                if sha is None:
                    return None
                cl = self.headers.get("Content-Length")
                node.put_headers.append(dict(self.headers))
                chunked = "chunked" in self.headers.get("Transfer-Encoding", "").lower()
                if cl is None or chunked:
                    return self._send(411, {"detail": "length required"})
                data = self.rfile.read(int(cl))
                if node.force_status:
                    return self._send(node.force_status, {"detail": "forced"})
                if hashlib.sha256(data).hexdigest() != sha:
                    return self._send(400, {"detail": "hash mismatch"})
                if sha in node.blobs:  # 5.6: re-hash the on-disk copy, replace it if damaged
                    intact = (hashlib.sha256(node.blobs[sha]).hexdigest() == sha
                              and sha not in node.corrupt)
                    if intact:
                        return self._send(200, {"sha256": sha, "size": len(data)})
                    node.blobs[sha] = data
                    node.corrupt.discard(sha)
                    return self._send(201, {"sha256": sha, "size": len(data)})
                if node.quota is not None and node.used + len(data) > node.quota:
                    return self._send(507, {"detail": "quota"})
                if not node.drop_after_put:
                    node.blobs[sha] = data
                    node.corrupt.discard(sha)
                return self._send(201, {"sha256": sha, "size": len(data)})

            def do_DELETE(self):
                node.requests.append(("DELETE", self.path))
                if not self._auth():
                    return None
                sha, _ = self._sha()
                if sha is None:
                    return None
                if node.fail_delete:
                    return self._send(500, {"detail": "boom"})
                node.corrupt.discard(sha)
                if node.blobs.pop(sha, None) is None:
                    return self._send(404, {"detail": "not found"})
                self.send_response(204)
                self.end_headers()
                return None

            def do_POST(self):
                node.requests.append(("POST", self.path))
                if not self._auth():
                    return None
                sha, verify = self._sha()
                if sha is None:
                    return None
                if not verify:
                    return self._send(405, {"detail": "method not allowed"})
                if sha not in node.blobs:
                    return self._send(404, {"detail": "not found"})
                ok = sha not in node.corrupt
                return self._send(200, {"sha256": sha, "ok": ok, "size": len(node.blobs[sha])})

        self._server = ThreadingHTTPServer(("127.0.0.1", self.port), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_address[1]
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
