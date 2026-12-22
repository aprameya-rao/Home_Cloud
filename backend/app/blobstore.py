"""Primary-copy storage (the Dell copy) behind a small interface.

* :class:`SeaweedFilerBlobStore` -- SeaweedFS filer over HTTP (production).
* :class:`LocalDirBlobStore` -- a local directory (tests / development).
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import tempfile
from collections.abc import Iterator
from typing import BinaryIO, Protocol

import httpx

log = logging.getLogger(__name__)

CHUNK = 1024 * 1024
_KEY_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class BlobStoreError(Exception):
    """The store is unreachable or returned an unexpected response."""


class BlobNotFound(BlobStoreError):
    """The key does not exist."""


def _check_key(key: str) -> str:
    # Keys are file UUIDs; anything else is a programming error (and a traversal guard).
    if not _KEY_RE.fullmatch(key):
        raise ValueError(f"invalid blob key {key!r}")
    return key


class BlobReader(Protocol):
    size: int | None

    def iter_chunks(self) -> Iterator[bytes]: ...

    def close(self) -> None: ...


class BlobStore(Protocol):
    def put(self, key: str, fileobj: BinaryIO, size: int) -> None: ...

    def open(self, key: str, start: int | None = None, end: int | None = None) -> BlobReader:
        """Stream the object, or bytes ``start..end`` (inclusive) when both are given."""
        ...

    def delete(self, key: str) -> None:
        """Delete ``key``; deleting a missing key is not an error."""

    def health(self) -> bool: ...


# --------------------------------------------------------------------------- local directory


class _FileReader:
    def __init__(self, fh: BinaryIO, size: int) -> None:
        self._fh = fh
        self.size: int | None = size

    def iter_chunks(self) -> Iterator[bytes]:
        remaining = self.size or 0
        try:
            while remaining > 0 and (chunk := self._fh.read(min(CHUNK, remaining))):
                remaining -= len(chunk)
                yield chunk
        finally:
            self.close()

    def close(self) -> None:
        self._fh.close()


class LocalDirBlobStore:
    def __init__(self, root: str) -> None:
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _path(self, key: str) -> str:
        return os.path.join(self.root, _check_key(key))

    def put(self, key: str, fileobj: BinaryIO, size: int) -> None:
        path = self._path(key)
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as out:
                while chunk := fileobj.read(CHUNK):
                    out.write(chunk)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def open(self, key: str, start: int | None = None, end: int | None = None) -> BlobReader:
        path = self._path(key)
        try:
            fh = open(path, "rb")  # noqa: SIM115 - closed by the reader
        except FileNotFoundError as e:
            raise BlobNotFound(key) from e
        except OSError as e:
            raise BlobStoreError(str(e)) from e
        total = os.fstat(fh.fileno()).st_size
        if start is None or end is None:
            return _FileReader(fh, total)
        fh.seek(start)
        return _FileReader(fh, max(0, min(end, total - 1) - start + 1))

    def delete(self, key: str) -> None:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(self._path(key))

    def health(self) -> bool:
        return os.path.isdir(self.root) and os.access(self.root, os.W_OK)


# --------------------------------------------------------------------------- SeaweedFS filer


class _HttpReader:
    """Streams a filer response; ``skip``/``limit`` emulate a range if the filer ignored it."""

    def __init__(self, response: httpx.Response, skip: int = 0,
                 limit: int | None = None) -> None:
        self._resp = response
        self._skip = skip
        self._limit = limit
        cl = response.headers.get("content-length")
        self.size: int | None = limit if limit is not None else (
            int(cl) if cl and cl.isdigit() else None)

    def iter_chunks(self) -> Iterator[bytes]:
        skip, remaining = self._skip, self._limit
        try:
            for chunk in self._resp.iter_bytes(CHUNK):
                if skip:
                    cut = min(skip, len(chunk))
                    chunk, skip = chunk[cut:], skip - cut
                if remaining is not None:
                    chunk = chunk[:remaining]
                    remaining -= len(chunk)
                if chunk:
                    yield chunk
                if remaining == 0:
                    break
        finally:
            self.close()

    def close(self) -> None:
        self._resp.close()


class SeaweedFilerBlobStore:
    """Objects live at ``{filer_url}{prefix}/{key}``.

    Upload uses the filer's documented multipart ``POST`` to the full target path (the
    path's last segment becomes the entry name). Reads are streamed ``GET``s; deletes are
    ``DELETE``s (404 tolerated).
    """

    def __init__(self, filer_url: str, prefix: str, timeout: float = 30.0) -> None:
        self.base = filer_url.rstrip("/")
        self.prefix = prefix
        self._client = httpx.Client(
            timeout=httpx.Timeout(timeout, connect=5.0, read=timeout, write=timeout)
        )

    def _url(self, key: str) -> str:
        return f"{self.base}{self.prefix}/{_check_key(key)}"

    def put(self, key: str, fileobj: BinaryIO, size: int) -> None:
        files = {"file": (key, fileobj, "application/octet-stream")}
        try:
            resp = self._client.post(self._url(key), files=files)
        except httpx.HTTPError as e:
            raise BlobStoreError(f"filer upload failed: {e}") from e
        if resp.status_code not in (200, 201):
            raise BlobStoreError(f"filer upload returned HTTP {resp.status_code}")
        try:
            stored = resp.json().get("size")
        except ValueError:
            stored = None
        if stored is not None and int(stored) != size:
            raise BlobStoreError(f"filer stored {stored} bytes, expected {size}")

    def open(self, key: str, start: int | None = None, end: int | None = None) -> BlobReader:
        ranged = start is not None and end is not None
        headers = {"Range": f"bytes={start}-{end}"} if ranged else {}
        req = self._client.build_request("GET", self._url(key), headers=headers)
        try:
            resp = self._client.send(req, stream=True)
        except httpx.HTTPError as e:
            raise BlobStoreError(f"filer read failed: {e}") from e
        if resp.status_code == 404:
            resp.close()
            raise BlobNotFound(key)
        if ranged and resp.status_code == 206:
            want = f"bytes {start}-"
            if not resp.headers.get("content-range", "").startswith(want):
                resp.close()
                raise BlobStoreError("filer returned an unexpected Content-Range")
            return _HttpReader(resp, limit=end - start + 1)
        if resp.status_code != 200:
            resp.close()
            raise BlobStoreError(f"filer read returned HTTP {resp.status_code}")
        if ranged:  # the filer ignored Range: cut the range out of the full body
            return _HttpReader(resp, skip=start, limit=end - start + 1)
        return _HttpReader(resp)

    def delete(self, key: str) -> None:
        try:
            resp = self._client.delete(self._url(key))
        except httpx.HTTPError as e:
            raise BlobStoreError(f"filer delete failed: {e}") from e
        if resp.status_code not in (200, 202, 204, 404):
            raise BlobStoreError(f"filer delete returned HTTP {resp.status_code}")

    def health(self) -> bool:
        # A directory listing of the root is cheap and needs no existing objects.
        try:
            resp = self._client.get(
                f"{self.base}/",
                params={"limit": "1"},
                headers={"Accept": "application/json"},
                timeout=3.0,
            )
        except httpx.HTTPError:
            return False
        return resp.status_code == 200

    def close(self) -> None:
        self._client.close()


def blobstore_from_settings(settings) -> BlobStore:  # noqa: ANN001
    if settings.blobstore_local_dir:
        return LocalDirBlobStore(settings.blobstore_local_dir)
    return SeaweedFilerBlobStore(settings.seaweed_filer_url, settings.seaweed_prefix)
