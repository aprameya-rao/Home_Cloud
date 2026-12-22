from __future__ import annotations

import os
import shutil
import socket
import threading
import time

from helpers import TOKEN, AgentTestCase, sha

from hc_node_agent import __version__
from hc_node_agent.store import BlobStore


class HealthAndAuthTests(AgentTestCase):
    def test_health_is_public(self):
        status, body = self.json_request("GET", "/v1/health", token=None)
        self.assertEqual(status, 200)
        self.assertEqual(body, {"status": "ok", "node_name": "test-node", "agent_version": __version__})

    def test_auth_required(self):
        data = b"hello"
        for method, path, body in [
            ("GET", "/v1/capacity", None),
            ("PUT", f"/v1/blobs/{sha(data)}", data),
            ("GET", f"/v1/blobs/{sha(data)}", None),
            ("HEAD", f"/v1/blobs/{sha(data)}", None),
            ("DELETE", f"/v1/blobs/{sha(data)}", None),
            ("POST", f"/v1/blobs/{sha(data)}/verify", None),
        ]:
            for token in (None, "wrong-token", TOKEN + "x", ""):
                with self.subTest(method=method, token=token):
                    status, headers, _ = self.request(method, path, body=body, token=token)
                    self.assertEqual(status, 401)
                    self.assertEqual(headers.get("WWW-Authenticate"), "Bearer")
        self.assertFalse(os.listdir(os.path.join(self.data_dir, "blobs")))

    def test_auth_fails_when_not_registered(self):
        self.state.clear_token()
        status, _ = self.json_request("GET", "/v1/capacity")
        self.assertEqual(status, 401)

    def test_non_ascii_token_rejected(self):
        c = self.conn()
        c.putrequest("GET", "/v1/capacity")
        c.putheader("Authorization", "Bearer t\xe9st".encode("latin-1"))
        c.endheaders()
        self.assertEqual(c.getresponse().status, 401)
        c.close()

    def test_bad_sha_rejected(self):
        bad = [
            "abc",
            "A" * 64,
            "g" * 64,
            "0" * 63,
            "0" * 65,
            "..%2F..%2Fetc%2Fpasswd",
            "../../etc/passwd",
            "..",
            "%2e%2e",
            "0" * 64 + "/../x",
            "",
        ]
        for value in bad:
            for method in ("GET", "HEAD", "PUT", "DELETE"):
                with self.subTest(value=value, method=method):
                    body = b"x" if method == "PUT" else None
                    status, _, _ = self.request(method, f"/v1/blobs/{value}", body=body)
                    self.assertEqual(status, 400)
            with self.subTest(value=value, method="verify"):
                status, _, _ = self.request("POST", f"/v1/blobs/{value}/verify")
                self.assertEqual(status, 400)

    def test_unknown_path_404(self):
        status, _ = self.json_request("GET", "/v2/whatever")
        self.assertEqual(status, 404)


class BlobTests(AgentTestCase):
    def test_put_get_head_delete_verify(self):
        data = os.urandom(3 * 1024 * 1024 + 17)
        digest = sha(data)
        status, body = self.put(data)
        self.assertEqual(status, 201)
        self.assertEqual(body, {"sha256": digest, "size": len(data)})
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        self.assertTrue(os.path.isfile(path))

        status, headers, _ = self.request("HEAD", f"/v1/blobs/{digest}")
        self.assertEqual(status, 200)
        self.assertEqual(int(headers["Content-Length"]), len(data))

        status, headers, got = self.request("GET", f"/v1/blobs/{digest}")
        self.assertEqual(status, 200)
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(got, data)

        status, body = self.json_request("POST", f"/v1/blobs/{digest}/verify")
        self.assertEqual((status, body), (200, {"sha256": digest, "ok": True, "size": len(data)}))

        status, cap = self.json_request("GET", "/v1/capacity")
        self.assertEqual(status, 200)
        self.assertEqual(cap["used_bytes"], len(data))
        self.assertEqual(cap["blob_count"], 1)
        self.assertIsNone(cap["quota_bytes"])
        self.assertGreater(cap["capacity_bytes"], 0)
        self.assertGreaterEqual(cap["capacity_bytes"], cap["free_bytes"])

        status, _, _ = self.request("DELETE", f"/v1/blobs/{digest}")
        self.assertEqual(status, 204)
        self.assertFalse(os.path.exists(path))
        for method in ("GET", "HEAD", "DELETE"):
            status, _, _ = self.request(method, f"/v1/blobs/{digest}")
            self.assertEqual(status, 404, method)
        status, _, _ = self.request("POST", f"/v1/blobs/{digest}/verify")
        self.assertEqual(status, 404)
        self.assertEqual(self.store.used_bytes, 0)
        self.assertEqual(self.store.blob_count, 0)

    def test_empty_blob(self):
        status, body = self.put(b"")
        self.assertEqual(status, 201)
        self.assertEqual(body["size"], 0)
        status, _, got = self.request("GET", f"/v1/blobs/{sha(b'')}")
        self.assertEqual((status, got), (200, b""))

    def test_idempotent_put(self):
        data = b"same content" * 1000
        self.assertEqual(self.put(data)[0], 201)
        self.assertEqual(self.put(data), (200, {"sha256": sha(data), "size": len(data)}))
        self.assertEqual(self.store.blob_count, 1)
        self.assertEqual(self.store.used_bytes, len(data))
        # Existing blob, but the body does not match the hash.
        status, _ = self.put(b"x" * len(data), digest=sha(data))
        self.assertEqual(status, 400)

    def test_keepalive_connection_reuse(self):
        data = b"keepalive"
        c = self.conn()
        for _ in range(3):
            c.request("PUT", f"/v1/blobs/{sha(data)}", body=data, headers={"Authorization": f"Bearer {TOKEN}"})
            r = c.getresponse()
            r.read()
            self.assertIn(r.status, (200, 201))
        c.request("GET", "/v1/health")
        self.assertEqual(c.getresponse().status, 200)
        c.close()

    def test_hash_mismatch_cleans_up(self):
        data = b"real data"
        status, body = self.put(data, digest=sha(b"other data"))
        self.assertEqual(status, 400)
        self.assertIn("detail", body)
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])
        self.assertEqual(self.store.blob_count, 0)
        self.assertEqual(self.store.reserved_bytes, 0)

    def test_missing_content_length_411(self):
        c = self.conn()
        c.putrequest("PUT", f"/v1/blobs/{sha(b'x')}")
        c.putheader("Authorization", f"Bearer {TOKEN}")
        c.endheaders()
        r = c.getresponse()
        self.assertEqual(r.status, 411)
        r.read()
        c.close()

    def test_chunked_rejected_411(self):
        c = self.conn()
        c.request("PUT", f"/v1/blobs/{sha(b'abc')}", body=iter([b"abc"]),
                  headers={"Authorization": f"Bearer {TOKEN}"}, encode_chunked=True)
        r = c.getresponse()
        self.assertEqual(r.status, 411)
        r.read()
        c.close()
        self.assertEqual(self.store.blob_count, 0)

    def test_client_disconnect_cleans_temp(self):
        data = os.urandom(1 << 20)
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(
            (f"PUT /v1/blobs/{sha(data)} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
             f"Content-Length: {len(data)}\r\n\r\n").encode() + data[:1000]
        )
        self._wait_for(lambda: self.store.reserved_bytes > 0)
        s.close()
        self._wait_for(lambda: self.store.reserved_bytes == 0)
        self._wait_for(lambda: os.listdir(os.path.join(self.data_dir, "tmp")) == [])
        self.assertEqual(self.store.blob_count, 0)
        # Server still healthy.
        self.assertEqual(self.json_request("GET", "/v1/health")[0], 200)

    def test_corrupted_blob_verify_false_and_repair(self):
        data = b"precious bytes" * 100
        digest = sha(data)
        self.put(data)
        path = os.path.join(self.data_dir, "blobs", digest[:2], digest[2:4], digest)
        with open(path, "r+b") as fh:
            fh.write(b"X")
        status, body = self.json_request("POST", f"/v1/blobs/{digest}/verify")
        self.assertEqual(status, 200)
        self.assertFalse(body["ok"])
        self.assertEqual(body["size"], len(data))
        # A truncated copy is replaced by a re-PUT with the correct content.
        with open(path, "r+b") as fh:
            fh.truncate(10)
        self.assertEqual(self.put(data)[0], 201)
        self.assertTrue(self.json_request("POST", f"/v1/blobs/{digest}/verify")[1]["ok"])
        self.assertEqual(self.store.blob_count, 1)

    def _wait_for(self, predicate, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail("condition not reached")


class QuotaTests(AgentTestCase):
    quota_bytes = 1000

    def test_quota_exceeded_507(self):
        self.assertEqual(self.put(b"a" * 600)[0], 201)
        status, body = self.put(b"b" * 500)
        self.assertEqual(status, 507)
        self.assertIn("quota", body["detail"])
        self.assertEqual(self.put(b"c" * 400)[0], 201)
        self.assertEqual(self.store.used_bytes, 1000)
        self.assertEqual(self.put(b"d")[0], 507)
        # Re-PUT of an existing blob needs no extra space.
        self.assertEqual(self.put(b"a" * 600)[0], 200)
        self.assertEqual(self.json_request("GET", "/v1/capacity")[1]["quota_bytes"], 1000)

    def test_inflight_reservation_counts(self):
        first = os.urandom(600)
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(
            (f"PUT /v1/blobs/{sha(first)} HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {TOKEN}\r\n"
             f"Content-Length: {len(first)}\r\n\r\n").encode() + first[:100]
        )
        deadline = time.monotonic() + 5
        while self.store.reserved_bytes == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(self.store.reserved_bytes, 600)
        self.assertEqual(self.put(os.urandom(500))[0], 507)  # 600 reserved + 500 > 1000
        s.sendall(first[100:])
        s.settimeout(5)
        response = s.recv(4096)
        s.close()
        self.assertTrue(response.startswith(b"HTTP/1.1 201"), response[:40])
        self.assertEqual(self.store.used_bytes, 600)
        self.assertEqual(self.store.reserved_bytes, 0)

    def test_concurrent_puts_respect_quota(self):
        blobs = [os.urandom(300) for _ in range(10)]
        results: list[int] = []
        lock = threading.Lock()
        barrier = threading.Barrier(len(blobs))

        def worker(data):
            barrier.wait()
            status, _ = self.put(data)
            with lock:
                results.append(status)

        threads = [threading.Thread(target=worker, args=(b,)) for b in blobs]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(results.count(201), self.store.blob_count)
        self.assertLessEqual(results.count(201), 3)
        self.assertGreaterEqual(results.count(201), 1)
        self.assertEqual(results.count(201) + results.count(507), len(blobs))
        self.assertLessEqual(self.store.used_bytes, 1000)
        self.assertEqual(self.store.reserved_bytes, 0)


class ReserveTests(AgentTestCase):
    def test_reserve_507(self):
        self.store.reserve_bytes = shutil.disk_usage(self.data_dir).free + (1 << 30)
        status, body = self.put(b"data")
        self.assertEqual(status, 507)
        self.assertIn("reserve", body["detail"])
        self.assertEqual(os.listdir(os.path.join(self.data_dir, "tmp")), [])


class RestartTests(AgentTestCase):
    def test_counters_after_restart_and_stale_tmp_cleanup(self):
        blobs = [b"one" * 10, b"two" * 20, b"three" * 30]
        for b in blobs:
            self.assertEqual(self.put(b)[0], 201)
        self.stop_server()
        stale = os.path.join(self.data_dir, "tmp", "deadbeef.part")
        with open(stale, "wb") as fh:
            fh.write(b"junk")
        with open(os.path.join(self.data_dir, "blobs", "README"), "w") as fh:
            fh.write("not a blob")
        self.start_server()
        self.assertFalse(os.path.exists(stale))
        self.assertEqual(self.store.blob_count, 3)
        self.assertEqual(self.store.used_bytes, sum(map(len, blobs)))
        cap = self.json_request("GET", "/v1/capacity")[1]
        self.assertEqual((cap["blob_count"], cap["used_bytes"]), (3, sum(map(len, blobs))))

    def test_second_agent_on_same_dir_refused(self):
        from hc_node_agent.store import DataDirLocked

        other = BlobStore(self.data_dir)
        with self.assertRaises(DataDirLocked):
            other.open()


class StoreUnitTests(AgentTestCase):
    def test_blob_path_rejects_bad_sha(self):
        from hc_node_agent.store import InvalidSha

        for bad in ("../x", "0" * 63, "Z" * 64):
            with self.assertRaises(InvalidSha):
                self.store.blob_path(bad)


if __name__ == "__main__":
    import unittest

    unittest.main()
