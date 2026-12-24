#!/usr/bin/env python3
"""Safe smoke test for a real deployment (the Dell). Standard library only.

    python3 tests/e2e/smoke_prod.py --base http://<dell-ip>      # asks for the admin password

What it does: health, login, lists the nodes, uploads ONE small test file into
/homecloud-smoke-test, waits until a node holds a verified copy, downloads it and compares
the SHA-256, then deletes and purges the test file. It only *lists* the HDD's top folder
(read-only); it never stops services or touches anything else.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import os
import sys
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from run_e2e import Client, check, node_status, replica_states, report, wait


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--base", required=True, help="e.g. http://192.168.1.50")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--no-upload", action="store_true", help="read-only checks only")
    ap.add_argument("--replica-timeout", type=float, default=180, help="seconds to wait for a node copy")
    args = ap.parse_args()
    pw = os.environ.get("HC_ADMIN_PASSWORD") or getpass.getpass(f"Password for {args.user}: ")
    c = Client(args.base)

    st, j = c.json("GET", "/api/health")
    check("health ok (database + storage)", st == 200 and j.get("db") == "ok" and j.get("blobstore") == "ok", str(j))
    st, j = c.json("POST", "/api/auth/login", {"username": args.user, "password": pw})
    if not check("login", st == 200, str(st)):
        return report()

    nodes = node_status(c)
    online = sorted(n for n, s in nodes.items() if s == "online")
    print(f"     nodes: {nodes or 'none registered'}")
    if args.no_upload:
        print(f"     {'OK  ' if online else 'NOTE'} storage nodes online: {online or 'none yet (fine before phones are connected)'}")
    else:
        check("at least one storage node online", bool(online), str(nodes))

    st, j = c.json("GET", "/api/hdd?path=/")
    if st == 200:
        names = [e["name"] for e in j.get("entries", [])][:10]
        check("HDD readable (top folder listed)", True, "")
        print(f"     HDD top entries: {names}")
    else:
        check("HDD readable (top folder listed)", False, f"{st} {j}")

    if not args.no_upload and online:
        data = os.urandom(256 * 1024)
        name = f"smoke-{uuid.uuid4().hex[:8]}.bin"
        st, f = c.upload("/homecloud-smoke-test", name, data)
        if check("upload test file", st == 201, str(st)):
            fid = f["id"]
            try:
                rs = wait(lambda: (r := replica_states(c, fid)) and "stored" in r.values() and r, args.replica_timeout)
                check("verified copy stored on a node", bool(rs), str(replica_states(c, fid)))
                st, _, body = c.req("GET", f"/api/files/{fid}/content")
                check("download matches (SHA-256)",
                      st == 200 and hashlib.sha256(body).digest() == hashlib.sha256(data).digest(), str(st))
            finally:  # always remove the test file, even after a network error
                st1, _ = c.json("DELETE", f"/api/files/{fid}")
                st2, _ = c.json("DELETE", f"/api/trash/{fid}")
                check("test file deleted and purged", st1 == 204 and st2 == 204, f"{st1} {st2}")
    c.json("POST", "/api/auth/logout")
    return report()


if __name__ == "__main__":
    sys.exit(main())
