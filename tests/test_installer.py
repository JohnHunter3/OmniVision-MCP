"""Instalação própria: nada entra em uso sem hash conferido e autoteste, e uma falha não toca na versão em uso."""

import hashlib
import json

import pytest

from omnivision import clients, host, installer
from omnivision.core import OmniError, config


@pytest.fixture
def app(isolated, monkeypatch, tmp_path):
    """Pasta própria e um `uv` de mentira: cria a versão sem rede. `broken` diz quais falham no autoteste."""
    monkeypatch.setattr(installer, "root", lambda: tmp_path / "app")
    monkeypatch.setattr(installer, "_uv", lambda: "uv")
    monkeypatch.setattr(installer, "_lock_of", lambda wheel, folder: None)
    monkeypatch.setattr(host, "expose", lambda program: "")
    broken, unusable = set(), set()

    def run(cmd, timeout=0):
        if cmd[1:2] == ["venv"]:
            exe = host.venv_python(tmp_path / cmd[-1])
            exe.parent.mkdir(parents=True)
            exe.touch()
        elif cmd[-1] == "selftest" and any(f"/{v}/" in cmd[0].replace("\\", "/") for v in broken):
            raise OmniError("autoteste falhou")
        elif cmd[-1] == "--version" and (tmp_path / "app/current").resolve().name in unusable:
            raise OmniError("não abriu")
    monkeypatch.setattr(installer, "_run", run)

    def wheel(version, content=b"x"):
        f = tmp_path / f"omnivision_mcp-{version}-py3-none-any.whl"
        f.write_bytes(content)
        return f
    return wheel, broken, unusable


def test_update_failure_and_rollback(app):
    wheel, broken, unusable = app
    quiet = lambda msg: None
    installer.install(wheel("6.0.0"), quiet)
    assert installer.install(wheel("6.1.0"), quiet)["previous"] == "6.0.0" and installer.current() == "6.1.0"
    broken.add("6.2.0")
    with pytest.raises(OmniError, match="autoteste"):
        installer.install(wheel("6.2.0"), quiet)
    assert installer.current() == "6.1.0" and installer.installed() == ["6.0.0", "6.1.0"]
    unusable.add("6.3.0")
    with pytest.raises(OmniError, match="6.1.0 continua em uso"):
        installer.install(wheel("6.3.0"), quiet)
    assert installer.current() == "6.1.0"
    assert installer.rollback(say=quiet)["version"] == "6.0.0" == installer.current()
    with pytest.raises(OmniError, match="Não há versão"):
        installer.rollback(say=quiet)


def test_same_version_with_other_content_is_refused_and_old_versions_leave(app):
    wheel, *_ = app
    quiet = lambda msg: None
    for v in ("6.0.0", "6.0.1", "6.0.2", "6.0.10"):
        installer.install(wheel(v), quiet)
    assert installer.installed() == ["6.0.1", "6.0.2", "6.0.10"]
    with pytest.raises(OmniError, match="outro conteúdo"):
        installer.install(wheel("6.0.10", b"trocado"), quiet)
    with pytest.raises(OmniError, match="Não é um pacote"):
        installer.build(wheel("6.0.10").with_name("outro.whl"), quiet)


def test_version_order():
    order = ["5.0.0", "6.0.0a1", "6.0.0b2", "6.0.0rc1", "6.0.0", "6.0.2", "6.0.10"]
    assert sorted(reversed(order), key=installer._key) == order


def _release(monkeypatch, body: bytes, **change):
    name = "omnivision_mcp-9.0.0-py3-none-any.whl"
    asset = {"name": name, "digest": "sha256:" + hashlib.sha256(b"bom").hexdigest(),
             "browser_download_url": f"https://github.com/{installer.REPO}/releases/download/v9.0.0/{name}"} | change
    real = installer._fetch
    monkeypatch.setattr(installer, "_fetch", lambda url, limit: json.dumps({"tag_name": "v9.0.0", "assets": [asset]}).encode()
                        if url == installer.LATEST else body if url.startswith(f"https://github.com/{installer.REPO}/") else real(url, limit))


def test_downloaded_package_must_match_the_published_hash(app, monkeypatch):
    _release(monkeypatch, b"adulterado")
    with pytest.raises(OmniError, match="SHA-256"):
        installer.update(say=lambda m: None)
    _release(monkeypatch, b"bom", digest=None)
    with pytest.raises(OmniError, match="não traz o SHA-256"):
        installer.update(say=lambda m: None)
    _release(monkeypatch, b"bom", browser_download_url="https://exemplo.invalid/pacote.whl")
    with pytest.raises(OmniError, match="Endereço de atualização inesperado"):
        installer.update(say=lambda m: None)
    assert installer.installed() == []
    _release(monkeypatch, b"bom")
    monkeypatch.setattr(installer, "_attested", lambda wheel, say: None)
    assert installer.update(say=lambda m: None)["version"] == "9.0.0" == installer.current()
    assert installer.update(say=lambda m: None) == {"version": "9.0.0", "updated": False}


def test_agent_configuration_is_merged_backed_up_and_never_guessed(isolated, monkeypatch, tmp_path):
    monkeypatch.setattr(clients, "command", lambda: ["/x/omnivision", "serve"])
    file = tmp_path / "agente/config.json"
    assert clients._json_file(file, False) == "não instalado"
    file.parent.mkdir()
    file.write_text('{"mcpServers": {"outro": {"command": "y"}}, "tema": "escuro"}', encoding="utf-8")
    assert clients._json_file(file, False).startswith("registrado") and clients._json_file(file, False) == "já registrado"
    data = json.loads(file.read_text(encoding="utf-8"))
    assert data["tema"] == "escuro" and data["mcpServers"]["outro"] == {"command": "y"}
    assert any((config().data_dir / "backups/clients").iterdir())
    assert clients._json_file(file, True) == "removido" and list(json.loads(file.read_text(encoding="utf-8"))["mcpServers"]) == ["outro"]
    file.write_text("{ quebrado", encoding="utf-8")
    assert "ilegível" in clients._json_file(file, False) and file.read_text(encoding="utf-8") == "{ quebrado"


def test_selftest_leaves_the_user_database_alone(isolated):
    from omnivision import store
    with store.db():
        pass
    before = store.path().read_bytes()
    assert installer.selftest()["ok"] and store.path().read_bytes() == before
