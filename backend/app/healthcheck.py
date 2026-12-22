"""Container healthcheck: ``python -m app.healthcheck`` exits 0 when the API answers."""

from __future__ import annotations

import json
import sys
import urllib.request


def main() -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8000/api/health", timeout=3) as r:  # noqa: S310
            body = json.load(r)
    except Exception:
        return 1
    return 0 if body.get("status") == "ok" and body.get("db") == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
