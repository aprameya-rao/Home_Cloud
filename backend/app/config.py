"""Runtime configuration. Every setting comes from an ``HC_*`` environment variable."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

VERSION = "0.1.0"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="HC_", extra="ignore")

    database_url: str = "postgresql+psycopg://homecloud:homecloud@postgres:5432/homecloud"

    seaweed_filer_url: str = "http://seaweedfs:8888"
    seaweed_prefix: str = "/homecloud/files"
    # Optional: store primary copies in a local directory instead of SeaweedFS
    # (development without SeaweedFS). Empty = use SeaweedFS.
    blobstore_local_dir: str = ""

    # Read-only existing data. Empty string disables the HDD source.
    hdd_path: str = "/hdd"

    admin_username: str = "admin"
    admin_password: SecretStr | None = None

    node_enroll_token: SecretStr

    cookie_secure: bool = False
    session_ttl_hours: int = Field(default=168, ge=1)
    max_upload_bytes: int = Field(default=2 * 1024**3, ge=1)

    replication_target: int = Field(default=1, ge=0)
    node_offline_after_seconds: int = Field(default=30, ge=1)
    worker_interval_seconds: float = Field(default=5, gt=0)
    replica_max_attempts: int = Field(default=10, ge=1)
    verify_interval_seconds: int = Field(default=300, ge=1)
    verify_sample_size: int = Field(default=5, ge=0)
    # Priority re-verifications (contract 5.3) done per worker tick.
    verify_priority_batch: int = Field(default=50, ge=1)
    # Failed replicas are retried after this long (contract 5.4).
    replica_failed_retry_seconds: int = Field(default=3600, ge=1)
    # Per-node time budget for transfers within one worker tick (fairness between nodes).
    worker_node_budget_seconds: float = Field(default=60, gt=0)
    node_connect_timeout_seconds: float = Field(default=3, gt=0)
    node_timeout_seconds: float = Field(default=30, gt=0)
    # Slowest on-node re-hash rate assumed for POST .../verify: its read timeout is
    # HC_NODE_TIMEOUT_SECONDS + size / this.
    node_hash_rate_bytes: int = Field(default=1024 * 1024, ge=1)

    # Cap on request bodies other than POST /api/files (JSON APIs), enforced before parsing.
    max_json_bytes: int = Field(default=1024 * 1024, ge=1024)
    # Postgres lock_timeout for request paths that lock node/replica rows (revoke, purge,
    # heartbeat): a request waiting longer gets 503 + Retry-After instead of piling up.
    lock_timeout_seconds: float = Field(default=5, gt=0)

    # Comma-separated CIDRs node base_urls must be in (empty = any non-loopback host).
    # Required in production: with it set, node hostnames are resolved once per connection
    # and the client connects to the checked address (no DNS-rebinding window).
    node_allowed_networks: str = ""
    # Development/tests only: accept loopback node base_urls.
    node_allow_loopback: bool = False

    # Where multipart uploads are spooled (empty = system temp dir).
    upload_tmp_dir: str = ""
    # Names hidden (and unreachable) at the HDD root, comma-separated (contract 5.8).
    hdd_hidden: str = "homecloud,lost+found,$RECYCLE.BIN,System Volume Information"

    enable_api_docs: bool = False

    # Login throttling (contract 5.11).
    login_max_failures: int = Field(default=5, ge=1)
    login_ip_max_failures: int = Field(default=20, ge=1)
    login_window_seconds: int = Field(default=300, ge=1)
    login_max_concurrent_hashes: int = Field(default=2, ge=1)

    log_level: str = "INFO"

    @field_validator("node_enroll_token")
    @classmethod
    def _enroll_token_length(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 24:
            raise ValueError("HC_NODE_ENROLL_TOKEN must be at least 24 characters")
        return v

    @field_validator("node_allowed_networks")
    @classmethod
    def _networks(cls, v: str) -> str:
        import ipaddress

        for part in v.split(","):
            if part.strip():
                ipaddress.ip_network(part.strip(), strict=False)  # ValueError -> startup fails
        return v

    @property
    def allowed_networks(self) -> list:
        import ipaddress

        return [ipaddress.ip_network(p.strip(), strict=False)
                for p in self.node_allowed_networks.split(",") if p.strip()]

    @property
    def hdd_hidden_names(self) -> frozenset[str]:
        return frozenset(n.strip().casefold() for n in self.hdd_hidden.split(",") if n.strip())

    @field_validator("seaweed_prefix")
    @classmethod
    def _prefix(cls, v: str) -> str:
        v = "/" + v.strip("/")
        return "" if v == "/" else v

    @field_validator("seaweed_filer_url")
    @classmethod
    def _filer(cls, v: str) -> str:
        return v.rstrip("/")


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
