"""Retomada de download de modelo, contra um servidor local com arquivos pequenos."""

import hashlib
import http.server
import threading

import pytest

from omnivision import models
from omnivision.core import OmniError, config

DATA = bytes(range(256)) * 4096  # 1 MiB
NAME = "modelo-teste"


class Server(http.server.ThreadingHTTPServer):
    def __init__(self):
        super().__init__(("127.0.0.1", 0), Handler)
        self.data, self.etag, self.cut, self.ranges, self.requests = DATA, '"v1"', None, True, []


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        s = self.server
        s.requests.append(self.headers.get("Range"))
        start = 0
        if s.ranges and self.headers.get("Range") and self.headers.get("If-Range", s.etag) == s.etag:
            start = int(self.headers["Range"].split("=")[1].rstrip("-"))
            if start >= len(s.data):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{len(s.data)}")
                return self.end_headers()
        self.send_response(206 if start else 200)
        if start:
            self.send_header("Content-Range", f"bytes {start}-{len(s.data) - 1}/{len(s.data)}")
        self.send_header("Content-Length", str(len(s.data) - start))
        self.send_header("ETag", s.etag)
        self.end_headers()
        body = s.data[start:]
        self.wfile.write(body if s.cut is None else body[:s.cut])

    def log_message(self, *_):
        pass


@pytest.fixture
def server(isolated, monkeypatch, tmp_path):
    s = Server()
    threading.Thread(target=s.serve_forever, daemon=True).start()
    folder = tmp_path / "models"
    folder.mkdir()
    monkeypatch.setattr(type(config()), "models_dir", property(lambda _: folder))
    monkeypatch.setitem(models.CATALOG, NAME, (f"http://127.0.0.1:{s.server_port}/m.bin", "m.bin", "teste", "MIT", 1, "core"))
    monkeypatch.setitem(models.SHA256, NAME, hashlib.sha256(DATA).hexdigest())
    yield s
    s.shutdown()
    s.server_close()


def folder():
    return config().models_dir


def leftovers():
    return sorted(p.name for p in folder().rglob("*") if p.is_file() and not p.name.endswith(".lock"))


def test_an_interrupted_download_continues_from_where_it_stopped(server):
    server.cut = 300_000
    with pytest.raises(OmniError, match="incompleto"):
        models.install(NAME)
    assert not (folder() / "m.bin").exists()
    server.cut, seen = None, []
    assert models.install(NAME, seen.append).read_bytes() == DATA
    assert server.requests[-1] == "bytes=300000-" and any("Retomando" in m for m in seen)
    assert leftovers() == ["m.bin", f"{NAME}.sha256"]


@pytest.mark.parametrize("change", ["no_ranges", "new_etag"])
def test_restarts_openly_when_the_server_cannot_resume_or_the_file_changed(server, change):
    server.cut = 300_000
    with pytest.raises(OmniError):
        models.install(NAME)
    server.cut, seen = None, []
    if change == "no_ranges":
        server.ranges = False
    else:
        server.etag = '"v2"'
    assert models.install(NAME, seen.append).read_bytes() == DATA
    assert any("do início" in m for m in seen)


def test_a_corrupted_partial_is_rejected_and_discarded(server):
    server.cut = 300_000
    with pytest.raises(OmniError):
        models.install(NAME)
    part = next(p for p in folder().rglob("*.part"))
    part.write_bytes(b"\0" * part.stat().st_size)
    server.cut = None
    with pytest.raises(OmniError, match="Checksum"):
        models.install(NAME)
    assert not (folder() / "m.bin").exists() and not list(folder().rglob("*.part"))
    assert models.install(NAME).read_bytes() == DATA  # a tentativa seguinte baixa limpo


def test_no_space_is_refused_before_downloading(server, monkeypatch):
    monkeypatch.setattr(config(), "min_free_disk_gb", 1e9)
    with pytest.raises(OmniError, match="Espaço"):
        models.install(NAME)
    assert not server.requests


def test_two_installs_at_once_download_once(server):
    got = []
    threads = [threading.Thread(target=lambda: got.append(models.install(NAME))) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == 2 and got[0] == got[1] and len(server.requests) == 1
