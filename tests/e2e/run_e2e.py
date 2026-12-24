#!/usr/bin/env python3
"""End-to-end test of a running HomeCloud deployment (Multipass rehearsal).

Runs on the Mac. Talks to the stack over HTTP through Caddy, and uses SSH
(infra/multipass/rendered/ssh_config) to stop/start a node agent and to delete
the Dell copy of one file (to prove node fallback).

Usage:
  HC_ADMIN_PASSWORD=... python3 tests/e2e/run_e2e.py [--base http://192.168.252.8]
If HC_ADMIN_PASSWORD is unset it is read from hc-primary:~/homecloud/deploy/.env.
Standard library only.
"""

from __future__ import annotations

import argparse
import hashlib
import http.cookiejar
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SSH_CFG = ROOT / "infra/multipass/rendered/ssh_config"
RESULTS: list[tuple[str, bool, str]] = []


def ssh(host: str, cmd: str) -> str:
    return subprocess.run(
        ["ssh", "-F", str(SSH_CFG), host, cmd], check=True, capture_output=True, text=True
    ).stdout.strip()


class Client:
    def __init__(self, base: str) -> None:
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def req(self, method: str, path: str, body: bytes | None = None, headers: dict | None = None,
            csrf: bool = True) -> tuple[int, dict, bytes]:
        h = dict(headers or {})
        if csrf and method not in ("GET", "HEAD"):
            h["X-HomeCloud"] = "1"
        r = urllib.request.Request(self.base + path, data=body, method=method, headers=h)
        try:
            with self.opener.open(r, timeout=60) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def json(self, method: str, path: str, obj=None, **kw):
        body = json.dumps(obj).encode() if obj is not None else None
        hdr = {"Content-Type": "application/json"} if obj is not None else {}
        st, _h, b = self.req(method, path, body, hdr, **kw)
        try:
            return st, json.loads(b) if b else None
        except json.JSONDecodeError:
            return st, b

    def upload(self, folder: str, name: str, data: bytes, mime: str = "application/octet-stream"):
        boundary = uuid.uuid4().hex
        parts = [
            f'--{boundary}\r\nContent-Disposition: form-data; name="folder"\r\n\r\n{folder}\r\n'.encode(),
            (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
             f"Content-Type: {mime}\r\n\r\n").encode() + data + b"\r\n",
            f"--{boundary}--\r\n".encode(),
        ]
        st, _h, b = self.req("POST", "/api/files", b"".join(parts),
                            {"Content-Type": f"multipart/form-data; boundary={boundary}"})
        return st, (json.loads(b) if b.startswith(b"{") else b)


def check(name: str, ok: bool, detail: str = "") -> bool:
    RESULTS.append((name, ok, detail))
    print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    return ok


def wait(pred, timeout: float, interval: float = 2.0):
    end = time.time() + timeout
    last = None
    while time.time() < end:
        last = pred()
        if last:
            return last
        time.sleep(interval)
    return last


def node_status(c: Client) -> dict[str, str]:
    st, j = c.json("GET", "/api/nodes")
    return {n["name"]: n["status"] for n in (j or {}).get("nodes", [])} if st == 200 else {}


def replica_states(c: Client, fid: str) -> dict[str, str]:
    st, j = c.json("GET", f"/api/files/{fid}")
    return {r["node_name"]: r["status"] for r in j.get("replicas", [])} if st == 200 else {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("HC_BASE_URL", "http://192.168.252.8"))
    args = ap.parse_args()
    pw = os.environ.get("HC_ADMIN_PASSWORD") or ssh(
        "hc-primary", "grep '^HC_ADMIN_PASSWORD=' ~/homecloud/deploy/.env | cut -d= -f2-")
    run = uuid.uuid4().hex[:8]
    folder = f"/e2e-{run}"
    c = Client(args.base)

    # --- system & auth
    st, j = c.json("GET", "/api/health")
    check("health ok", st == 200 and j.get("db") == "ok" and j.get("blobstore") == "ok", str(j))
    st, _ = c.json("GET", "/api/files")
    check("files require login (401)", st == 401, str(st))
    st, _ = c.json("POST", "/api/auth/login", {"username": "admin", "password": "wrong-password-x"})
    check("bad password rejected (401)", st == 401, str(st))
    st, _ = c.json("POST", "/api/auth/login", {"username": "admin", "password": pw}, csrf=False)
    check("login without CSRF header refused (403)", st == 403, str(st))
    st, j = c.json("POST", "/api/auth/login", {"username": "admin", "password": pw})
    if not check("login ok", st == 200 and j.get("is_admin") is True, str(st)):
        return report()
    st, h, b = c.req("GET", "/")
    check("dashboard served by Caddy", st == 200 and b"<html" in b.lower(), str(st))

    # --- nodes
    ns = wait(lambda: (s := node_status(c)) and all(s.get(n) == "online" for n in ("hc-node1", "hc-node2")) and s, 90)
    check("both nodes registered and online", bool(ns), str(node_status(c)))

    # --- upload + replication
    data = os.urandom(3 * 1024 * 1024 + 17)
    sha = hashlib.sha256(data).hexdigest()
    st, f = c.upload(folder, "random.bin", data)
    if not check("upload 3 MiB (201)", st == 201 and isinstance(f, dict) and f.get("sha256") == sha, str(st)):
        return report()
    fid = f["id"]
    rs = wait(lambda: (r := replica_states(c, fid)) and "stored" in r.values() and r, 60)
    check("replicated to a node (stored)", bool(rs), str(replica_states(c, fid)))
    st, h, b = c.req("GET", f"/api/files/{fid}/content")
    check("download matches sha256", st == 200 and hashlib.sha256(b).hexdigest() == sha, str(st))
    st, j = c.upload(folder, "random.bin", b"dup")
    check("duplicate name -> 409", st == 409, str(st))

    # --- listing / search / rename / move
    st, j = c.json("GET", "/api/files?folder=" + urllib.parse.quote(folder))
    check("folder listing contains file", st == 200 and any(x["id"] == fid for x in j["files"]), str(st))
    st, j = c.json("GET", "/api/files?folder=/")
    check("root lists e2e folder", st == 200 and folder.strip("/") in j["folders"], str(j)[:200])
    st, j = c.json("GET", "/api/search?q=RANDOM")
    check("search is case-insensitive", st == 200 and any(x["id"] == fid for x in j["files"]), str(st))
    st, j = c.json("PATCH", f"/api/files/{fid}", {"name": "renamed.bin", "folder": folder + "/sub"})
    check("rename + move", st == 200 and j["name"] == "renamed.bin" and j["folder"] == folder + "/sub", str(st))
    st, j = c.json("PATCH", f"/api/files/{fid}", {"folder": folder + "/../etc"})
    check("move with .. rejected (400)", st == 400, str(st))

    # --- XSS hardening
    st, hf = c.upload(folder, "page.html", b"<script>alert(1)</script>", "text/html")
    st2, h, b = c.req("GET", f"/api/files/{hf['id']}/content?inline=1")
    cd = h.get("Content-Disposition", "")
    check("html never served inline", st == 201 and st2 == 200 and cd.startswith("attachment"), cd)
    check("sandbox CSP + nosniff on content", "sandbox" in h.get("Content-Security-Policy", "")
          and h.get("X-Content-Type-Options") == "nosniff", str(h)[:200])

    # --- node offline -> still available, replicate to the other node
    ssh("hc-node1", "sudo systemctl stop hc-node-agent")
    off = wait(lambda: node_status(c).get("hc-node1") == "offline", 75)
    check("stopped node marked offline", bool(off), str(node_status(c)))
    st, h, b = c.req("GET", f"/api/files/{fid}/content")
    check("file still downloadable with a node offline", st == 200 and hashlib.sha256(b).hexdigest() == sha, str(st))
    st, f2 = c.upload(folder, "while-offline.txt", b"uploaded while node1 offline\n", "text/plain")
    rs2 = wait(lambda: (r := replica_states(c, f2["id"])) and r.get("hc-node2") == "stored" and r, 60)
    check("new upload replicated to the online node", bool(rs2), str(replica_states(c, f2["id"])))
    ssh("hc-node1", "sudo systemctl start hc-node-agent")
    on = wait(lambda: node_status(c).get("hc-node1") == "online", 60)
    check("node back online after restart", bool(on), str(node_status(c)))

    # --- Dell copy lost -> fallback to node replica
    st, j = c.json("GET", f"/api/files/{fid}")
    stored_nodes = [r["node_name"] for r in j["replicas"] if r["status"] == "stored"]
    ssh("hc-primary", "cd ~/homecloud && docker compose -f deploy/compose.yaml --env-file deploy/.env exec -T backend "
        f"python -c \"import httpx;print(httpx.delete('http://seaweedfs:8888/homecloud/files/{fid}').status_code)\"")
    st, h, b = c.req("GET", f"/api/files/{fid}/content")
    check("Dell copy deleted -> served from node replica",
          bool(stored_nodes) and st == 200 and hashlib.sha256(b).hexdigest() == sha, f"{st} {stored_nodes}")

    # --- HDD (read-only existing data)
    st, j = c.json("GET", "/api/hdd?path=/")
    names = [e["name"] for e in (j or {}).get("entries", [])] if st == 200 else []
    check("HDD root listing (dirs first, hidden omitted)",
          st == 200 and names[:3] == ["Documents", "Music", "Photos"] and ".hidden-system" not in names, str(names))
    st, h, b = c.req("GET", "/api/hdd/content?path=" + urllib.parse.quote("/Documents/notes.txt"))
    check("HDD file download", st == 200 and b.startswith(b"Quarterly notes"), str(st))
    st, j = c.json("GET", "/api/hdd?path=" + urllib.parse.quote("/Documents/escape-link"))
    check("HDD symlink escape refused (403)", st == 403, str(st))
    st, j = c.json("GET", "/api/hdd/content?path=" + urllib.parse.quote("/../../etc/passwd"))
    check("HDD traversal refused (400/403)", st in (400, 403), str(st))
    st, j = c.json("GET", "/api/hdd?path=/.hidden-system")
    check("HDD hidden path not exposed (404)", st == 404, str(st))
    out = ssh("hc-primary", "cd ~/homecloud && docker compose -f deploy/compose.yaml --env-file deploy/.env exec -T backend "
              "sh -c 'touch /hdd/should-fail 2>&1 || echo READONLY'")
    check("HDD mounted read-only in backend", "READONLY" in out or "Read-only" in out, out)

    # --- trash / restore / purge
    st, _ = c.json("DELETE", f"/api/files/{f2['id']}")
    check("delete -> trash (204)", st == 204, str(st))
    st, j = c.json("GET", "/api/trash")
    check("file in trash", st == 200 and any(x["id"] == f2["id"] for x in j["files"]), str(st))
    st, j = c.json("POST", f"/api/trash/{f2['id']}/restore")
    check("restore from trash", st == 200 and j["deleted_at"] is None, str(st))
    for x in (f2["id"], hf["id"]):
        c.json("DELETE", f"/api/files/{x}")
        st, _ = c.json("DELETE", f"/api/trash/{x}")
        check(f"purge {x[:8]} (204)", st == 204, str(st))
    st, _ = c.json("GET", f"/api/files/{f2['id']}")
    check("purged file gone (404)", st == 404, str(st))

    # --- v1.1 hardening (review fixes)
    data2 = os.urandom(100_000)
    st, f3 = c.upload(folder, "range.bin", data2)
    st2, h, b = c.req("GET", f"/api/files/{f3['id']}/content", headers={"Range": "bytes=10-19"})
    check("Range request -> 206 with exact bytes", st2 == 206 and b == data2[10:20]
          and h.get("Content-Range", "").startswith("bytes 10-19/"), f"{st2} {h.get('Content-Range')}")
    anon = Client(args.base)
    st, _, _ = anon.req("POST", "/api/files", b"x" * 1024,
                        {"Content-Type": "multipart/form-data; boundary=zz", "X-HomeCloud": "1"})
    check("anonymous upload refused before buffering (401)", st == 401, str(st))
    st, _, _ = anon.req("POST", "/api/auth/login", b"{" + b" " * (3 * 1024 * 1024) + b"}",
                        {"Content-Type": "application/json", "X-HomeCloud": "1"})
    check("oversized JSON body refused (413)", st == 413, str(st))
    st, _, _ = anon.req("GET", "/api/docs")
    check("API docs disabled (404)", st == 404, str(st))
    st, h, _ = anon.req("GET", "/login")
    check("dashboard CSP header", "frame-ancestors" in h.get("Content-Security-Policy", ""), str(h)[:150])
    enroll = ssh("hc-primary", "grep '^HC_NODE_ENROLL_TOKEN=' ~/homecloud/deploy/.env | cut -d= -f2-")
    stats = {"capacity_bytes": 10**9, "used_bytes": 0, "free_bytes": 10**9, "quota_bytes": None, "blob_count": 0}
    for bad in ("http://seaweedfs:8888", "http://127.0.0.1:8700", "http://192.168.252.250:8700/x#",
                "http://192.168.252.250:8700/?a=1", "http://10.9.9.9:8700"):
        st, _ = anon.json("POST", "/api/node-agent/register", {"name": "e2e-ssrf", "enroll_token": enroll,
                          "base_url": bad, "agent_version": "e2e", **stats}, csrf=False)
        check(f"node base_url rejected: {bad}", st in (400, 422), str(st))
    # One fixed test node (left revoked after each run) so repeated runs don't pile up entries.
    fake = {"name": "e2e-fake", "enroll_token": enroll, "base_url": "http://192.168.252.250:8700",
            "agent_version": "e2e", **stats}
    st, j = c.json("GET", "/api/nodes")
    prev = next((n for n in j["nodes"] if n["name"] == "e2e-fake"), None) if st == 200 else None
    if prev and prev.get("revoked_at"):
        c.json("POST", f"/api/nodes/{prev['id']}/approve")
    st, j = anon.json("POST", "/api/node-agent/register", fake, csrf=False)
    fake_id = j.get("node_id") if st == 200 else None
    check("fake node registers", bool(fake_id), str(st))
    st, _ = c.json("DELETE", f"/api/nodes/{fake_id}")
    st2, _ = anon.json("POST", "/api/node-agent/register", fake, csrf=False)
    check("revoked node cannot re-register (403)", st == 204 and st2 == 403, f"{st} {st2}")
    st, j = c.json("POST", f"/api/nodes/{fake_id}/approve")
    st2, _ = anon.json("POST", "/api/node-agent/register", fake, csrf=False)
    check("approved node can register again", st == 200 and st2 == 200, f"{st} {st2}")
    c.json("DELETE", f"/api/nodes/{fake_id}")
    out = ssh("hc-primary", "cd ~/homecloud && docker compose -f deploy/compose.yaml --env-file deploy/.env exec -T worker "
              "sh -c 'printenv HC_ADMIN_PASSWORD >/dev/null && echo LEAK || echo CLEAN; ls /hdd 2>/dev/null && echo HDD || echo NOHDD'")
    check("worker has no admin password and no HDD mount", "CLEAN" in out and "NOHDD" in out, out)
    c.json("DELETE", f"/api/files/{f3['id']}")
    c.json("DELETE", f"/api/trash/{f3['id']}")

    # --- overview & cleanup
    st, j = c.json("GET", "/api/overview")
    check("overview reports 2 nodes online", st == 200 and j["nodes"]["online"] == 2, str(j and j.get("nodes")))
    c.json("DELETE", f"/api/files/{fid}")
    c.json("DELETE", f"/api/trash/{fid}")
    st, _ = c.json("POST", "/api/auth/logout")
    st2, _ = c.json("GET", "/api/auth/me")
    check("logout ends session", st == 204 and st2 == 401, f"{st} {st2}")
    return report()


def report() -> int:
    failed = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(failed)}/{len(RESULTS)} checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
