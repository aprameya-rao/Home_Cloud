"""Password hashing, opaque tokens and in-process login throttling."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
import time
from collections import deque

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

_hasher = PasswordHasher()  # Argon2id with library defaults
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe(16))


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    """Constant-ish time verification; runs a dummy verify when the user is unknown."""
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def new_token() -> str:
    """Random 32-byte URL-safe token."""
    return secrets.token_urlsafe(32)


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


class LoginThrottle:
    """In-process login throttle (contract 1.2, 5.11).

    Blocks after ``max_failures`` failures per (ip, username) or ``ip_max_failures`` failures
    per ip across all usernames, within ``window_seconds``.
    """

    _MAX_KEYS = 10_000

    def __init__(self, max_failures: int = 5, window_seconds: float = 300.0,
                 ip_max_failures: int = 20) -> None:
        self.max_failures = max_failures
        self.ip_max_failures = ip_max_failures
        self.window = window_seconds
        self._failures: dict[tuple[str, str], deque[float]] = {}
        self._ip_failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _key(ip: str, username: str) -> tuple[str, str]:
        return (ip, username.casefold())

    def _prune(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - self.window:
            q.popleft()

    def _count(self, table: dict, key: object, now: float) -> int:
        q = table.get(key)
        if not q:
            return 0
        self._prune(q, now)
        return len(q)

    def is_blocked(self, ip: str, username: str) -> bool:
        now = time.monotonic()
        with self._lock:
            return (
                self._count(self._failures, self._key(ip, username), now) >= self.max_failures
                or self._count(self._ip_failures, ip, now) >= self.ip_max_failures
            )

    def _gc(self, table: dict, now: float) -> None:
        if len(table) > self._MAX_KEYS:
            cutoff = now - self.window
            for k in [k for k, q in table.items() if not q or q[-1] <= cutoff]:
                del table[k]

    def record_failure(self, ip: str, username: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._gc(self._failures, now)
            self._gc(self._ip_failures, now)
            for table, key in ((self._failures, self._key(ip, username)),
                               (self._ip_failures, ip)):
                q = table.setdefault(key, deque())
                self._prune(q, now)
                q.append(now)

    def reset(self, ip: str, username: str) -> None:
        """Successful login: clear that (ip, username); the per-ip count keeps decaying."""
        with self._lock:
            self._failures.pop(self._key(ip, username), None)
