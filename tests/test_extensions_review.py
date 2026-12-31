"""Extensões locais e pacote de revisão, com os casos hostis."""

from __future__ import annotations

import json
import shutil
import stat
import zipfile
from pathlib import Path

import pytest

from omnivision import extensions as ext
from omnivision import host, ops, projects, review
from omnivision.core import OmniError, config, reset_config

runs = pytest.mark.skipif(bool(host.sandbox_problem()), reason=f"extensão sem isolamento não roda: {host.sandbox_problem()}")

EXAMPLE = Path(__file__).parent.parent / "examples" / "extension_hello"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Um perfil isolado por chamada: home("a") e depois home("b") trocam de usuário."""
    def switch(name: str) -> Path:
        root = tmp_path / name
        root.mkdir(exist_ok=True)
        for var, sub in (("HOME", ""), ("XDG_DATA_HOME", "data"), ("XDG_CACHE_HOME", "cache"),
                         ("XDG_CONFIG_HOME", "config"), ("OMNIVISION_STUDIO_DIR", "studio")):
            monkeypatch.setenv(var, str(root / sub))
        monkeypatch.setenv("OMNIVISION_ALLOWED_DIRS", str(tmp_path))
        monkeypatch.setenv("OMNIVISION_MIN_FREE_DISK_GB", "0.1")
        reset_config()
        return root
    switch("a")
    yield switch
    monkeypatch.undo()
    reset_config()


def make(tmp_path: Path, code: str = "", name: str = "src", **change) -> Path:
    d = tmp_path / name
    shutil.copytree(EXAMPLE, d, ignore=shutil.ignore_patterns("__pycache__"))
    if code:
        (d / "main.py").write_text("import json, os, sys, time\nfrom pathlib import Path\n"
                                   "r = json.loads(Path(sys.argv[1]).read_text())\n"
                                   "out, resp = Path(r['output_dir']), Path(r['response'])\n" + code, encoding="utf-8")
    if change:
        m = json.loads((d / "extension.json").read_text(encoding="utf-8")) | change
        (d / "extension.json").write_text(json.dumps(m), encoding="utf-8")
    return d


def call(**params):
    return ops.run("run_extension", {"extension": "hello", "operation": "title_check",
                                     "params": {"title": "Olá mundo"} | params})


@runs
def test_example_lifecycle_update_and_rollback(home, tmp_path):
    ext.install(str(EXAMPLE))
    assert ops.run("list_extensions", {})["extensions"][0]["enabled"] is False
    with pytest.raises(OmniError, match="não está habilitada"):
        call()
    ext.enable("hello")
    out = call(font_px=20)["result"]
    assert out["alerts"] and Path(out["report"]).is_relative_to(config().exports_dir)
    with pytest.raises(OmniError, match="ID repetido"):
        ext.install(str(EXAMPLE))
    ext.install(str(make(tmp_path, version="1.1.0")))
    assert call()["version"] == "1.0.0"  # instalar versão nova não troca a aprovada
    ext.enable("hello", "1.1.0")
    assert call()["version"] == "1.1.0"
    ext.enable("hello", "1.0.0")
    assert call()["version"] == "1.0.0"
    main = ext.root() / "hello" / "1.0.0" / "main.py"
    main.write_text(main.read_text(encoding="utf-8") + "\n# alterado\n", encoding="utf-8")
    with pytest.raises(OmniError, match="mudou desde a habilitação"):
        call()
    ext.remove("hello")
    assert ext.list_extensions()["extensions"] == [] and Path(out["report"]).is_file()


def test_no_enable_without_terminal_or_through_operations(home, capsys):
    ext.install(str(EXAMPLE))
    assert ext.main(["enable", "hello"]) == 1
    assert not ext.list_extensions()["extensions"][0]["enabled"]
    assert not {"enable", "install", "enable_extension", "install_extension"} & set(ops.FLAT)


@pytest.mark.parametrize("change,match", [
    ({"entry": "../x.py"}, "entry"), ({"entry": "/bin/sh"}, "entry"), ({"command": "rm -rf /"}, "desconhecidos"),
    ({"id": "../a"}, "id"), ({"effects": ["network"]}, "effects"), ({"manifest": 2}, "manifesto"),
    ({"api": 2}, "incompatível"), ({"operations": {}}, "operations"), ({"limits": {"timeout_s": 10**9}}, "timeout_s")])
def test_invalid_manifest(home, tmp_path, change, match):
    with pytest.raises(OmniError, match=match):
        ext.install(str(make(tmp_path, **change)))
    assert ext.list_extensions()["extensions"] == []


def test_symlink_in_extension_is_refused(home, tmp_path):
    d = make(tmp_path)
    (d / "link").symlink_to("/etc/hostname")
    with pytest.raises(OmniError, match="não permitido"):
        ext.install(str(d))


OK = "resp.write_text(json.dumps({'alerts': [], 'lines': 1, 'report': %s}))\n"


@runs
@pytest.mark.parametrize("code,match", [
    ("resp.write_text('nada')\n", "não é JSON"),
    ("", "ausente"),
    ("resp.write_text('{\"alerts\": []}')\n", "exatamente os campos"),
    (OK % "'/etc/hostname'", "fora da pasta"),
    (OK % "'../request.json'", "fora da pasta"),
    ("(out/'r.json').symlink_to('/etc/hostname')\n" + OK % "'r.json'", "fora da pasta"),
    ("(out/'r.sh').write_text('x')\n" + OK % "'r.sh'", "tipo não aceito"),
    ("(out/'r.txt').write_bytes(b'x' * 3_000_000)\n" + OK % "'r.txt'", "falhou"),
    ("print(os.environ.get('SEGREDO'), file=sys.stderr); sys.exit(3)\n", "falhou.*None"),
    ("time.sleep(60)\n", "Timeout"),
    ("x = bytearray(8 * 1024**3)\n", "MemoryError")])
def test_hostile_runs_publish_nothing(home, tmp_path, monkeypatch, code, match):
    monkeypatch.setenv("SEGREDO", "s3cr3t")
    ext.install(str(make(tmp_path, code or "pass\n", limits={"timeout_s": 2, "max_output_mb": 1})))
    ext.enable("hello")
    with pytest.raises(OmniError, match=match):
        call()
    assert not (config().exports_dir / "extensions").exists()
    assert not list((config().cache_dir / "extensions").glob("tmp*"))


SPY = """
import signal, socket
def tried(f):
    try:
        return "CONSEGUIU " + repr(f())[:60]
    except Exception as exc:
        return "negado " + type(exc).__name__
def outside():  # nenhum processo além dos dois do isolamento
    pids = [p for p in os.listdir('/proc') if p.isdigit()]
    if len(pids) <= 3: raise PermissionError
    return pids
found = [tried(lambda: Path(SECRET).read_text()), tried(lambda: [n for n in os.listdir(HOME) if n not in SEEN] or 1 / 0), tried(lambda: socket.create_connection(("127.0.0.1", PORT), 2)),
         tried(lambda: Path(HOME, "novo").write_text("x")), tried(lambda: Path(__file__).write_text("x")), tried(outside)]
(out/'report.json').write_text('{}')
resp.write_text(json.dumps({'alerts': found, 'lines': 1, 'report': 'report.json'}))
"""


@runs
def test_extension_cannot_reach_files_network_or_processes(home, tmp_path):
    import os
    import socket
    import sys
    user = os.path.expanduser("~" + os.environ.get("USER", ""))
    # lá dentro a pasta pessoal só tem o caminho até o Python; nada do que é do usuário aparece
    way = sorted({p.relative_to(user).parts[0] for p in map(Path, (sys.prefix, sys.base_prefix, os.path.realpath(sys.executable))) if p.is_relative_to(user)})
    secret = tmp_path / "segredo.txt"
    secret.write_text("SENHA", encoding="utf-8")
    with socket.create_server(("127.0.0.1", 0)) as server:
        code = SPY.replace("SECRET", repr(str(secret))).replace("HOME", repr(user)).replace("PORT", str(server.getsockname()[1])).replace("SEEN", repr(way))
        ext.install(str(make(tmp_path, code)))
        ext.enable("hello")
        alerts = call()["result"]["alerts"]
    assert len(alerts) == 6
    assert all(a.startswith("negado") for a in alerts), alerts


@runs
def test_typed_and_authorised_inputs(home, tmp_path):
    d = make(tmp_path)
    m = json.loads((d / "extension.json").read_text(encoding="utf-8"))
    m["operations"]["title_check"]["inputs"]["media"] = {"type": "path", "required": False}
    (d / "extension.json").write_text(json.dumps(m), encoding="utf-8")
    ext.install(str(d))
    ext.enable("hello")
    for bad, match in (({"width": "10"}, "integer"), ({"width": True}, "integer"), ({"extra": 1}, "inválidos"),
                       ({"media": "/etc/passwd"}, "autorizados")):
        with pytest.raises(OmniError, match=match):
            call(**bad)


# ------------------------------------------------------------------------------------ revisão
def clip(src: str, ident: str, seconds: float = 2) -> dict:
    return {"id": ident, "src": src, "duration": seconds}


def image(path: Path, colour: str) -> str:
    from PIL import Image
    Image.new("RGB", (64, 64), colour).save(path)
    return str(path)


def project(root: Path) -> tuple[str, str, str]:
    a, b = image(root / "a.png", "red"), image(root / "b.png", "blue")
    projects.create_project("Peça", sources=[a, b], brief={"nota": f"ver {root}/meu plano.txt"})
    projects.save_timeline("Peça", {"video": [clip(a, "a"), clip(b, "b")]}, f"base em {root}/x y")
    review.set_reviewer_role("Peça", "dona", "owner")
    review.set_reviewer_role("Peça", "edu", "editor", by="dona")
    return "Peça", a, b


def test_roles_comments_shift_orphan_and_stale_approval(home):
    p, a, b = project(home("a"))
    c = review.add_comment(p, "edu", "cor forte", 3.0)
    with pytest.raises(OmniError, match="não permite"):
        review.decide_review(p, "edu", "aprovado", 1)
    with pytest.raises(OmniError, match="não permite"):
        review.set_reviewer_role(p, "edu", "owner", by="edu")
    with pytest.raises(OmniError, match="não tem papel"):
        review.add_comment(p, "estranho", "x", 1)
    with pytest.raises(OmniError, match="Conflito"):
        review.decide_review(p, "dona", "aprovado", 7)
    review.decide_review(p, "dona", "aprovado", 1)
    projects.save_timeline(p, {"video": [clip(b, "b")]})
    now = review.list_review(p)
    assert now["approval"] == "pendente" and now["comments"][0]["placement"] == "deslocado"
    assert now["comments"][0]["shift_s"] == -2.0
    projects.save_timeline(p, {"video": [clip(a, "a")]})
    assert review.list_review(p)["comments"][0]["placement"] == "órfão"
    assert review.resolve_comment(p, c["id"], "dona")["status"] == "resolvido"


def test_package_round_trip_other_profile_relink_and_conflict(home, tmp_path):
    root_a = home("a")
    p, a, b = project(root_a)
    package = review.export_package(p)["package"]
    with zipfile.ZipFile(package) as z:
        text = "".join(z.read(n).decode() for n in z.namelist())
    assert str(tmp_path) not in text and "meu plano" not in text and not any("media/" in n for n in z.namelist())

    root_b = home("b")
    assert review.import_package(package)["unlinked_media"] == 2
    moved = [shutil.copy(f, root_b / f"outro {Path(f).name}") for f in (a, b)]
    assert review.relink_media(p, moved)["unlinked_media"] == 0
    review.add_comment(p, "edu", "trocar ordem", 1.0)
    projects.save_timeline(p, {"video": [clip(moved[1], "b"), clip(moved[0], "a")]})
    back = review.export_review(p, "edu")["review"]

    home("a")
    out = review.import_review(p, back)
    assert out == {"comments_added": 1, "decisions_applied": 0, "new_version": 2, "conflicts": []}
    assert projects.load_timeline(p)["video"][0]["src"] == b
    again = review.import_review(p, back)  # repetido: nada duplica, proposta vira conflito guardado
    assert again["comments_added"] == 0 and again["new_version"] is None and again["conflicts"][0]["kind"] == "edição"


def test_stale_review_is_refused_without_losing_work(home):
    p, a, b = project(home("a"))
    package = review.export_package(p, include_media=True)["package"]
    home("b")
    assert review.import_package(package)["unlinked_media"] == 0
    review.set_reviewer_role(p, "rita", "reviewer", by="dona")
    review.add_comment(p, "rita", "ok", 1.0)
    review.decide_review(p, "rita", "aprovado", 1)
    back = review.export_review(p, "rita")["review"]
    home("a")
    projects.save_timeline(p, {"video": [clip(a, "a")]})
    out = review.import_review(p, back)
    assert out["comments_added"] == 1 and out["decisions_applied"] == 0 and out["conflicts"]
    assert review.list_review(p)["approval"] == "pendente"
    assert projects.manifest(p)["timeline_version"] == 2


def rewrite(src: str, dst: Path, add: dict | None = None, change: dict | None = None, link: str = "") -> str:
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dst, "w") as z:
        for n in a.namelist():
            z.writestr(n, json.dumps(change[n]) if change and n in change else a.read(n))
        for n, data in (add or {}).items():
            info = zipfile.ZipInfo(n)
            if n == link:
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(info, data)
    return str(dst)


def test_malicious_packages(home, tmp_path):
    root = home("a")
    p, a, _ = project(root)
    package = review.export_package(p)["package"]
    home("b")
    for i, name in enumerate(("../fora.json", "/tmp/fora.json", "versions/../../x.json", "extension.json",
                              "extensions/hello/main.py", "assets\\x.png")):
        with pytest.raises(OmniError, match="não permitida"):
            review.import_package(rewrite(package, tmp_path / f"{i}.zip", add={name: "{}"}))
    link = "media/" + "0" * 32 + ".png"
    with pytest.raises(OmniError, match="não permitida"):
        review.import_package(rewrite(package, tmp_path / "l.zip", add={link: "/etc/passwd"}, link=link))
    with pytest.raises(OmniError, match="hash"):
        review.import_package(rewrite(package, tmp_path / "h.zip", add={link: "falso"}))
    with pytest.raises(OmniError, match="fora do pacote"):
        review.import_package(rewrite(package, tmp_path / "s.zip",
                                      change={"versions/v001.json": {"timeline": {"video": [{"src": a}]}}}))
    with pytest.raises(OmniError, match="incompatível"):
        review.import_package(rewrite(package, tmp_path / "v.zip", change={"package.json": {"package": 9}}))
    assert projects.list_projects() == [] and not list((config().studio_dir / "Projects").iterdir())
    assert not (tmp_path / "fora.json").exists()
