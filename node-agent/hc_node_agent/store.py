"""Content-addressed blob store: ``<data_dir>/blobs/<sha[0:2]>/<sha[2:4]>/<sha>``."""

from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import shutil
import threading
import uuid
from collections.abc import Iterator
from typing import BinaryIO

from .util import SHA256_RE, fsync_dir

log = logging.getLogger("hc_node_agent.store")

CHUNK = 1 << 20


class StoreError(Exception):
    """Base class for errors mapped to HTTP statuses by the server."""


class InsufficientStorage(StoreError):
    pass


class HashMismatch(StoreError):
    pass


class IncompleteBody(StoreError):
    """The client sent fewer bytes than announced (disconnect or timeout)."""


class InvalidSha(StoreError):
    pass


class DataDirLocked(StoreError):
    pass


class DataDirNotOurs(StoreError):
    """The data dir has content but no marker and no blob layout: probably a misconfiguration."""


MARKER_NAME = ".homecloud-node"
MARKER_TEXT = "HomeCloud node agent data directory. Do not put other files here.\n"
# Entries that may exist in a data dir before the agent first initialises it.
_IGNORABLE_ENTRIES = frozenset({"lost+found", ".nomedia"})


def _check_sha(sha: str) -> str:
    if not isinstance(sha, str) or not SHA256_RE.match(sha):
        raise InvalidSha(sha)
    return sha


class Reservation:
    """Space held for one in-flight upload. Release exactly once."""

    def __init__(self, store: BlobStore, size: int) -> None:
        self._store = store
        self.size = size
        self._released = False

    def release(self) -> None:
        if not self._released:
            self._released = True
            self._store._release(self.size)


class BlobStore:
    def __init__(self, data_dir: str, quota_bytes: int | None = None, reserve_bytes: int = 0) -> None:
        self.data_dir = data_dir
        self.blobs_dir = os.path.join(data_dir, "blobs")
        self.tmp_dir = os.path.join(data_dir, "tmp")
        self.marker_path = os.path.join(data_dir, MARKER_NAME)
        self.quota_bytes = quota_bytes
        self.reserve_bytes = reserve_bytes
        self._lock = threading.Lock()
        self._sha_locks: dict[str, list] = {}  # sha -> [Lock, refcount]
        # Accounted size of every blob (key: raw 32-byte digest), so that used_bytes
        # always equals the sum of these even if files change size behind our back.
        self._sizes: dict[bytes, int] = {}
        self.used_bytes = 0
        self.blob_count = 0
        self.reserved_bytes = 0
        self.inflight = 0
        self._lock_fh = None

    # ---- lifecycle -------------------------------------------------------

    def open(self) -> None:
        """Check the marker, create directories, take the data-dir lock, clean temp files and scan blobs."""
        self._check_marker()
        self._makedirs(self.blobs_dir)
        self._makedirs(self.tmp_dir)
        self._acquire_dir_lock()
        # Keep Android's media scanner out of the data dir (harmless elsewhere).
        with contextlib.suppress(OSError), open(os.path.join(self.data_dir, ".nomedia"), "a"):
            pass
        # Only reached with the marker present: tmp/ is ours to clean.
        removed = 0
        for entry in os.scandir(self.tmp_dir):
            try:
                if entry.is_dir(follow_symlinks=False):
                    shutil.rmtree(entry.path, ignore_errors=True)
                else:
                    os.unlink(entry.path)
                removed += 1
            except OSError as exc:
                log.warning("cannot remove stale temp entry %s: %s", entry.name, exc)
        if removed:
            log.info("removed %d stale temp file(s)", removed)
        sizes = self._scan()
        with self._lock:
            self._sizes = sizes
            self.used_bytes, self.blob_count = sum(sizes.values()), len(sizes)
        log.info("blob store ready: %d blob(s), %d bytes used", self.blob_count, self.used_bytes)

    def _check_marker(self) -> None:
        """Refuse to adopt a non-empty directory that is not a node data dir.

        - marker present: ours.
        - missing or empty dir: initialise it (create the marker).
        - no marker but a ``blobs/`` directory: a deployment from before the marker; adopt it.
        - anything else: raise DataDirNotOurs (HC_NODE_DATA_DIR probably points at the wrong place).
        """
        if os.path.isfile(self.marker_path):
            return
        try:
            entries = set(os.listdir(self.data_dir))
        except FileNotFoundError:
            entries = set()
        # Ignore leftovers of an interrupted marker write.
        entries = {e for e in entries if not e.startswith(MARKER_NAME + ".")} - _IGNORABLE_ENTRIES
        if entries and not os.path.isdir(self.blobs_dir):
            raise DataDirNotOurs(
                f"{self.data_dir} is not empty and is not a HomeCloud node data dir (no {MARKER_NAME} "
                f"marker, no blobs/); check HC_NODE_DATA_DIR or use an empty directory")
        if entries:
            log.info("adopting existing data dir %s (creating %s)", self.data_dir, MARKER_NAME)
        self._makedirs(self.data_dir)
        tmp = f"{self.marker_path}.{uuid.uuid4().hex}.tmp"
        try:
            with open(tmp, "x", encoding="utf-8") as fh:
                fh.write(MARKER_TEXT)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.marker_path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
            raise
        fsync_dir(self.data_dir)

    @staticmethod
    def _makedirs(path: str) -> None:
        """``os.makedirs`` that fsyncs the parent of every directory it creates, so a
        new directory entry (e.g. a ``blobs/ab/cd`` fan-out dir) survives a power cut."""
        if os.path.isdir(path):
            return
        parent = os.path.dirname(path)
        if parent and parent != path:
            BlobStore._makedirs(parent)
        try:
            os.mkdir(path)
        except FileExistsError:
            if not os.path.isdir(path):
                raise
            return  # created concurrently; whoever created it fsyncs the parent
        fsync_dir(parent or ".")

    def close(self) -> None:
        if self._lock_fh is not None:
            self._lock_fh.close()
            self._lock_fh = None

    def _acquire_dir_lock(self) -> None:
        """Prevent two agents from sharing a data dir (best effort: flock may be
        unsupported on some filesystems, e.g. Android shared storage)."""
        try:
            import fcntl
        except ImportError:  # pragma: no cover - not on POSIX
            return
        fh = open(os.path.join(self.data_dir, ".lock"), "a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fh.close()
            raise DataDirLocked(f"{self.data_dir} is in use by another node agent") from None
        except OSError as exc:
            log.warning("cannot lock data dir (%s); make sure only one agent uses it", exc)
        self._lock_fh = fh

    def _scan(self) -> dict[bytes, int]:
        sizes: dict[bytes, int] = {}
        for root, _dirs, files in os.walk(self.blobs_dir):
            rel = os.path.relpath(root, self.blobs_dir).replace(os.sep, "/")
            for name in files:
                if not SHA256_RE.match(name) or rel != f"{name[0:2]}/{name[2:4]}":
                    log.warning("ignoring unexpected file in blobs/: %s/%s", rel, name)
                    continue
                try:
                    sizes[bytes.fromhex(name)] = os.stat(os.path.join(root, name)).st_size
                except OSError:
                    pass
        return sizes

    # ---- helpers ---------------------------------------------------------

    def blob_path(self, sha: str) -> str:
        _check_sha(sha)
        return os.path.join(self.blobs_dir, sha[0:2], sha[2:4], sha)

    @contextlib.contextmanager
    def sha_lock(self, sha: str) -> Iterator[None]:
        with self._lock:
            entry = self._sha_locks.setdefault(sha, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._lock:
                entry[1] -= 1
                if entry[1] == 0:
                    del self._sha_locks[sha]

    def stats(self) -> dict:
        usage = shutil.disk_usage(self.data_dir)
        with self._lock:
            return {
                "capacity_bytes": usage.total,
                "used_bytes": self.used_bytes,
                "free_bytes": usage.free,
                "quota_bytes": self.quota_bytes,
                "blob_count": self.blob_count,
            }

    def accounted_size(self, sha: str) -> int | None:
        """Size of the blob as counted in used_bytes (None if not counted)."""
        _check_sha(sha)
        with self._lock:
            return self._sizes.get(bytes.fromhex(sha))

    def size_of(self, sha: str) -> int | None:
        try:
            return os.stat(self.blob_path(sha)).st_size
        except FileNotFoundError:
            return None

    # ---- space accounting ------------------------------------------------

    def reserve(self, size: int, replacing: int = 0) -> Reservation:
        """Reserve ``size`` bytes for an upload, or raise InsufficientStorage.

        ``replacing`` is the accounted size of a blob the upload will replace: it is
        freed when the upload completes, so the quota check only needs the difference.
        The free-space check still needs ``size`` (the temp file exists next to the old copy).
        """
        free = shutil.disk_usage(self.data_dir).free
        with self._lock:
            growth = max(0, size - replacing)
            if self.quota_bytes is not None and self.used_bytes + self.reserved_bytes + growth > self.quota_bytes:
                raise InsufficientStorage("quota exceeded")
            # Conservative: in-flight temp files already consume part of `free`.
            if free - self.reserved_bytes - size < self.reserve_bytes:
                raise InsufficientStorage("not enough free space (reserve)")
            self.reserved_bytes += size
            self.inflight += 1
        return Reservation(self, size)

    def _release(self, size: int) -> None:
        with self._lock:
            self.reserved_bytes -= size
            self.inflight -= 1

    # ---- operations ------------------------------------------------------

    def put(self, sha: str, size: int, body: BinaryIO, reservation: Reservation) -> None:
        """Stream ``size`` bytes from ``body`` into the store, verifying the hash.

        The caller holds ``sha_lock(sha)`` and a reservation. An existing blob (e.g. a
        truncated copy) is replaced once the new content has been verified.
        Raises IncompleteBody or HashMismatch (temp file removed in both cases).
        """
        self.commit(sha, size, self.receive(sha, size, body))

    def receive(self, sha: str, size: int, body: BinaryIO) -> str:
        """Stream ``size`` bytes from ``body`` into a verified, fsynced temp file and
        return its path; pass it to :meth:`commit` or :meth:`discard`.

        The caller holds ``sha_lock(sha)`` and a reservation covering ``size``.
        Raises IncompleteBody or HashMismatch (temp file removed in both cases).
        """
        _check_sha(sha)
        tmp = os.path.join(self.tmp_dir, f"{sha}.{uuid.uuid4().hex}.part")
        hasher = hashlib.sha256()
        try:
            with open(tmp, "xb") as fh:
                remaining = size
                while remaining:
                    chunk = body.read(min(CHUNK, remaining))
                    if not chunk:
                        raise IncompleteBody(f"got {size - remaining} of {size} bytes")
                    hasher.update(chunk)
                    fh.write(chunk)
                    remaining -= len(chunk)
                if hasher.hexdigest() != sha:
                    raise HashMismatch("content does not match sha256")
                fh.flush()
                os.fsync(fh.fileno())
        except BaseException:
            self.discard(tmp)
            raise
        return tmp

    def commit(self, sha: str, size: int, tmp: str) -> None:
        """Atomically move a temp file from :meth:`receive` into place (replacing a
        damaged copy, if any) and account for it. The caller holds ``sha_lock(sha)``."""
        try:
            final = self.blob_path(sha)
            self._makedirs(os.path.dirname(final))
            os.replace(tmp, final)
            fsync_dir(os.path.dirname(final))
        except BaseException:
            self.discard(tmp)
            raise
        self._account(sha, size)

    @staticmethod
    def discard(tmp: str) -> None:
        with contextlib.suppress(OSError):
            os.unlink(tmp)

    def _account(self, sha: str, size: int | None) -> None:
        """Set the accounted size of ``sha`` (None = removed), adjusting the totals by
        the previously *accounted* size, not by whatever is on disk now."""
        key = bytes.fromhex(sha)
        with self._lock:
            previous = self._sizes.pop(key, None)
            if previous is not None:
                self.used_bytes -= previous
                self.blob_count -= 1
            if size is not None:
                self._sizes[key] = size
                self.used_bytes += size
                self.blob_count += 1

    def delete(self, sha: str) -> bool:
        path = self.blob_path(sha)
        with self.sha_lock(sha):
            try:
                os.unlink(path)
            except FileNotFoundError:
                self._account(sha, None)  # vanished behind our back: stop counting it
                return False
            self._account(sha, None)
        # Empty fan-out directories are kept on purpose: removing them could race
        # with a concurrent put() of another blob into the same directory.
        return True

    def open_blob(self, sha: str) -> BinaryIO | None:
        try:
            return open(self.blob_path(sha), "rb")
        except FileNotFoundError:
            return None

    def verify(self, sha: str) -> dict | None:
        fh = self.open_blob(sha)
        if fh is None:
            return None
        hasher = hashlib.sha256()
        size = 0
        with fh:
            while chunk := fh.read(CHUNK):
                hasher.update(chunk)
                size += len(chunk)
        return {"sha256": sha, "ok": hasher.hexdigest() == sha, "size": size}

    def is_intact(self, sha: str, size: int) -> bool:
        """True if the on-disk blob exists, has ``size`` bytes and hashes to ``sha``."""
        result = self.verify(sha)
        return result is not None and result["ok"] and result["size"] == size
