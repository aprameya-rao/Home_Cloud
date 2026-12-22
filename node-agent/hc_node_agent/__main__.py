"""Entry point: ``python3 -m hc_node_agent [--env-file PATH]``."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
import time

from . import __version__
from .config import ConfigError, load_config
from .primary import NodeState, PrimaryClient
from .server import make_server
from .store import BlobStore, DataDirLocked, DataDirNotOurs
from .util import setup_logging

log = logging.getLogger("hc_node_agent")

SHUTDOWN_GRACE_SECONDS = 10.0
CLIENT_JOIN_TIMEOUT = 2.0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hc_node_agent", description="HomeCloud storage node agent")
    parser.add_argument("--env-file", help="KEY=VALUE file (process environment takes precedence)")
    parser.add_argument("--check-config", action="store_true", help="validate the configuration and exit")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args(argv)

    try:
        config = load_config(env_file=args.env_file)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(config.log_level)
    if args.check_config:
        log.info("configuration OK: %r", config)
        return 0

    store = BlobStore(config.data_dir, config.quota_bytes, config.reserve_bytes)
    try:
        store.open()
    except DataDirLocked as exc:
        log.error("%s", exc)
        return 1
    except DataDirNotOurs as exc:
        log.error("configuration error: %s", exc)
        return 2
    except OSError as exc:
        log.error("cannot use data dir %s: %s", config.data_dir, exc)
        return 1

    state = NodeState(config.state_file, config.node_name)
    state.load()

    try:
        server = make_server(config.listen_host, config.listen_port, store, state, config.node_name,
                             config.max_connections)
    except OSError as exc:
        log.error("cannot listen on %s:%d: %s", config.listen_host, config.listen_port, exc)
        store.close()
        return 1
    port = server.server_address[1]

    stop = threading.Event()

    def on_signal(signum, _frame) -> None:
        log.info("received %s, shutting down", signal.Signals(signum).name)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)

    server_thread = threading.Thread(target=server.serve_forever, name="http", daemon=True)
    server_thread.start()
    log.info("hc-node-agent %s (%s) listening on %s:%d, data dir %s",
             __version__, config.node_name, config.listen_host, port, config.data_dir)

    client = PrimaryClient(config, state, store, port, stop)
    client.start()

    while not stop.wait(1.0):
        if not server_thread.is_alive():
            log.error("HTTP server stopped unexpectedly")
            stop.set()

    server.shutdown()  # stop accepting new requests
    deadline = time.monotonic() + SHUTDOWN_GRACE_SECONDS
    while store.inflight and time.monotonic() < deadline:
        time.sleep(0.1)  # let in-flight uploads finish
    server.server_close()
    client.join(timeout=CLIENT_JOIN_TIMEOUT)
    store.close()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
