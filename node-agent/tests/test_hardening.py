"""Tests for the v1.1 review fixes: re-PUT repair (contract 5.6), exact space accounting,
data-dir marker, fan-out directory fsync, connection cap and phase deadlines."""

from __future__ import annotations

import os
import shutil
import socket
import tempfile
import time
import unittest
from unittest import mock

from helpers import TOKEN, AgentTestCase, sha

from hc_node_agent import __main__ as agent_main
from hc_node_agent import server as server_mod
from hc_node_agent import store as store_mod
from hc_node_agent.store import MARKER_NAME, BlobStore, DataDirNotOurs


def wait_for(predicate, timeout=5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return False


class RePutTests(AgentTestCase):
    """Contract 5.6: a PUT of an existing blob re-hashes the on-disk copy."""

    def blob_file(self, digest: str) -> str:
        return os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)

    def corrupt_in_place(self, digest: str) -> None:
        with open(self.blob_file(digest), "r+b") as fh:
            fh.write(b"X")  # same size, different content (bit rot)

    def test_reput_repairs_same_size_corrupt_blob(self):
        data = b"precious bytes" * 100
        digest = sha(data)
        self.assertEqual(self.put(data)[0], 201)
        self.corrupt_in_place(digest)
        self.assertFalse(self.json_request("POST", f"/v1/blobs/{digest}/verify")[1]["ok"])
        self.assertEqual(self.put(data), (201, {"sha256": digest, "size": len(data)}))
        self.assertTrue(self.json_request("POST", f"/v1/blobs/{digest}/verify")[1]["ok"])
        with open(self.blob_file(digest), "rb") as fh:
            self.assertEqual(fh.read(), data)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (1, len(data)))
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])
        # Intact now: a further PUT is a no-op 200.
        self.assertEqual(self.put(data)[0], 200)

    def test_reput_of_corrupt_blob_with_bad_body_keeps_it_and_400(self):
        data = b"abc" * 500
        digest = sha(data)
        self.put(data)
        self.corrupt_in_place(digest)
        self.assertEqual(self.put(b"z" * len(data), digest=digest)[0], 400)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (1, len(data)))
        self.assertEqual(os.path.getsize(self.blob_file(digest)), len(data))

    def test_reput_intact_blob_does_not_rewrite_it(self):
        data = b"intact" * 100
        digest = sha(data)
        self.put(data)
        before = os.stat(self.blob_file(digest)).st_ino
        self.assertEqual(self.put(data)[0], 200)
        self.assertEqual(os.stat(self.blob_file(digest)).st_ino, before)


class SlowRehashRePutTests(AgentTestCase):
    """The body is read before the stored copy is re-hashed: a slow on-disk hash must not
    stall the client's upload (short write timeout) nor trip the transfer deadline."""

    HASH_DELAY = 2.0

    def slow_put(self, data: bytes) -> tuple[int, bytes]:
        real_is_intact = self.store.is_intact

        def slow_is_intact(*args, **kwargs):
            time.sleep(self.HASH_DELAY)
            return real_is_intact(*args, **kwargs)

        s = socket.create_connection(("127.0.0.1", self.port))
        self.addCleanup(s.close)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 64 << 10)
        # Deadline ~1 s for the transfer: shorter than the on-disk hash takes.
        with mock.patch.object(self.store, "is_intact", side_effect=slow_is_intact), \
                mock.patch.object(server_mod, "TRANSFER_GRACE", 1.0), \
                mock.patch.object(server_mod, "MIN_TRANSFER_RATE", 1 << 40):
            s.settimeout(0.5)  # write timeout: far below the on-disk hash time
            s.sendall((f"PUT /v1/blobs/{sha(data)} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
                       f"Content-Length: {len(data)}\r\n\r\n").encode() + data)
            s.settimeout(10)  # read timeout: long
            response = b""
            while b"\r\n\r\n" not in response:
                chunk = s.recv(4096)
                if not chunk:
                    break
                response += chunk
        self.assertTrue(response.startswith(b"HTTP/1.1 "), response[:40])
        return int(response[9:12]), response

    def test_intact_reput_with_slow_rehash(self):
        data = os.urandom(16 << 20)  # far more than the socket buffers hold
        self.assertEqual(self.put(data)[0], 201)
        status, _ = self.slow_put(data)
        self.assertEqual(status, 200)
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])
        self.assertEqual(self.store.reserved_bytes, 0)

    def test_damaged_reput_with_slow_rehash_repairs(self):
        data = os.urandom(16 << 20)
        digest = sha(data)
        self.assertEqual(self.put(data)[0], 201)
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        with open(path, "r+b") as fh:
            fh.write(bytes([data[0] ^ 1]))
        status, _ = self.slow_put(data)
        self.assertEqual(status, 201)
        self.assertTrue(self.store.is_intact(digest, len(data)))
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (1, len(data)))
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])


class FullQuotaRepairTests(AgentTestCase):
    quota_bytes = 1000

    def test_repair_allowed_when_quota_is_full(self):
        data = os.urandom(1000)
        digest = sha(data)
        self.assertEqual(self.put(data)[0], 201)
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        with open(path, "r+b") as fh:
            fh.write(bytes([data[0] ^ 1]))
        self.assertEqual(self.put(data)[0], 201)  # net growth 0: fits the quota
        self.assertEqual(self.store.used_bytes, 1000)
        self.assertEqual(self.store.reserved_bytes, 0)

    def test_no_free_space_intact_reput_200_damaged_507(self):
        data = os.urandom(1000)
        digest = sha(data)
        self.assertEqual(self.put(data)[0], 201)
        self.store.reserve_bytes = 1 << 62  # no room for a temp copy
        self.assertEqual(self.put(data)[0], 200)  # intact: body verified without storing
        self.assertEqual(self.put(os.urandom(1000), digest=digest)[0], 400)
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        with open(path, "r+b") as fh:
            fh.write(bytes([data[0] ^ 1]))
        self.assertEqual(self.put(data)[0], 507)  # damaged, but nowhere to put the repair
        self.assertEqual(self.store.reserved_bytes, 0)
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])


class AccountingTests(AgentTestCase):
    def test_replace_uses_accounted_previous_size(self):
        data = b"0123456789" * 100
        digest = sha(data)
        self.put(data)
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        with open(path, "r+b") as fh:
            fh.truncate(10)  # changed behind the agent's back after it was counted
        self.assertEqual(self.put(data)[0], 201)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (1, len(data)))
        with open(path, "r+b") as fh:
            fh.truncate(3)
        self.assertEqual(self.json_request("DELETE", f"/v1/blobs/{digest}")[0], 204)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (0, 0))

    def test_blob_removed_externally_is_recounted_on_put(self):
        data = b"gone" * 50
        digest = sha(data)
        self.put(data)
        os.unlink(os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest))
        self.assertEqual(self.put(data)[0], 201)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (1, len(data)))
        self.assertEqual(self.json_request("DELETE", f"/v1/blobs/{digest}")[0], 204)
        self.assertEqual((self.store.blob_count, self.store.used_bytes), (0, 0))


class FanoutFsyncTests(AgentTestCase):
    def test_new_fanout_dirs_fsync_their_parents(self):
        data = b"fan-out"
        digest = sha(data)
        synced: list[str] = []
        real = store_mod.fsync_dir
        with mock.patch.object(store_mod, "fsync_dir", side_effect=lambda p: (synced.append(p), real(p))):
            self.assertEqual(self.put(data)[0], 201)
        blobs = os.path.join(self.data_dir, "blobs")
        first, second = os.path.join(blobs, digest[:2]), os.path.join(blobs, digest[:2], digest[2:4])
        self.assertIn(blobs, synced)  # parent of the new blobs/ab
        self.assertIn(first, synced)  # parent of the new blobs/ab/cd
        self.assertIn(second, synced)  # the rename itself
        # A blob sharing blobs/ab/: only the new blobs/ab/ef needs its parent synced.
        data2 = next(d for d in (b"fan-out-%d" % i for i in range(100_000))
                     if sha(d)[:2] == digest[:2] and sha(d)[2:4] != digest[2:4])
        synced.clear()
        with mock.patch.object(store_mod, "fsync_dir", side_effect=lambda p: (synced.append(p), real(p))):
            self.assertEqual(self.put(data2)[0], 201)
        self.assertNotIn(blobs, synced)
        self.assertIn(first, synced)


class MarkerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp(prefix="hc-node-marker-")
        self.data = os.path.join(self.tmp, "data")

    def tearDown(self) -> None:
        shutil.rmtree(self.tmp, ignore_errors=True)

    def open_store(self) -> BlobStore:
        store = BlobStore(self.data)
        store.open()
        self.addCleanup(store.close)
        return store

    def test_new_dir_gets_marker(self):
        self.open_store()
        self.assertTrue(os.path.isfile(os.path.join(self.data, MARKER_NAME)))

    def test_empty_existing_dir_gets_marker(self):
        os.makedirs(os.path.join(self.data, "lost+found"))
        self.open_store()
        self.assertTrue(os.path.isfile(os.path.join(self.data, MARKER_NAME)))

    def test_foreign_dir_refused_and_tmp_untouched(self):
        os.makedirs(os.path.join(self.data, "tmp"))
        precious = os.path.join(self.data, "tmp", "someone-elses-file")
        with open(precious, "w") as fh:
            fh.write("keep me")
        with self.assertRaises(DataDirNotOurs):
            BlobStore(self.data).open()
        self.assertTrue(os.path.exists(precious))
        self.assertFalse(os.path.exists(os.path.join(self.data, MARKER_NAME)))
        self.assertFalse(os.path.exists(os.path.join(self.data, "blobs")))
        self.assertFalse(os.path.exists(os.path.join(self.data, ".lock")))

    def test_legacy_layout_without_marker_is_adopted(self):
        data = b"legacy"
        digest = sha(data)
        blob_dir = os.path.join(self.data, "blobs", digest[:2], digest[2:4])
        os.makedirs(blob_dir)
        with open(os.path.join(blob_dir, digest), "wb") as fh:
            fh.write(data)
        os.makedirs(os.path.join(self.data, "tmp"))
        stale = os.path.join(self.data, "tmp", "x.part")
        with open(stale, "wb") as fh:
            fh.write(b"junk")
        store = self.open_store()
        self.assertTrue(os.path.isfile(os.path.join(self.data, MARKER_NAME)))
        self.assertFalse(os.path.exists(stale))
        self.assertEqual((store.blob_count, store.used_bytes), (1, len(data)))

    def test_main_exits_2_on_foreign_dir(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, "notes.txt"), "w") as fh:
            fh.write("not ours")
        env_file = os.path.join(self.tmp, "agent.env")
        with open(env_file, "w") as fh:
            fh.write(f"HC_NODE_NAME=hc-x\nHC_PRIMARY_URL=http://127.0.0.1:9\nHC_NODE_ENROLL_TOKEN=e\n"
                     f"HC_NODE_DATA_DIR={self.data}\nHC_NODE_STATE_FILE={self.tmp}/state/state.json\n")
        clean_env = {k: v for k, v in os.environ.items() if not k.startswith("HC_")}
        with mock.patch.dict(os.environ, clean_env, clear=True), \
                mock.patch.object(agent_main, "setup_logging"):
            self.assertEqual(agent_main.main(["--env-file", env_file]), 2)


class ConnectionLimitTests(AgentTestCase):
    def start_server(self) -> None:
        self.store = BlobStore(self.data_dir)
        self.store.open()
        self.server = server_mod.make_server("127.0.0.1", 0, self.store, self.state, "test-node",
                                             max_connections=2)
        self.server.slot_wait = 0.2
        self.server.header_timeout = 0.5
        self.port = self.server.server_address[1]
        import threading

        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05},
                                       daemon=True)
        self.thread.start()

    def idle_socket(self) -> socket.socket:
        s = socket.create_connection(("127.0.0.1", self.port))
        s.settimeout(5)
        self.addCleanup(s.close)
        return s

    def test_connections_beyond_cap_get_503(self):
        self.server.header_timeout = 30  # keep the idle connections open for this test
        a, b = self.idle_socket(), self.idle_socket()
        time.sleep(0.2)  # both accepted and holding a slot
        c = self.idle_socket()
        c.sendall(b"GET /v1/health HTTP/1.1\r\nHost: x\r\n\r\n")
        response = c.recv(4096)
        self.assertTrue(response.startswith(b"HTTP/1.1 503"), response[:40])
        self.assertIn(b"Retry-After", response)
        self.assertGreaterEqual(self.server.rejected_connections, 1)
        a.close()
        b.close()
        self.assertTrue(wait_for(lambda: self.json_request("GET", "/v1/health")[0] == 200))

    def test_idle_and_slow_header_connections_are_dropped(self):
        s = self.idle_socket()
        s.sendall(b"GET /v1/health HTTP/1.1\r\nHost: x\r\n")  # headers never finished
        start = time.monotonic()
        self.assertEqual(s.recv(4096), b"")  # closed by the server
        self.assertLess(time.monotonic() - start, 4)
        # Keep-alive connection that goes idle after a request is closed too.
        k = self.idle_socket()
        k.sendall(b"GET /v1/health HTTP/1.1\r\nHost: x\r\n\r\n")
        self.assertTrue(k.recv(4096).startswith(b"HTTP/1.1 200"))
        self.assertTrue(wait_for(lambda: k.recv(4096) == b"", timeout=4))
        # Slots were released.
        self.assertEqual(self.json_request("GET", "/v1/health")[0], 200)

    def test_slow_body_is_dropped_and_cleaned_up(self):
        data = os.urandom(10_000)
        s = self.idle_socket()
        with mock.patch.object(server_mod, "TRANSFER_GRACE", 0.3):
            s.sendall((f"PUT /v1/blobs/{sha(data)} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
                       f"Content-Length: {len(data)}\r\n\r\n").encode() + data[:10])
            self.assertTrue(wait_for(lambda: self.store.reserved_bytes > 0))
            self.assertTrue(wait_for(lambda: self.store.reserved_bytes == 0, timeout=4))
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])
        self.assertEqual(self.store.blob_count, 0)


if __name__ == "__main__":
    unittest.main()
