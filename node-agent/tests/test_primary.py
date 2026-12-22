from __future__ import annotations

import json
import os
import shutil
import socket
import stat
import tempfile
import threading
import time
import unittest
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import helpers  # noqa: F401  (sets sys.path)

from hc_node_agent import __version__
from hc_node_agent.config import load_config
from hc_node_agent.primary import NodeState, PrimaryClient
from hc_node_agent.store import BlobStore

ENROLL = "enroll-secret"


class FakePrimary:
    """Minimal implementation of the node-facing API (contract section 2)."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.tokens: dict[str, str] = {}  # token -> node_id
        self.registrations: list[dict] = []
        self.heartbeats: list[dict] = []
        self.heartbeat_auth: list[str] = []
        self.fail_with: int | None = None
        self.revoked = False
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _reply(self, status, obj):
                body = json.dumps(obj).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with outer.lock:
                    if outer.fail_with:
                        return self._reply(outer.fail_with, {"detail": "boom"})
                    if self.path == "/api/node-agent/register":
                        outer.registrations.append(payload)
                        if outer.revoked:
                            return self._reply(403, {"detail": "node revoked"})
                        if payload.get("enroll_token") != ENROLL:
                            return self._reply(401, {"detail": "bad enroll token"})
                        token, node_id = uuid.uuid4().hex, str(uuid.uuid4())
                        # Name already registered: rotate its token.
                        for t, _ in list(outer.tokens.items()):
                            del outer.tokens[t]
                        outer.tokens[token] = node_id
                        return self._reply(200, {"node_id": node_id, "node_token": token})
                    if self.path == "/api/node-agent/heartbeat":
                        auth = self.headers.get("Authorization", "")
                        token = auth.removeprefix("Bearer ")
                        if token not in outer.tokens:
                            return self._reply(401, {"detail": "unknown token"})
                        outer.heartbeats.append(payload)
                        outer.heartbeat_auth.append(token)
                        return self._reply(200, {"ok": True, "node_id": outer.tokens[token],
                                                 "server_time": "2026-12-22T10:00:00Z"})
                return self._reply(404, {"detail": "not found"})

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    def revoke_all(self) -> None:
        with self.lock:
            self.tokens.clear()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


class PrimaryClientTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="hc-node-primary-")
        self.primary = FakePrimary()
        self.store = BlobStore(os.path.join(self.tmp, "data"))
        self.store.open()
        self.stop = threading.Event()

    def tearDown(self) -> None:
        self.stop.set()
        self.primary.close()
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_client(self, enroll=ENROLL, primary_url=None, advertise=None):
        env = {
            "HC_NODE_NAME": "hc-node1",
            "HC_PRIMARY_URL": primary_url or self.primary.url,
            "HC_NODE_ENROLL_TOKEN": enroll,
            "HC_NODE_DATA_DIR": os.path.join(self.tmp, "data"),
            "HC_NODE_STATE_FILE": os.path.join(self.tmp, "state", "state.json"),
            "HC_HEARTBEAT_SECONDS": "0.05",
        }
        if advertise:
            env["HC_NODE_ADVERTISE_URL"] = advertise
        config = load_config(env)
        state = NodeState(config.state_file, config.node_name)
        state.load()
        return PrimaryClient(config, state, self.store, 8700, self.stop), state, config

    def wait_for(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail("condition not reached")

    def test_register_then_heartbeat_and_reregister_on_401(self):
        client, state, config = self.make_client()
        client.start()
        self.wait_for(lambda: len(self.primary.heartbeats) >= 3)

        reg = self.primary.registrations[0]
        self.assertEqual(reg["name"], "hc-node1")
        self.assertEqual(reg["enroll_token"], ENROLL)
        self.assertEqual(reg["agent_version"], __version__)
        self.assertEqual(reg["base_url"], "http://127.0.0.1:8700")  # auto-detected via route to primary
        for key in ("capacity_bytes", "used_bytes", "free_bytes", "quota_bytes", "blob_count"):
            self.assertIn(key, reg)
            self.assertIn(key, self.primary.heartbeats[0])
        self.assertNotIn("enroll_token", self.primary.heartbeats[0])
        first_token = state.token
        self.assertEqual(self.primary.heartbeat_auth[0], first_token)

        # State file: 0600 and holds the token.
        mode = stat.S_IMODE(os.stat(config.state_file).st_mode)
        self.assertEqual(mode, 0o600)
        with open(config.state_file) as fh:
            saved = json.load(fh)
        self.assertEqual(saved["node_token"], first_token)
        self.assertEqual(saved["node_name"], "hc-node1")

        # Primary forgets the token -> agent re-registers and resumes heartbeats.
        self.primary.revoke_all()
        self.wait_for(lambda: len(self.primary.registrations) >= 2)
        self.wait_for(lambda: state.token is not None and state.token != first_token)
        n = len(self.primary.heartbeats)
        self.wait_for(lambda: len(self.primary.heartbeats) > n + 2)
        self.assertEqual(self.primary.heartbeat_auth[-1], state.token)
        self.stop.set()
        client.join(2)
        self.assertFalse(client.is_alive())

    def test_existing_state_skips_registration(self):
        client, state, _ = self.make_client()
        client.step()
        self.assertEqual(len(self.primary.registrations), 1)
        client2, state2, _ = self.make_client()
        self.assertEqual(state2.token, state.token)
        client2.step()
        self.assertEqual(len(self.primary.registrations), 1)
        self.assertEqual(len(self.primary.heartbeats), 1)

    def test_bad_enroll_token_backs_off(self):
        client, state, _ = self.make_client(enroll="wrong")
        d1 = client.step()
        d2 = client.step()
        self.assertIsNone(state.token)
        self.assertGreater(d2, d1 * 1.2)

    def test_primary_unreachable_backoff_and_recovery(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
        sock.close()
        client, state, _ = self.make_client(primary_url=f"http://127.0.0.1:{dead_port}",
                                            advertise="http://10.0.0.5:8700")
        delays = [client.step() for _ in range(4)]
        self.assertIsNone(state.token)
        self.assertGreater(delays[-1], delays[0])
        client.config = load_config({**_env_of(client.config), "HC_PRIMARY_URL": self.primary.url})
        client.step()
        self.assertIsNotNone(state.token)
        self.assertEqual(self.primary.registrations[-1]["base_url"], "http://10.0.0.5:8700")
        self.assertEqual(client._backoff, 1.0)

    def test_heartbeat_server_error_keeps_token(self):
        client, state, _ = self.make_client()
        client.step()
        token = state.token
        self.primary.fail_with = 500
        delay = client.step()
        self.assertEqual(state.token, token)
        self.assertLessEqual(delay, 0.05 * 1.2 + 1e-9)

    def test_revoked_node_backs_off_at_least_10_minutes(self):
        from hc_node_agent import primary as primary_mod

        client, state, _ = self.make_client()
        client.step()
        self.assertIsNotNone(state.token)
        # Admin revokes: heartbeats get 401, re-registration gets 403 "node revoked".
        self.primary.revoke_all()
        self.primary.revoked = True
        with self.assertLogs("hc_node_agent.primary", level="ERROR") as logs:
            delay = client.step()
        self.assertGreaterEqual(delay, primary_mod.REVOKED_BACKOFF)
        self.assertGreaterEqual(primary_mod.REVOKED_BACKOFF, 600)
        self.assertTrue(client.revoked)
        self.assertIsNone(state.token)
        self.assertTrue(any("revoked" in line for line in logs.output))
        # Every later attempt also waits >= 10 min (no exponential reset to 1 s).
        for _ in range(3):
            self.assertGreaterEqual(client.step(), 600)
        self.assertEqual(len(self.primary.registrations), 5)
        # Re-approved: the next attempt registers and heartbeats normally.
        self.primary.revoked = False
        self.assertEqual(client.step(), 0.05)
        self.assertFalse(client.revoked)
        self.assertIsNotNone(state.token)

    def test_state_file_for_other_name_is_ignored(self):
        path = os.path.join(self.tmp, "state", "state.json")
        st = NodeState(path, "other-node")
        st.set("id", "tok")
        loaded = NodeState(path, "hc-node1")
        loaded.load()
        self.assertIsNone(loaded.token)


def _env_of(config) -> dict:
    return {
        "HC_NODE_NAME": config.node_name,
        "HC_PRIMARY_URL": config.primary_url,
        "HC_NODE_ENROLL_TOKEN": config.enroll_token,
        "HC_NODE_DATA_DIR": config.data_dir,
        "HC_NODE_STATE_FILE": config.state_file,
        "HC_HEARTBEAT_SECONDS": str(config.heartbeat_seconds),
        **({"HC_NODE_ADVERTISE_URL": config.advertise_url} if config.advertise_url else {}),
    }



class EndToEndProcessTests(unittest.TestCase):
    """Runs ``python -m hc_node_agent`` as a real process against the fake primary."""

    def test_process_registers_serves_and_stops_on_sigterm(self):
        import signal
        import subprocess
        import sys
        import urllib.request

        tmp = tempfile.mkdtemp(prefix="hc-node-e2e-")
        primary = FakePrimary()
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()
        env_file = os.path.join(tmp, "agent.env")
        with open(env_file, "w") as fh:
            fh.write(f"HC_NODE_NAME=hc-e2e\nHC_PRIMARY_URL={primary.url}\nHC_NODE_ENROLL_TOKEN={ENROLL}\n"
                     f"HC_NODE_DATA_DIR={tmp}/data\nHC_NODE_STATE_FILE={tmp}/state/state.json\n"
                     f"HC_NODE_LISTEN=127.0.0.1:{port}\nHC_HEARTBEAT_SECONDS=0.2\nHC_NODE_RESERVE_BYTES=0\n")
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        env = {k: v for k, v in os.environ.items() if not k.startswith("HC_")}
        proc = subprocess.Popen([sys.executable, "-m", "hc_node_agent", "--env-file", env_file],
                                cwd=root, env=env, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.monotonic() + 10
            while not primary.heartbeats and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(primary.heartbeats, "agent never heartbeated")
            self.assertEqual(primary.registrations[0]["base_url"], f"http://127.0.0.1:{port}")
            token = primary.heartbeat_auth[0]
            req = urllib.request.Request(f"http://127.0.0.1:{port}/v1/capacity",
                                         headers={"Authorization": f"Bearer {token}"})
            with urllib.request.urlopen(req, timeout=5) as resp:
                self.assertEqual(json.load(resp)["blob_count"], 0)
            proc.send_signal(signal.SIGTERM)
            self.assertEqual(proc.wait(timeout=15), 0)
            stderr = proc.stderr.read()
            self.assertNotIn(token, stderr)
            self.assertNotIn(ENROLL, stderr)
            self.assertIn("stopped", stderr)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stderr.close()
            primary.close()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
