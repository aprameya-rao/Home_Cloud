"""Shared test fixtures: a real agent server on an ephemeral port with a temp data dir."""

from __future__ import annotations

import hashlib
import http.client
import json
import logging
import os
import shutil
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from hc_node_agent.primary import NodeState
from hc_node_agent.server import make_server
from hc_node_agent.store import BlobStore

TOKEN = "test-node-token-0123456789"

# Keep test output clean; set HC_TEST_LOG=1 to see the agent's logs.
if not os.environ.get("HC_TEST_LOG"):
    logging.getLogger("hc_node_agent").setLevel(logging.CRITICAL)


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class AgentTestCase(unittest.TestCase):
    quota_bytes: int | None = None
    reserve_bytes: int = 0

    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="hc-node-test-")
        self.data_dir = os.path.join(self.tmp, "data")
        self.state_file = os.path.join(self.tmp, "state", "state.json")
        self.state = NodeState(self.state_file, "test-node")
        self.state.set("11111111-1111-1111-1111-111111111111", TOKEN)
        self.start_server()

    def start_server(self) -> None:
        self.store = BlobStore(self.data_dir, self.quota_bytes, self.reserve_bytes)
        self.store.open()
        self.server = make_server("127.0.0.1", 0, self.store, self.state, "test-node")
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()

    def stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()

    def tearDown(self) -> None:
        self.stop_server()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def conn(self) -> http.client.HTTPConnection:
        return http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)

    def request(self, method: str, path: str, body: bytes | None = None, token: str | None = TOKEN,
                headers: dict | None = None):
        h = dict(headers or {})
        if token is not None:
            h["Authorization"] = f"Bearer {token}"
        c = self.conn()
        try:
            c.request(method, path, body=body, headers=h)
            resp = c.getresponse()
            data = resp.read()
            return resp.status, dict(resp.getheaders()), data
        finally:
            c.close()

    def json_request(self, *args, **kwargs):
        status, _headers, data = self.request(*args, **kwargs)
        return status, (json.loads(data) if data else None)

    def put(self, data: bytes, digest: str | None = None):
        return self.json_request("PUT", f"/v1/blobs/{digest or sha(data)}", body=data)
