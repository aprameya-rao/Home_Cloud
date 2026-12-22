"""HTTP client for the node agent ``/v1`` API (contract section 3)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

import httpx

from .nodeurl import NodeUrlError, normalize_base_url, pin_node_base_url

SHA_RE = re.compile(r"^[0-9a-f]{64}$")
CHUNK = 1024 * 1024


class NodeUnavailable(Exception):
    """Network error, timeout or unexpected response talking to a node."""


# Minimum throughput assumed for a PUT (upload + on-node re-hash of an existing blob on a
# slow phone): the read timeout grows with the blob size.
PUT_MIN_BYTES_PER_SECOND = 1024 * 1024


@dataclass
class PutResult:
    status_code: int
    detail: str = ""
    retry_after: float | None = None  # from a 503 (node at its connection cap)


class _NodeBlobReader:
    def __init__(self, resp: httpx.Response) -> None:
        self._resp = resp
        cl = resp.headers.get("content-length")
        self.size: int | None = int(cl) if cl and cl.isdigit() else None

    def iter_chunks(self) -> Iterator[bytes]:
        try:
            yield from self._resp.iter_bytes(CHUNK)
        finally:
            self.close()

    def close(self) -> None:
        self._resp.close()


def _sha(sha256: str) -> str:
    if not SHA_RE.fullmatch(sha256):
        raise ValueError("invalid sha256")
    return sha256


class PinnedTransport(httpx.BaseTransport):
    """Connect to a fixed, already validated IP address instead of resolving the URL's host.

    The ``Host`` header (set when the request was built) and the TLS server name / certificate
    check (``sni_hostname``) keep using the original host name.
    """

    def __init__(self, ip: str, inner: httpx.BaseTransport | None = None) -> None:
        self.ip = ip
        self._inner = inner or httpx.HTTPTransport()

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        request.url = request.url.copy_with(host=self.ip)
        request.extensions = {**request.extensions, "sni_hostname": host}
        return self._inner.handle_request(request)

    def close(self) -> None:
        self._inner.close()


class NodeClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        timeout: float = 30.0,
        transport: httpx.BaseTransport | None = None,
        connect_timeout: float = 3.0,
        connect_ip: str | None = None,
        hash_rate: int = PUT_MIN_BYTES_PER_SECOND,
    ) -> None:
        self.base = httpx.URL(normalize_base_url(base_url))
        self.hash_rate = max(int(hash_rate), 1)
        if connect_ip is not None:
            transport = PinnedTransport(connect_ip, transport)
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=connect_timeout),
            headers={"Authorization": f"Bearer {token}"},
            transport=transport,
        )

    def _scaled_timeout(self, size: int, rate: int) -> httpx.Timeout:
        base = self._client.timeout
        read = (base.read or 30.0) + max(size, 0) / rate
        return httpx.Timeout(read, connect=base.connect, write=base.write, pool=base.pool)

    def __enter__(self) -> NodeClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def url(self, path: str) -> httpx.URL:
        """Node URL for ``path``: only the path component is set, never concatenated."""
        return self.base.copy_with(path=path, query=None, fragment=None)

    def _req(self, method: str, path: str, **kw: Any) -> httpx.Response:
        try:
            return self._client.request(method, self.url(path), **kw)
        except httpx.HTTPError as e:
            raise NodeUnavailable(f"{method} {path}: {type(e).__name__}") from e

    def health(self) -> dict:
        r = self._req("GET", "/v1/health")
        if r.status_code != 200:
            raise NodeUnavailable(f"health returned HTTP {r.status_code}")
        return r.json()

    def capacity(self) -> dict:
        r = self._req("GET", "/v1/capacity")
        if r.status_code != 200:
            raise NodeUnavailable(f"capacity returned HTTP {r.status_code}")
        return r.json()

    def put_blob(self, sha256: str, chunks: Iterable[bytes], size: int) -> PutResult:
        """Stream ``size`` bytes. Returns the HTTP status; raises NodeUnavailable on I/O error."""
        r = self._req(
            "PUT",
            f"/v1/blobs/{_sha(sha256)}",
            content=chunks,
            headers={
                "Content-Length": str(size),
                "Content-Type": "application/octet-stream",
            },
            timeout=self._scaled_timeout(size, PUT_MIN_BYTES_PER_SECOND),
        )
        detail = ""
        retry_after = None
        if r.status_code not in (200, 201):
            try:
                detail = str(r.json().get("detail", ""))[:500]
            except ValueError:
                detail = r.text[:200]
            ra = r.headers.get("retry-after", "")
            if r.status_code == 503:
                retry_after = float(ra) if ra.isdigit() else 5.0
        return PutResult(r.status_code, detail, retry_after)

    def head_blob(self, sha256: str, timeout: float | None = None) -> int | None:
        kw: dict[str, Any] = {}
        if timeout is not None:
            base = self._client.timeout
            kw["timeout"] = httpx.Timeout(timeout, connect=base.connect)
        r = self._req("HEAD", f"/v1/blobs/{_sha(sha256)}", **kw)
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise NodeUnavailable(f"HEAD returned HTTP {r.status_code}")
        return int(r.headers.get("content-length", "0"))

    def open_blob(self, sha256: str) -> _NodeBlobReader | None:
        """Streamed GET. ``None`` if the node does not have it."""
        req = self._client.build_request("GET", self.url(f"/v1/blobs/{_sha(sha256)}"))
        try:
            resp = self._client.send(req, stream=True)
        except httpx.HTTPError as e:
            raise NodeUnavailable(f"GET blob: {type(e).__name__}") from e
        if resp.status_code == 200:
            return _NodeBlobReader(resp)
        resp.close()
        if resp.status_code == 404:
            return None
        raise NodeUnavailable(f"GET blob returned HTTP {resp.status_code}")

    def delete_blob(self, sha256: str) -> bool:
        """True if deleted, False if it was not there."""
        r = self._req("DELETE", f"/v1/blobs/{_sha(sha256)}")
        if r.status_code in (200, 204):
            return True
        if r.status_code == 404:
            return False
        raise NodeUnavailable(f"DELETE returned HTTP {r.status_code}")

    def verify_blob(self, sha256: str, size: int = 0) -> dict | None:
        """The verify result, or ``None`` on 404.

        The node re-hashes ``size`` bytes before answering, so the read timeout grows with
        the size (``HC_NODE_TIMEOUT_SECONDS + size / HC_NODE_HASH_RATE_BYTES``).
        """
        r = self._req("POST", f"/v1/blobs/{_sha(sha256)}/verify",
                      timeout=self._scaled_timeout(size, self.hash_rate))
        if r.status_code == 404:
            return None
        if r.status_code != 200:
            raise NodeUnavailable(f"verify returned HTTP {r.status_code}")
        return r.json()


NodeClientFactory = Callable[[Any], NodeClient]


def make_node_client_factory(settings: Any = None, timeout: float | None = None
                             ) -> NodeClientFactory:
    """Return ``factory(node) -> NodeClient`` using the node's stored bearer token.

    With ``settings``, the node's ``base_url`` is re-checked against the host policy
    (contract 5.1) before every client is built; a refused URL raises ``NodeUnavailable``.
    With ``HC_NODE_ALLOWED_NETWORKS`` set, a host name is resolved once, every address is
    checked, and the client connects to the checked address (DNS pinning).
    """
    read_timeout = timeout or (settings.node_timeout_seconds if settings else 30.0)
    connect = settings.node_connect_timeout_seconds if settings else 3.0
    hash_rate = settings.node_hash_rate_bytes if settings else PUT_MIN_BYTES_PER_SECOND

    def factory(node: Any) -> NodeClient:
        url = node.base_url
        ip = None
        if settings is not None:
            try:
                url, ip = pin_node_base_url(url, settings)
            except NodeUrlError as e:
                raise NodeUnavailable(f"refused node URL: {e}") from e
        return NodeClient(url, node.node_token or "", timeout=read_timeout,
                          connect_timeout=connect, connect_ip=ip, hash_rate=hash_rate)

    return factory
