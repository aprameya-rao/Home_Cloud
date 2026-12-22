from __future__ import annotations

import os
import shutil
import stat
import tempfile
import unittest

import helpers  # noqa: F401  (sets sys.path)

from hc_node_agent.config import ConfigError, load_config, parse_env_file
from hc_node_agent.util import parse_size, write_json_atomic

BASE = {
    "HC_NODE_NAME": "hc-node1",
    "HC_PRIMARY_URL": "http://192.168.252.10/",
    "HC_NODE_ENROLL_TOKEN": "secret-enroll",
    "HC_NODE_DATA_DIR": "/srv/hc-node/data",
}


class SizeTests(unittest.TestCase):
    def test_parse_size(self):
        cases = {
            "0": 0, "1024": 1024, "1K": 1024, "1k": 1024, "256M": 256 << 20, "2G": 2 << 30,
            "1T": 1 << 40, "1.5G": int(1.5 * (1 << 30)), "10GiB": 10 << 30, "10GB": 10 << 30,
            " 5 M ": 5 << 20, "7B": 7,
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(parse_size(text), expected)

    def test_parse_size_invalid(self):
        for text in ("", "abc", "-1", "1P", "1.2.3G", "G"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_size(text)


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="hc-node-config-")

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_defaults(self):
        c = load_config(dict(BASE))
        self.assertEqual(c.primary_url, "http://192.168.252.10")
        self.assertEqual((c.listen_host, c.listen_port), ("0.0.0.0", 8700))
        self.assertEqual(c.reserve_bytes, 256 << 20)
        self.assertIsNone(c.quota_bytes)
        self.assertEqual(c.heartbeat_seconds, 10.0)
        self.assertEqual(c.state_file, os.path.expanduser("~/.local/state/homecloud-node/state.json"))
        self.assertIsNone(c.advertise_url)
        self.assertNotIn("secret-enroll", repr(c))

    def test_overrides(self):
        c = load_config({**BASE, "HC_NODE_LISTEN": "127.0.0.1:9000", "HC_NODE_QUOTA_BYTES": "50G",
                         "HC_NODE_RESERVE_BYTES": "1G", "HC_HEARTBEAT_SECONDS": "2.5",
                         "HC_NODE_ADVERTISE_URL": "http://127.0.0.1:9000/", "HC_LOG_LEVEL": "debug"})
        self.assertEqual((c.listen_host, c.listen_port), ("127.0.0.1", 9000))
        self.assertEqual(c.quota_bytes, 50 << 30)
        self.assertEqual(c.reserve_bytes, 1 << 30)
        self.assertEqual(c.heartbeat_seconds, 2.5)
        self.assertEqual(c.advertise_url, "http://127.0.0.1:9000")
        self.assertEqual(c.log_level, "DEBUG")

    def test_invalid(self):
        bad = [
            {"HC_NODE_NAME": "Bad_Name"},
            {"HC_NODE_NAME": "-lead"},
            {"HC_NODE_NAME": "a" * 64},
            {"HC_PRIMARY_URL": ""},
            {"HC_PRIMARY_URL": "ftp://x"},
            {"HC_NODE_ENROLL_TOKEN": ""},
            {"HC_NODE_ENROLL_TOKEN": "CHANGE_ME"},
            {"HC_NODE_DATA_DIR": ""},
            {"HC_NODE_LISTEN": "nope"},
            {"HC_NODE_LISTEN": "0.0.0.0:99999"},
            {"HC_NODE_QUOTA_BYTES": "lots"},
            {"HC_HEARTBEAT_SECONDS": "0"},
            {"HC_NODE_ADVERTISE_URL": "192.168.1.1:8700"},
            {"HC_NODE_STATE_FILE": "/srv/hc-node/data/state.json"},
            {"HC_NODE_MAX_CONNECTIONS": "0"},
            {"HC_NODE_MAX_CONNECTIONS": "many"},
        ]
        for override in bad:
            with self.subTest(override=override), self.assertRaises(ConfigError):
                load_config({**BASE, **override})

    def test_max_connections(self):
        self.assertEqual(load_config(dict(BASE)).max_connections, 32)
        self.assertEqual(load_config({**BASE, "HC_NODE_MAX_CONNECTIONS": "8"}).max_connections, 8)

    def test_termux_refuses_wildcard_listen(self):
        termux = {**BASE, "PREFIX": "/data/data/com.termux/files/usr"}
        for listen in (None, "0.0.0.0:8700", ":8700", "[::]:8700"):
            env = dict(termux) if listen is None else {**termux, "HC_NODE_LISTEN": listen}
            with self.subTest(listen=listen), self.assertRaises(ConfigError):
                load_config(env)
        c = load_config({**termux, "HC_NODE_LISTEN": "127.0.0.1:8700"})
        self.assertEqual(c.listen_host, "127.0.0.1")
        c = load_config({**BASE, "TERMUX_VERSION": "0.118", "HC_NODE_LISTEN": "192.168.42.129:8700"})
        self.assertEqual(c.listen_host, "192.168.42.129")

    def test_env_file(self):
        path = os.path.join(self.tmp, "agent.env")
        with open(path, "w") as fh:
            fh.write(
                "# comment\n\n"
                "HC_NODE_NAME=hc-node2\n"
                "export HC_PRIMARY_URL=\"http://10.0.0.1:8080\"\n"
                "HC_NODE_ENROLL_TOKEN='a=b#c'\n"
                "HC_NODE_DATA_DIR = /data/x\n"
                "HC_NODE_QUOTA_BYTES=1M\n"
            )
        parsed = parse_env_file(path)
        self.assertEqual(parsed["HC_NODE_ENROLL_TOKEN"], "a=b#c")
        self.assertEqual(parsed["HC_PRIMARY_URL"], "http://10.0.0.1:8080")
        self.assertEqual(parsed["HC_NODE_DATA_DIR"], "/data/x")

        c = load_config({"HC_NODE_QUOTA_BYTES": "2M"}, env_file=path)
        self.assertEqual(c.node_name, "hc-node2")
        self.assertEqual(c.quota_bytes, 2 << 20)  # environment wins over the file
        self.assertEqual(c.primary_url, "http://10.0.0.1:8080")

    def test_env_file_errors(self):
        path = os.path.join(self.tmp, "bad.env")
        with open(path, "w") as fh:
            fh.write("JUSTAWORD\n")
        with self.assertRaises(ConfigError):
            parse_env_file(path)
        with self.assertRaises(ConfigError):
            load_config({}, env_file=os.path.join(self.tmp, "missing.env"))

    def test_atomic_json_mode_0600(self):
        path = os.path.join(self.tmp, "sub", "state.json")
        old = os.umask(0)
        try:
            write_json_atomic(path, {"a": 1})
        finally:
            os.umask(old)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual([n for n in os.listdir(os.path.dirname(path)) if n != "state.json"], [])


if __name__ == "__main__":
    unittest.main()
