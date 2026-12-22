"""Configuration from environment variables and an optional KEY=VALUE env file."""

from __future__ import annotations

import os
import urllib.parse
from collections.abc import Mapping
from dataclasses import dataclass

from .util import NAME_RE, parse_size

DEFAULT_STATE_FILE = "~/.local/state/homecloud-node/state.json"
DEFAULT_LISTEN = "0.0.0.0:8700"
DEFAULT_RESERVE = "256M"
DEFAULT_HEARTBEAT = "10"
DEFAULT_MAX_CONNECTIONS = "32"
WILDCARD_HOSTS = ("0.0.0.0", "::", "")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    node_name: str
    primary_url: str
    enroll_token: str
    data_dir: str
    state_file: str
    listen_host: str
    listen_port: int
    advertise_url: str | None
    quota_bytes: int | None
    reserve_bytes: int
    heartbeat_seconds: float
    log_level: str
    max_connections: int = int(DEFAULT_MAX_CONNECTIONS)

    def __repr__(self) -> str:  # never leak the enrollment token
        return f"Config(node_name={self.node_name!r}, primary_url={self.primary_url!r}, data_dir={self.data_dir!r})"


def parse_env_file(path: str) -> dict[str, str]:
    """Parse ``KEY=VALUE`` lines. Blank lines and ``#`` comments are ignored, an
    optional ``export`` prefix is allowed, and values may be wrapped in single or
    double quotes (no escapes, no variable expansion)."""
    result: dict[str, str] = {}
    with open(path, encoding="utf-8") as fh:
        for lineno, raw in enumerate(fh, 1):
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].lstrip()
            key, sep, value = line.partition("=")
            key = key.strip()
            if not sep or not key or not key.replace("_", "").isalnum() or key[0].isdigit():
                raise ConfigError(f"{path}:{lineno}: expected KEY=VALUE")
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
                value = value[1:-1]
            result[key] = value
    return result


def _parse_listen(text: str) -> tuple[str, int]:
    host, sep, port = text.strip().rpartition(":")
    if not sep:
        raise ConfigError(f"HC_NODE_LISTEN must be HOST:PORT, got {text!r}")
    host = host.strip("[]") or "0.0.0.0"
    try:
        port_num = int(port)
    except ValueError:
        raise ConfigError(f"HC_NODE_LISTEN has an invalid port: {text!r}") from None
    if not 0 <= port_num <= 65535:
        raise ConfigError(f"HC_NODE_LISTEN port out of range: {text!r}")
    return host, port_num


def _check_url(name: str, value: str) -> str:
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ConfigError(f"{name} must be an http:// or https:// URL, got {value!r}")
    return value.rstrip("/")


def _is_termux(env: Mapping[str, str]) -> bool:
    return bool(env.get("TERMUX_VERSION")) or env.get("PREFIX", "").startswith("/data/data/com.termux/")


def load_config(env: Mapping[str, str] | None = None, env_file: str | None = None) -> Config:
    """Build the config. Process environment wins over values from ``env_file``."""
    merged: dict[str, str] = {}
    if env_file:
        try:
            merged.update(parse_env_file(env_file))
        except OSError as exc:
            raise ConfigError(f"cannot read env file {env_file}: {exc}") from None
    merged.update(os.environ if env is None else env)

    def get(key: str, default: str = "") -> str:
        return merged.get(key, default).strip() or default

    name = get("HC_NODE_NAME")
    if not NAME_RE.match(name):
        raise ConfigError("HC_NODE_NAME must match ^[a-z0-9][a-z0-9-]{0,62}$")

    primary = get("HC_PRIMARY_URL")
    if not primary:
        raise ConfigError("HC_PRIMARY_URL is required")
    primary = _check_url("HC_PRIMARY_URL", primary)

    enroll = get("HC_NODE_ENROLL_TOKEN")
    if not enroll or enroll == "CHANGE_ME":
        raise ConfigError("HC_NODE_ENROLL_TOKEN is required")

    data_dir = get("HC_NODE_DATA_DIR")
    if not data_dir:
        raise ConfigError("HC_NODE_DATA_DIR is required")
    data_dir = os.path.abspath(os.path.expanduser(data_dir))

    state_file = os.path.abspath(os.path.expanduser(get("HC_NODE_STATE_FILE", DEFAULT_STATE_FILE)))
    if os.path.commonpath([state_file, data_dir]) == data_dir:
        raise ConfigError("HC_NODE_STATE_FILE must not be inside HC_NODE_DATA_DIR (the token must stay private)")

    host, port = _parse_listen(get("HC_NODE_LISTEN", DEFAULT_LISTEN))
    if _is_termux(merged) and host in WILDCARD_HOSTS:
        # Project Context 5: on a phone the agent must not listen on Wi-Fi/mobile interfaces.
        raise ConfigError("on Android/Termux HC_NODE_LISTEN must name the USB or loopback address "
                          "(e.g. 127.0.0.1:8700 with ADB forwarding), not a wildcard address")

    advertise = get("HC_NODE_ADVERTISE_URL") or None
    if advertise:
        advertise = _check_url("HC_NODE_ADVERTISE_URL", advertise)

    try:
        quota_text = get("HC_NODE_QUOTA_BYTES")
        quota = parse_size(quota_text) if quota_text else None
        reserve = parse_size(get("HC_NODE_RESERVE_BYTES", DEFAULT_RESERVE))
    except ValueError as exc:
        raise ConfigError(str(exc)) from None

    try:
        heartbeat = float(get("HC_HEARTBEAT_SECONDS", DEFAULT_HEARTBEAT))
    except ValueError:
        raise ConfigError("HC_HEARTBEAT_SECONDS must be a number") from None
    if not heartbeat > 0:
        raise ConfigError("HC_HEARTBEAT_SECONDS must be > 0")

    try:
        max_connections = int(get("HC_NODE_MAX_CONNECTIONS", DEFAULT_MAX_CONNECTIONS))
    except ValueError:
        raise ConfigError("HC_NODE_MAX_CONNECTIONS must be an integer") from None
    if not 1 <= max_connections <= 1024:
        raise ConfigError("HC_NODE_MAX_CONNECTIONS must be between 1 and 1024")

    return Config(
        node_name=name,
        primary_url=primary,
        enroll_token=enroll,
        data_dir=data_dir,
        state_file=state_file,
        listen_host=host,
        listen_port=port,
        advertise_url=advertise,
        quota_bytes=quota,
        reserve_bytes=reserve,
        heartbeat_seconds=heartbeat,
        log_level=get("HC_LOG_LEVEL", "INFO").upper(),
        max_connections=max_connections,
    )
