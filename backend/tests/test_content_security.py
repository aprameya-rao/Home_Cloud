import pytest

from .conftest import upload

CSP = ("sandbox; default-src 'none'; img-src 'self' data:; media-src 'self'; "
       "style-src 'unsafe-inline'")

CASES = [
    ("page.html", "text/html", "attachment"),
    ("page.xhtml", "application/xhtml+xml", "attachment"),
    ("pic.svg", "image/svg+xml", "attachment"),
    ("data.xml", "text/xml", "attachment"),
    ("data2.xml", "application/xml", "attachment"),
    ("thing.weird", "application/x-unknown-thing", "attachment"),
    ("blob.zzz", "application/octet-stream", "attachment"),
    ("doc.pdf", "application/pdf", "inline"),
    ("pic.png", "image/png", "inline"),
    ("song.mp3", "audio/mpeg", "inline"),
    ("clip.mp4", "video/mp4", "inline"),
    ("note.txt", "text/plain", "inline"),
]


@pytest.mark.parametrize("name,ctype,kind", CASES)
def test_managed_content_headers(client, name, ctype, kind):
    f = upload(client, name, b"<script>alert(1)</script>", ctype=ctype).json()
    for inline, expected in (("", "attachment"), ("?inline=1", kind)):
        r = client.get(f"/api/files/{f['id']}/content{inline}")
        assert r.status_code == 200
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["content-security-policy"] == CSP
        assert r.headers["content-disposition"].split(";")[0] == expected


@pytest.mark.parametrize("name,kind", [
    ("x.html", "attachment"), ("x.svg", "attachment"), ("x.xml", "attachment"),
    ("x.nonsense", "attachment"), ("x.pdf", "inline"), ("x.jpg", "inline"),
    ("x.txt", "inline"), ("x.mp4", "inline"),
])
def test_hdd_content_headers(client, hdd_root, name, kind):
    (hdd_root / name).write_bytes(b"<script>alert(1)</script>")
    r = client.get(f"/api/hdd/content?path=/{name}&inline=1")
    assert r.status_code == 200
    assert r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-security-policy"] == CSP
    assert r.headers["content-disposition"].split(";")[0] == kind
