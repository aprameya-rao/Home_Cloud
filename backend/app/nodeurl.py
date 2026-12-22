"""Node ``base_url`` validation (contract 5.1): SSRF guard for URLs the primary will call."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlsplit

from .config import Settings

COMPOSE_SERVICE_NAMES = frozenset(
    {"backend", "worker", "postgres", "seaweedfs", "frontend", "caddy"}
)
MAX_URL_CHARS = 2048
IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address


class NodeUrlError(ValueError):
    pass


def normalize_base_url(v: str) -> str:
    """Syntactic check; returns ``scheme://host[:port]`` (no path)."""
    if not isinstance(v, str):
        raise NodeUrlError("base_url must be a string")
    v = v.strip()
    if len(v) > MAX_URL_CHARS:
        raise NodeUrlError("base_url too long")
    if any(c in v for c in "?#@\\") or any(ord(c) < 0x21 or ord(c) == 0x7F for c in v):
        raise NodeUrlError("base_url must not contain credentials, query, fragment or spaces")
    try:
        parts = urlsplit(v)
        port = parts.port
    except ValueError as e:
        raise NodeUrlError("base_url is not a valid URL") from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise NodeUrlError("base_url must be an http:// or https:// URL")
    if parts.path not in ("", "/"):
        raise NodeUrlError("base_url must not contain a path")
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")


def _ip(host: str) -> IPAddress | None:
    try:
        return ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None


def _check_ip(ip: IPAddress, settings: Settings) -> None:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip.is_loopback and not settings.node_allow_loopback:
        raise NodeUrlError("base_url must not point to a loopback address")
    if ip.is_unspecified or ip.is_multicast:
        raise NodeUrlError("base_url host is not a usable address")
    nets = settings.allowed_networks
    if nets and not any(ip.version == n.version and ip in n for n in nets):
        raise NodeUrlError("base_url host is not in HC_NODE_ALLOWED_NETWORKS")


def check_node_base_url(url: str, settings: Settings, *, resolve: bool = True) -> str:
    """Validate the URL against the host policy; return the normalised URL.

    Hostnames are resolved when ``HC_NODE_ALLOWED_NETWORKS`` is set (every address must be
    allowed) or when ``resolve`` is true and loopback is forbidden.
    """
    return _check(url, settings, resolve)[0]


def pin_node_base_url(url: str, settings: Settings) -> tuple[str, str | None]:
    """Validate like :func:`check_node_base_url` (without forcing resolution) and return
    ``(normalised_url, ip)``.

    ``ip`` is the checked address to connect to when the host is a name that was resolved
    against ``HC_NODE_ALLOWED_NETWORKS``; connecting to it (instead of resolving again)
    closes the DNS-rebinding window between the check and the connection. ``None`` when the
    host is a literal IP or no allow-list is configured.
    """
    return _check(url, settings, False)


def _check(url: str, settings: Settings, resolve: bool) -> tuple[str, str | None]:
    norm = normalize_base_url(url)
    host = urlsplit(norm).hostname or ""
    ip = _ip(host)
    if ip is not None:
        _check_ip(ip, settings)
        return norm, None
    if not settings.node_allow_loopback and (
        host == "localhost" or host.endswith(".localhost")
    ):
        raise NodeUrlError("base_url must not point to localhost")
    if host in COMPOSE_SERVICE_NAMES or host.split(".", 1)[0] in COMPOSE_SERVICE_NAMES:
        raise NodeUrlError("base_url must not point to a HomeCloud service")
    if resolve or settings.allowed_networks:
        try:
            infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
        except OSError as e:
            if settings.allowed_networks:
                raise NodeUrlError("base_url host does not resolve") from e
            return norm, None  # unresolvable now; connections to it will simply fail
        pinned: str | None = None
        for info in infos:
            addr = _ip(str(info[4][0]).split("%", 1)[0])
            if addr is not None:
                _check_ip(addr, settings)
                pinned = pinned or str(addr)
        if settings.allowed_networks:
            if pinned is None:
                raise NodeUrlError("base_url host does not resolve")
            return norm, pinned
    return norm, None
