"""Replication worker: ``python -m app.worker`` (contract section 4)."""

from __future__ import annotations

import logging
import signal
import threading
import time

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from . import replication
from .blobstore import BlobStore, blobstore_from_settings
from .config import Settings, get_settings
from .db import make_engine, make_sessionmaker
from .main import configure_logging, warn_if_no_node_allowlist
from .nodeclient import NodeClientFactory, make_node_client_factory

log = logging.getLogger("homecloud.worker")


class Worker:
    def __init__(
        self,
        settings: Settings,
        factory: sessionmaker[Session],
        blobstore: BlobStore,
        client_factory: NodeClientFactory,
    ) -> None:
        self.settings = settings
        self.factory = factory
        self.blobstore = blobstore
        self.client_factory = client_factory
        self.stop_event = threading.Event()
        self._last_verify = 0.0

    def _step(self, name: str, fn) -> None:  # noqa: ANN001
        try:
            fn()
        except Exception:
            log.exception("worker step %s failed", name)

    def tick(self, *, force_verify: bool = False) -> None:
        s = self.settings

        def offline() -> None:
            with self.factory() as session:
                replication.mark_offline(session, s)

        def reconcile() -> None:
            with self.factory() as session:
                replication.reconcile(session, s)

        def pending() -> None:
            # Round-robin across nodes with a per-node time budget; stays responsive to SIGTERM.
            replication.process_pending(
                self.factory, s, self.blobstore, self.client_factory, limit=1000,
                should_stop=self.stop_event.is_set,
            )

        self._step("mark_offline", offline)
        self._step("reconcile", reconcile)
        self._step("process_pending", pending)
        self._step(
            "blob_deletes",
            lambda: replication.process_blob_deletes(self.factory, s, self.client_factory),
        )
        self._step(
            "verify_priority",
            lambda: replication.verify_priority(self.factory, s, self.client_factory,
                                                self.blobstore),
        )
        now = time.monotonic()
        if force_verify or now - self._last_verify >= s.verify_interval_seconds:
            self._last_verify = now
            self._step(
                "verify",
                lambda: replication.verify_sample(self.factory, s, self.client_factory,
                                                  self.blobstore),
            )

    def wait_for_database(self) -> None:
        """Retry until the DB is reachable and migrations have created the schema."""
        delay = 1.0
        while not self.stop_event.is_set():
            try:
                with self.factory() as session:
                    session.execute(text("SELECT 1 FROM replicas LIMIT 1"))
                return
            except Exception as e:
                log.info("waiting for database/migrations (%s)", type(e).__name__)
                self.stop_event.wait(delay)
                delay = min(delay * 2, 10.0)

    def run(self) -> None:
        log.info("worker starting (interval=%ss)", self.settings.worker_interval_seconds)
        self.wait_for_database()
        while not self.stop_event.is_set():
            started = time.monotonic()
            self.tick()
            elapsed = time.monotonic() - started
            self.stop_event.wait(max(0.0, self.settings.worker_interval_seconds - elapsed))
        log.info("worker stopped")


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    warn_if_no_node_allowlist(settings)
    engine = make_engine(settings.database_url)
    worker = Worker(
        settings,
        make_sessionmaker(engine),
        blobstore_from_settings(settings),
        make_node_client_factory(settings),
    )

    def _stop(signum: int, _frame: object) -> None:
        log.info("received signal %d; finishing current step", signum)
        worker.stop_event.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        worker.run()
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
