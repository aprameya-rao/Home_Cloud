import os

import pytest

from app import paths
from app.paths import PathError


@pytest.mark.parametrize(
    "raw,expected",
    [
        (None, "/"),
        ("", "/"),
        ("/", "/"),
        ("/a", "/a"),
        ("/a/", "/a"),
        ("/a/b c/ünïcødé", "/a/b c/ünïcødé"),
        ("/日本語/写真", "/日本語/写真"),
        ("/...", "/..."),
        ("/.hidden", "/.hidden"),
        ("/a/" + "x" * 255, "/a/" + "x" * 255),
    ],
)
def test_normalize_folder_ok(raw, expected):
    assert paths.normalize_folder(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "a",
        "a/b",
        "//",
        "/a//b",
        "/a/./b",
        "/a/../b",
        "/..",
        "/.",
        "/a/..",
        "/a\\b",
        "/a\x00b",
        "/a//",
        "/" + "x" * 256,
        "/" + "/".join(["abcdefgh"] * 600),
        "\\",
        "/a/b/../../etc/passwd",
    ],
)
def test_normalize_folder_rejects(raw):
    with pytest.raises(PathError):
        paths.normalize_folder(raw)


@pytest.mark.parametrize("name", ["a.txt", "ünïcødé.jpg", "...", ".env", "a b", "x" * 255, "😀"])
def test_validate_name_ok(name):
    assert paths.validate_name(name) == name


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "a\x00", "x" * 256, "/"])
def test_validate_name_rejects(name):
    with pytest.raises(PathError):
        paths.validate_name(name)


def test_parent_and_join():
    assert paths.parent_of("/") is None
    assert paths.parent_of("/a") == "/"
    assert paths.parent_of("/a/b") == "/a"
    assert paths.join("/", "x") == "/x"
    assert paths.join("/a", "x") == "/a/x"


def test_child_folder_names():
    folders = ["/a", "/a/b", "/a/b/c", "/a/C", "/ab", "/z/y"]
    assert paths.child_folder_names("/", folders) == ["a", "ab", "z"]
    assert paths.child_folder_names("/a", folders) == ["b", "C"]
    assert paths.child_folder_names("/a/b", folders) == ["c"]
    assert paths.child_folder_names("/ab", folders) == []


def test_resolve_within(tmp_path):
    root = tmp_path / "root"
    (root / "d").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    os.symlink(tmp_path / "outside", root / "escape")
    os.symlink(root / "d", root / "inner")
    assert paths.resolve_within(str(root), "/d") == os.path.realpath(root / "d")
    assert paths.resolve_within(str(root), "/inner") == os.path.realpath(root / "d")
    with pytest.raises(paths.HddEscapeError):
        paths.resolve_within(str(root), "/escape")
    with pytest.raises(PathError):
        paths.resolve_within(str(root), "/../outside")
