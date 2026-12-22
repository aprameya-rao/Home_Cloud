"""Small helpers shared by the agent modules."""

from __future__ import annotations

import json
import logging
import os
import re
import socket
import sys
import tempfile
from typing import Any

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

_SIZE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([kmgt]?)(?:i?b)?\s*$", re.IGNORECASE)
_SIZE_MULT = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30, "t": 1 << 40}


def parse_size(text: str) -> int:
    """Parse a byte size such as ``1048576``, ``512M``, ``1.5G``, ``2GiB`` (binary units).

    Raises ``ValueError`` on anything else.
    """
    m = _SIZE_RE.match(text)
    if not m:
        raise ValueError(f"invalid size: {text!r}")
    number, unit = m.group(1), m.group(2).lower()
    value = float(number) * _SIZE_MULT[unit] if "." in number else int(number) * _SIZE_MULT[unit]
    return int(value)


def setup_logging(level: str) -> None:
    logging.basicConfig(
        stream=sys.stderr,
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def fsync_dir(path: str) -> None:
    """Best-effort fsync of a directory (not supported everywhere, e.g. some FUSE mounts)."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_json_atomic(path: str, data: Any, mode: int = 0o600) -> None:
    """Write JSON to ``path`` atomically (temp file + fsync + rename) with the given mode."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".tmp", dir=directory)
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    fsync_dir(directory)


def detect_local_ip(remote_host: str, remote_port: int = 80) -> str | None:
    """Return the local IPv4 address the OS would use to reach ``remote_host``.

    Uses the UDP-connect trick: no packet is sent.
    """
    try:
        infos = socket.getaddrinfo(remote_host, remote_port, socket.AF_INET, socket.SOCK_DGRAM)
    except OSError:
        return None
    for _family, _type, _proto, _canon, addr in infos:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(addr)
            ip = s.getsockname()[0]
            if ip and ip != "0.0.0.0":
                return ip
        except OSError:
            continue
        finally:
            s.close()
    return None
