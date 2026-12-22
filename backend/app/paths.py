"""Pure path/name validation helpers (contract section 1.3 and 1.4).

Managed folders and HDD paths share the same normalised form:
``/`` or ``/seg1/seg2`` -- leading slash, no trailing slash, no empty, ``.`` or ``..``
segments; each segment at most 255 characters with no ``/``, ``\\`` or NUL.
"""

from __future__ import annotations

import os

MAX_SEGMENT_CHARS = 255
MAX_PATH_CHARS = 4096
_FORBIDDEN_CHARS = ("/", "\\", "\x00")


class PathError(ValueError):
    """Raised for an invalid folder, name or path."""


def validate_name(name: str) -> str:
    """Validate a single path segment (file name or folder segment) and return it."""
    if not isinstance(name, str) or name == "":
        raise PathError("name must not be empty")
    if name in (".", ".."):
        raise PathError("name must not be '.' or '..'")
    if len(name) > MAX_SEGMENT_CHARS:
        raise PathError(f"name must be at most {MAX_SEGMENT_CHARS} characters")
    for ch in _FORBIDDEN_CHARS:
        if ch in name:
            raise PathError("name must not contain '/', '\\' or NUL")
    return name


def normalize_folder(path: str | None) -> str:
    """Return the normalised folder path, or raise :class:`PathError`.

    ``None`` and ``""`` mean the root. A single trailing slash is tolerated and removed;
    anything else that is not already normalised is rejected rather than silently fixed.
    """
    if path is None or path == "":
        return "/"
    if not isinstance(path, str):
        raise PathError("path must be a string")
    if "\x00" in path:
        raise PathError("path must not contain NUL")
    if len(path) > MAX_PATH_CHARS:
        raise PathError(f"path must be at most {MAX_PATH_CHARS} characters")
    if not path.startswith("/"):
        raise PathError("path must start with '/'")
    if path == "/":
        return "/"
    if path.endswith("/"):
        path = path[:-1]
    segments = path[1:].split("/")
    for seg in segments:
        if seg == "":
            raise PathError("path must not contain empty segments")
        validate_name(seg)
    return "/" + "/".join(segments)


def split_segments(folder: str) -> list[str]:
    """Segments of an already-normalised folder (root -> [])."""
    return [] if folder == "/" else folder[1:].split("/")


def join(folder: str, name: str) -> str:
    return f"/{name}" if folder == "/" else f"{folder}/{name}"


def parent_of(folder: str) -> str | None:
    if folder == "/":
        return None
    head = folder.rsplit("/", 1)[0]
    return head or "/"


def child_folder_names(folder: str, descendant_folders: list[str]) -> list[str]:
    """Given folders at or below ``folder``, return the sorted names of direct children."""
    prefix = "/" if folder == "/" else folder + "/"
    names: set[str] = set()
    for f in descendant_folders:
        if f == folder or not f.startswith(prefix):
            continue
        names.add(f[len(prefix) :].split("/", 1)[0])
    return sorted(names, key=lambda n: (n.casefold(), n))


def descendant_prefix(folder: str) -> str:
    """LIKE-style prefix for folders strictly below ``folder``."""
    return "/" if folder == "/" else folder + "/"


def is_hidden(name: str) -> bool:
    return name.startswith(".")


class HddEscapeError(PathError):
    """The resolved path leaves the HDD root (e.g. via a symlink)."""


def resolve_within(root: str, rel: str) -> str:
    """Resolve normalised ``rel`` beneath ``root`` and return the real path.

    Raises :class:`PathError` for invalid input and :class:`HddEscapeError` when the real path
    (after following symlinks) is outside ``realpath(root)``.
    """
    rel = normalize_folder(rel)
    root_real = os.path.realpath(root)
    candidate = os.path.join(root_real, *split_segments(rel))
    real = os.path.realpath(candidate)
    if not is_inside(root_real, real):
        raise HddEscapeError("path resolves outside the HDD root")
    return real


def is_inside(root_real: str, real: str) -> bool:
    try:
        return os.path.commonpath([root_real, real]) == root_real
    except ValueError:
        return False
