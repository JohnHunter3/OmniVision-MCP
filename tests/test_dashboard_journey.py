"""Painel, primeira jornada por HTTP: fonte local → busca → trecho → prévia → correção → exportação → reabertura."""

import os
import subprocess
import threading
from urllib.parse import quote

import pytest

from omnivision import dashboard, jobs, ops
from omnivision.media import get_metadata

from test_dashboard import api, request


@pytest.fixture(scope="module")
def server(isolated):
    before = os.environ.get("OMNIVISION_NO_WORKER")
    os.environ["OMNIVISION_NO_WORKER"] = "1"
    srv = dashboard.make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()
    if before is None:
        del os.environ["OMNIVISION_NO_WORKER"]


@pytest.fixture(scope="module")
def clip(tmp_path_factory, isolated):
    f = tmp_path_factory.mktemp("jornada") / "oferta de abacaxi.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=6", "-f", "lavfi", "-i",
                    "sine=d=6", "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(f)], check=True)
    return f


def queued(server, operation, params):
    status, r = api(server, "POST", "/api/jobs", {"operation": operation, "params": params})
    assert status == 202, r
    jobs.work(idle=0.3)
    job = api(server, "GET", f"/api/jobs/{r['job_id']}")[1]
    assert job["status"] == "done", job
    return job["result"]


def run(server, operation, **params):
    status, r = api(server, "POST", "/api/run", {"operation": operation, "params": params})
    assert status == 200, r
    return r["result"]


def test_first_journey(server, clip):
    queued(server, "index_folder", {"folder": str(clip.parent)})
    found = run(server, "search_content", query="abacaxi")
    assert found["items"][0]["path"] == str(clip)

    status, headers, _ = request(server, "GET", f"/api/media?path={quote(str(clip))}", headers={"Range": "bytes=0-99"})
    assert status == 206 and headers["Content-Type"] == "video/mp4"

    status, made = api(server, "POST", "/api/clip", {"name": "Jornada", "path": str(clip), "start": 1, "end": 5})
    assert status == 200 and made["version"] == 1, made
    pid = made["project"]
    url = f"/api/projects/{pid}/correct"

    status, r = api(server, "POST", url, {"base_version": 1, "add": {"text": "um dois tres quatro", "start": 0, "end": 4}})
    assert status == 200 and r["version"] == 2, r
    # entrada 1 s → 2 s: a primeira palavra sai e as outras acompanham o mesmo ponto da mídia; "dois" vira "DOIS"
    status, r = api(server, "POST", url, {"base_version": 2, "words": {"1": "DOIS"}, "clips": [{"index": 0, "in": 2, "out": 5}]})
    assert status == 200 and r["version"] == 3, r
    words = run(server, "load_timeline", project=pid)["captions"]["words"]
    assert [(w["w"], w["start"]) for w in words] == [("DOIS", 0), ("tres", 1), ("quatro", 2)]

    preview = queued(server, "render_preview", {"project": pid})
    final = queued(server, "render_final", {"project": pid})
    for r in (preview, final):
        assert get_metadata(r["path"])["duration_s"] == pytest.approx(3, abs=0.15)
    exported = queued(server, "export_project", {"project": pid, "formats": ["otio", "srt"]})
    for path in exported["files"].values():
        assert request(server, "GET", f"/api/media?path={quote(path)}&download=1")[0] == 200

    # reabertura: a versão anterior continua legível e restaurável
    assert run(server, "load_timeline", project=pid, version=2)["video"][0]["in"] == 1
    assert run(server, "restore_version", project=pid, version=2)["version"] == 4
    opened = api(server, "GET", f"/api/projects/{pid}")[1]
    assert opened["timeline_version"] == 4 and len(opened["versions"]) == 4 and opened["files"]["exports"]


def test_correction_guards(server, clip, tmp_path):
    made = api(server, "POST", "/api/clip", {"name": "Guardas", "path": str(clip), "start": 0, "end": 3})[1]
    url = f"/api/projects/{made['project']}/correct"
    status, r = api(server, "POST", url, {"base_version": 0, "clips": []})
    assert status == 409 and "v1" in r["error"]
    for bad in ({"clips": [{"index": 7, "in": 0, "out": 1}]}, {"clips": [{"index": 0, "in": "x", "out": 1}]},
                {"clips": [{"index": 0, "in": 2, "out": 1}]}, {"words": {"0": "x"}}, {"words": [1]},
                {"add": {"text": "a", "start": 2, "end": 99}}):
        status, r = api(server, "POST", url, {"base_version": 1} | bad)
        assert status == 400 and "Traceback" not in r["error"], (bad, r)
    assert ops.run("get_project", {"project": made["project"]})["timeline_version"] == 1
    assert api(server, "POST", url, {"base_version": 1}, headers={"X-OmniVision-CSRF": "x"})[0] == 403
    assert api(server, "POST", url, {"base_version": 1}, headers={"Origin": "http://evil.example"})[0] == 403
    assert api(server, "POST", "/api/clip", {"name": "x"}, auth=False)[0] == 401
    # fora das pastas permitidas: recusa e não deixa projeto para trás
    status, _ = api(server, "POST", "/api/clip", {"name": "Fora", "path": "/usr/share/nada.mp4"})
    assert status == 400 and api(server, "GET", "/api/projects/fora")[0] == 400
    status, _ = api(server, "POST", "/api/clip", {"name": "Vazio", "path": str(clip), "start": 5, "end": 5})
    assert status == 400 and api(server, "GET", "/api/projects/vazio")[0] == 400
