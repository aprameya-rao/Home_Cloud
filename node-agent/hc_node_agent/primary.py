"""Node state (node_id/node_token) and the register/heartbeat client for the primary."""

from __future__ import annotations

import http.client
import json
import logging
import os
import random
import threading
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .config import Config
from .store import BlobStore
from .util import detect_local_ip, write_json_atomic

log = logging.getLogger("hc_node_agent.primary")

REQUEST_TIMEOUT = 10.0
MAX_BACKOFF = 60.0
# Contract 5.2: after "403 node revoked" on register, wait at least this long between attempts.
REVOKED_BACKOFF = 600.0


class NodeState:
    """Thread-safe holder of the registration state, persisted as a 0600 JSON file."""

    def __init__(self, path: str, node_name: str) -> None:
        self.path = path
        self.node_name = node_name
        self._lock = threading.Lock()
        self.node_id: str | None = None
        self._token: str | None = None

    def load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except FileNotFoundError:
            return
        except (OSError, ValueError) as exc:
            log.warning("ignoring unreadable state file %s: %s", self.path, exc)
            return
        if not isinstance(data, dict) or data.get("node_name") != self.node_name:
            log.info("state file belongs to another node name; will register again")
            return
        token = data.get("node_token")
        with self._lock:
            self.node_id = data.get("node_id") if isinstance(data.get("node_id"), str) else None
            self._token = token if isinstance(token, str) and token else None
        try:
            if os.stat(self.path).st_mode & 0o077:
                os.chmod(self.path, 0o600)
        except OSError:
            pass

    @property
    def token(self) -> str | None:
        with self._lock:
            return self._token

    def set(self, node_id: str, token: str) -> None:
        with self._lock:
            self.node_id, self._token = node_id, token
            data = {"node_name": self.node_name, "node_id": node_id, "node_token": token}
            write_json_atomic(self.path, data, mode=0o600)

    def clear_token(self) -> None:
        with self._lock:
            self._token = None


class PrimaryError(Exception):
    def __init__(self, status: int | None, message: str) -> None:
        super().__init__(message)
        self.status = status


def _post_json(url: str, payload: dict, token: str | None = None) -> dict:
    data = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json",
               "User-Agent": f"hc-node-agent/{__version__}"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
            body = resp.read(1 << 20)
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = str(json.loads(exc.read(4096)).get("detail", ""))[:200]
        except Exception:
            pass
        raise PrimaryError(exc.code, f"HTTP {exc.code} {detail}".strip()) from None
    except (urllib.error.URLError, OSError, http.client.HTTPException, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        raise PrimaryError(None, f"unreachable: {reason}") from None
    try:
        result = json.loads(body)
    except ValueError:
        raise PrimaryError(None, "invalid JSON from primary") from None
    if not isinstance(result, dict):
        raise PrimaryError(None, "unexpected response from primary")
    return result


class PrimaryClient(threading.Thread):
    """Registers with the primary when needed, then heartbeats every interval."""

    def __init__(self, config: Config, state: NodeState, store: BlobStore,
                 listen_port: int, stop_event: threading.Event) -> None:
        super().__init__(name="primary-client", daemon=True)
        self.config = config
        self.state = state
        self.store = store
        self.listen_port = listen_port
        self.stop_event = stop_event
        self._backoff = 1.0
        self._reachable: bool | None = None
        self.revoked = False

    # ---- payload ---------------------------------------------------------

    def base_url(self) -> str:
        if self.config.advertise_url:
            return self.config.advertise_url
        host = self.config.listen_host
        if host in ("0.0.0.0", "", "::"):
            parsed = urllib.parse.urlsplit(self.config.primary_url)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            host = detect_local_ip(parsed.hostname or "", port) or "127.0.0.1"
        return f"http://{host}:{self.listen_port}"

    def _payload(self) -> dict:
        payload = {"base_url": self.base_url(), "agent_version": __version__}
        payload.update(self.store.stats())
        return payload

    # ---- protocol --------------------------------------------------------

    def register(self) -> None:
        payload = self._payload()
        payload.update(name=self.config.node_name, enroll_token=self.config.enroll_token)
        result = _post_json(f"{self.config.primary_url}/api/node-agent/register", payload)
        node_id, token = result.get("node_id"), result.get("node_token")
        if not isinstance(node_id, str) or not isinstance(token, str) or not token:
            raise PrimaryError(None, "register response lacks node_id/node_token")
        self.state.set(node_id, token)
        log.info("registered as %s (node_id=%s, base_url=%s)", self.config.node_name, node_id, payload["base_url"])

    def heartbeat(self) -> None:
        token = self.state.token
        if not token:
            raise PrimaryError(401, "no token")
        _post_json(f"{self.config.primary_url}/api/node-agent/heartbeat", self._payload(), token=token)

    def step(self) -> float:
        """Do one register-or-heartbeat round; return seconds to wait before the next."""
        try:
            if not self.state.token:
                self.register()
            else:
                try:
                    self.heartbeat()
                except PrimaryError as exc:
                    if exc.status != 401:
                        raise
                    log.warning("primary rejected the node token; registering again")
                    self.state.clear_token()
                    self.register()
                    self.heartbeat()
        except PrimaryError as exc:
            if exc.status == 403:
                return self._on_revoked(exc)
            self._mark(False, exc)
            delay = self._backoff
            self._backoff = min(self._backoff * 2, MAX_BACKOFF)
            if self.state.token:  # registered: keep the normal heartbeat cadence at most
                delay = min(delay, self.config.heartbeat_seconds)
            return delay * random.uniform(0.8, 1.2)
        if self.revoked:
            log.warning("node %s was re-approved by the primary; registered again", self.config.node_name)
            self.revoked = False
        self._mark(True, None)
        self._backoff = 1.0
        return self.config.heartbeat_seconds

    def _on_revoked(self, exc: PrimaryError) -> float:
        """403 on register: the node was revoked by an admin (contract 5.2). Keep serving
        (the primary may still read blobs once it re-approves us) but only retry rarely."""
        self.revoked = True
        self._reachable = True  # the primary answered
        delay = REVOKED_BACKOFF * random.uniform(1.0, 1.2)  # jitter only upwards: never < 10 min
        log.error("primary refused registration of %s: node revoked (%s). An admin must re-approve it "
                  "(POST /api/nodes/{id}/approve). Still serving; next attempt in %.0f s",
                  self.config.node_name, exc, delay)
        return delay

    def _mark(self, ok: bool, exc: PrimaryError | None) -> None:
        if ok:
            if self._reachable is False:
                log.info("primary reachable again")
            self._reachable = True
            return
        if exc is not None and exc.status == 401:
            log.error("registration refused (check HC_NODE_ENROLL_TOKEN): %s", exc)
        elif self._reachable is not False:
            log.warning("primary request failed: %s (will retry)", exc)
        else:
            log.debug("primary request failed: %s", exc)
        self._reachable = False

    def run(self) -> None:
        while not self.stop_event.is_set():
            try:
                delay = self.step()
            except Exception:  # never let the client thread die
                log.exception("unexpected error in primary client")
                delay = self.config.heartbeat_seconds
            self.stop_event.wait(delay)
