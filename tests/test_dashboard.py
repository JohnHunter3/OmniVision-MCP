"""Painel web: autenticação, proteções, arquivos, Range e o fluxo tarefa → worker → resultado."""

import http.client
import json
import os
import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import quote

import numpy as np
import pytest

from where import SYSTEM_FILE

from omnivision import dashboard, host, jobs, ops, projects
from omnivision.core import OmniError


@pytest.fixture(scope="module")
def server(isolated):
    before = os.environ.get("OMNIVISION_NO_WORKER")
    os.environ["OMNIVISION_NO_WORKER"] = "1"  # o teste executa a fila de forma explícita
    srv = dashboard.make_server(0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()
    srv.server_close()
    if before is None:
        del os.environ["OMNIVISION_NO_WORKER"]


@pytest.fixture(scope="module")
def image(tmp_path_factory, isolated):
    f = tmp_path_factory.mktemp("painel mídia") / "quadro com espaço.png"
    host.write_image(f, np.random.default_rng(1).integers(0, 255, (120, 200, 3), np.uint8))
    return f


def request(srv, method, path, body=None, headers=None, auth=True):
    h = {"Cookie": f"{srv.cookie}={srv.token}"} if auth else {}
    if method == "POST":
        h |= {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{srv.port}", "X-OmniVision-CSRF": srv.csrf}
    h |= headers or {}
    con = http.client.HTTPConnection("127.0.0.1", srv.port, timeout=20)
    try:
        data = json.dumps(body).encode() if isinstance(body, dict) else body
        con.request(method, path, data, {k: v for k, v in h.items() if v is not None})
        r = con.getresponse()
        return r.status, r.headers, r.read()
    finally:
        con.close()


def api(srv, method, path, body=None, **kw):
    status, _, raw = request(srv, method, path, body, **kw)
    return status, json.loads(raw)


def test_token_cookie_and_security_headers(server):
    assert server.server_address[0] == "127.0.0.1"
    for path in ("/", "/app.js", "/api/status", "/api/session"):
        assert request(server, "GET", path, auth=False)[0] == 401
    assert request(server, "GET", "/?token=errado", auth=False)[0] == 401
    status, headers, _ = request(server, "GET", f"/?token={server.token}", auth=False)
    assert status == 303 and headers["Location"].startswith("/s-")
    assert "HttpOnly" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    status, headers, body = request(server, "GET", "/")
    assert status == 200 and b"OmniVision" in body
    assert "script-src 'self'" in headers["Content-Security-Policy"] and "unsafe" not in headers["Content-Security-Policy"]
    assert headers["X-Content-Type-Options"] == "nosniff" and headers["Referrer-Policy"] == "no-referrer"
    assert headers["Cache-Control"] == "no-store" and "Access-Control-Allow-Origin" not in headers


def test_cookie_is_scoped_to_a_secret_path(server):
    """Outro servidor em 127.0.0.1 não pode receber o cookie: ele só vale dentro do caminho sorteado."""
    _, headers, _ = request(server, "GET", f"/?token={server.token}", auth=False)
    scope = headers["Set-Cookie"].split("Path=")[1]
    assert scope == headers["Location"] == f"{server.base}/" and len(server.base) > 20
    assert request(server, "GET", scope + "api/session")[0] == 200 and request(server, "GET", scope + "app.js")[0] == 200
    assert request(server, "GET", scope + "api/session", auth=False)[0] == 401
    web = Path(dashboard.__file__).parent / "web"
    for f in [*web.glob("*.js"), web / "index.html"]:  # endereço absoluto sairia do caminho e perderia o cookie
        assert not re.search(r"""["'`]/(?:api|app|ui|media)\b""", f.read_text(encoding="utf-8")), f.name


def test_host_csrf_origin_and_body_limits(server):
    for name in ("evil.example", f"evil.example:{server.port}", "127.0.0.1:1"):
        assert request(server, "GET", "/api/session", headers={"Host": name})[0] == 421
    assert request(server, "GET", "/api/session", headers={"Host": f"localhost:{server.port}"})[0] == 200
    call = {"operation": "list_projects"}
    for bad in ({"X-OmniVision-CSRF": None}, {"X-OmniVision-CSRF": "x"}, {"Origin": None}, {"Origin": "null"},
                {"Origin": "http://evil.example"}, {"Origin": f"https://127.0.0.1:{server.port}"}):
        assert api(server, "POST", "/api/run", call, headers=bad)[0] == 403
    assert api(server, "POST", "/api/run", call, auth=False)[0] == 401
    assert api(server, "POST", "/api/run", call, headers={"Content-Type": "text/plain"})[0] == 415
    assert api(server, "POST", "/api/run", b"x", headers={"Content-Length": str(dashboard.MAX_BODY + 1)})[0] == 413
    assert api(server, "POST", "/api/run", b"{nao e json")[0] == 400
    assert api(server, "POST", "/api/run", call)[0] == 200


def test_run_allowlist_and_errors(server):
    status, r = api(server, "POST", "/api/run", {"operation": "render_final", "params": {"project": "x"}})
    assert status == 403 and "fila" in r["error"]
    assert api(server, "POST", "/api/run", {"operation": "reset_profile", "params": {"confirm": True}})[0] == 403
    assert api(server, "POST", "/api/run", {"operation": "cache_clean", "params": {}})[0] == 400  # sem confirmação
    status, r = api(server, "POST", "/api/run", {"operation": "get_project", "params": {"project": "não existe"}})
    assert status == 400 and "não encontrado" in r["error"] and "Traceback" not in r["error"]
    assert api(server, "POST", "/api/jobs", {"operation": "wait_job", "params": {"job_id": "x"}})[0] == 403
    assert api(server, "POST", "/api/jobs", {"operation": "inexistente"})[0] == 400
    status, r = api(server, "GET", "/api/jobs?limit=abc")
    assert status == 400 and r["error"]


def test_unexpected_error_hides_traceback(server, monkeypatch):
    def boom(**_):
        raise RuntimeError("segredo interno")
    monkeypatch.setitem(ops.FLAT, "list_projects", boom)  # falha real dentro do caminho de execução
    status, r = api(server, "POST", "/api/run", {"operation": "list_projects"})
    assert status == 500 and "segredo" not in r["error"] and "RuntimeError" in r["error"]


def test_media_paths_range_and_types(server, image):
    url = f"/api/media?path={quote(str(image))}"
    status, headers, body = request(server, "GET", url)
    assert status == 200 and body == image.read_bytes() and headers["Content-Type"] == "image/png"
    assert headers["Content-Disposition"].startswith("inline") and "sandbox" in headers["Content-Security-Policy"]
    status, headers, part = request(server, "GET", url, headers={"Range": "bytes=10-19"})
    assert status == 206 and part == body[10:20] and headers["Content-Range"] == f"bytes 10-19/{len(body)}"
    assert request(server, "GET", url, headers={"Range": "bytes=-5"})[2] == body[-5:]
    assert request(server, "GET", url, headers={"Range": f"bytes={len(body)}-"})[0] == 416
    status, headers, empty = request(server, "HEAD", url)
    assert status == 200 and not empty and int(headers["Content-Length"]) == len(body)
    status, headers, thumb = request(server, "GET", f"/api/thumb?path={quote(str(image))}")
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and thumb[:2] == b"\xff\xd8"
    with tempfile.TemporaryDirectory() as outside:  # fora de allowed_dirs
        secret = Path(outside) / "fora.png"
        secret.write_bytes(image.read_bytes())
        link = image.parent / "link.png"
        host.link(link, secret)
        traversal = f"{image.parent}/{'../' * 12}{secret.relative_to(secret.anchor).as_posix()}"
        for p in (secret, link, traversal):
            assert request(server, "GET", f"/api/media?path={quote(str(p))}")[0] == 403
    assert request(server, "GET", f"/api/media?path={SYSTEM_FILE}")[0] == 403
    for p in ("/../dashboard.py", "/..%2fdashboard.py", "/dashboard.py", "/web/app.js"):
        assert request(server, "GET", p)[0] == 404


def test_studio_artifacts_are_never_active_documents(server):
    root = projects.studio_root()
    for name, expected in (("pagina.html", 403), ("desenho.svg", 200), ("relatorio.json", 200)):
        (root / "Exports" / name).write_text("<svg onload='alert(1)'/>", encoding="utf-8")
        status, headers, _ = request(server, "GET", f"/api/media?path={quote(str(root / 'Exports' / name))}")
        assert status == expected, name
        if status == 200:
            assert headers["Content-Disposition"].startswith("attachment") and headers["Content-Type"] == "application/octet-stream"


def test_submit_worker_result_cancel_and_resume(server, image):
    status, r = api(server, "POST", "/api/jobs", {"operation": "get_metadata", "params": {"path": str(image)}, "priority": 1})
    assert status == 202 and r["status"] == "queued"
    jid = r["job_id"]
    assert api(server, "POST", f"/api/jobs/{jid}/cancel", {})[0] == 200
    assert api(server, "GET", f"/api/jobs/{jid}")[1]["status"] == "cancelled"
    assert api(server, "POST", f"/api/jobs/{jid}/resume", {})[1]["requeued"] == 1
    jobs.work(idle=0.3)
    job = api(server, "GET", f"/api/jobs/{jid}")[1]
    assert job["status"] == "done" and job["result"]["video"]["width"] == 200
    assert any(j["job_id"] == jid for j in api(server, "GET", "/api/jobs?status=done&limit=200")[1]["jobs"])


def test_queries_projects_operations_and_config(server):
    pid = projects.create_project("Painel Teste")["project"]
    assert any(p["id"] == pid for p in api(server, "GET", "/api/projects")[1]["projects"])
    assert api(server, "GET", f"/api/projects/{pid}")[1]["timeline_version"] == 0
    assert api(server, "GET", "/api/projects/..%2F..%2Fetc")[0] == 400
    assert api(server, "GET", "/api/status")[1]["system"]["ram"]["total_mb"] > 0
    assert api(server, "GET", "/api/config")[1]["config"]["studio_dir"]
    groups = api(server, "GET", "/api/operations")[1]["groups"]
    for group in groups:
        assert api(server, "GET", f"/api/operations?group={group}")[0] == 200
    params = api(server, "GET", "/api/operations?group=audio")[1]["operations"]["analyze_audio"]["params"]
    assert params[0] == {"name": "path", "required": True, "type": "str", "default": None}


def test_frontend_uses_only_real_routes_and_operations(server):
    sources = "".join(f.read_text(encoding="utf-8") for f in dashboard.WEB.glob("*.js"))
    assert "innerHTML" not in sources.replace("nunca innerHTML", "")
    flat = re.sub(r"\$\{[^{}]*\?[^{}]*\}", "", sources)  # trechos opcionais (ternários)
    flat = re.sub(r"\$\{[^{}]*\}", "x", flat)
    routes = {"/" + m.split("?")[0].rstrip("/") for m in re.findall(r"[\"`](api/[^\"`]*)", flat)}
    assert len(routes) >= 8
    for route in routes:
        status, headers, raw = request(server, "GET", route)
        if route in ("/api/run", "/api/jobs/x/x"):
            status, headers, raw = request(server, "POST", route.replace("x/x", "x/cancel"), {})
        assert b"Rota inexistente" not in raw, route
    for op in re.findall(r"\b(?:run|enqueue|queue)\(\"(\w+)\"", sources):
        assert op in ops.FLAT, op
    for op in re.findall(r"\brun\(\"(\w+)\"", sources):
        assert op in dashboard.QUERIES | dashboard.ACTIONS, op
    analyses = sources.split("const ANALYSES = [", 1)[1].split("];", 1)[0]
    for group, op in re.findall(r"\[\"(\w+)\", \"(\w+)\", \"", analyses):
        assert op in ops.REGISTRY[group], op
        assert "path" in ops.describe(group)[op]
    for script in re.findall(r"from \"\./([\w.]+)\"", sources) + ["app.js", "app.css"]:
        assert request(server, "GET", f"/{script}")[0] == 200, script


def test_busy_port(server):
    with pytest.raises(OmniError, match="porta"):
        dashboard.make_server(server.port)
