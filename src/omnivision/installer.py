"""Instalação própria, igual em Linux, Windows e macOS: cada versão fica na sua pasta e só entra em uso se passar no autoteste.

    data_dir/app/versions/<versão>/   ambiente Python completo daquela versão (install.json é gravado por último)
    data_dir/app/current              aponta para a versão em uso; é o que os agentes de IA chamam

Atualizar baixa o pacote da página de lançamentos, confere o SHA-256, monta a versão nova ao lado, testa e só então troca o
apontador. Se algo falhar, a versão em uso não foi tocada. `rollback` volta à anterior. Projetos, preferências e modelos ficam
fora de `app` e nunca são apagados aqui.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import __version__, host
from .core import OmniError, config, file_lock, log, write_atomic

REPO = "JohnHunter3/OmniVision-MCP"
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
KEEP = 2  # versões guardadas além da que está em uso
VERSION = re.compile(r"\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?")
WHEEL = re.compile(rf"omnivision_mcp-({VERSION.pattern})-py3-none-any\.whl")
MAX_WHEEL = 50 * 1024**2
Say = Callable[[str], None]


def root() -> Path:
    return config().data_dir / "app"


def _key(version: str) -> tuple:
    """6.0.0b2 < 6.0.0rc1 < 6.0.0 < 6.0.1"""
    numbers, stage, n = re.fullmatch(r"(\d+\.\d+\.\d+)(a|b|rc)?(\d+)?", version).groups()  # type: ignore[union-attr]
    return (*map(int, numbers.split(".")), {"a": 0, "b": 1, "rc": 2, None: 3}[stage], int(n or 0))


def installed() -> list[str]:
    """Versões completas, da mais antiga para a mais nova. Uma instalação interrompida não aparece."""
    found = [f.parent.name for f in (root() / "versions").glob("*/install.json") if VERSION.fullmatch(f.parent.name)]
    return sorted(found, key=_key)


def current() -> str | None:
    pointer = root() / "current"
    name = pointer.resolve().name if pointer.exists() else ""
    return name if name in installed() else None


def program(base: Path | None = None) -> Path:
    """O executável que os agentes chamam. Passa pelo apontador: continua valendo depois de atualizar."""
    return host.venv_python((base or root() / "current") / "venv").with_name("omnivision" + host.EXE)


def _uv() -> str:
    if found := shutil.which("uv"):
        return found
    raise OmniError(f"O instalador usa o uv, que cuida do Python. Instale com: {host.install_hint('uv')}")


def _run(cmd: list[str], timeout: float = 1800) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    if r.returncode:
        tail = " | ".join((r.stderr or r.stdout).strip().splitlines()[-4:])
        raise OmniError(f"{Path(cmd[0]).name} falhou: {tail[-600:]}")
    return r


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


# ------------------------------------------------------------------------------- montar e testar
def _test(base: Path) -> None:
    """Autoteste da versão, no Python dela."""
    _run([str(host.venv_python(base / "venv")), "-m", "omnivision.cli", "selftest"], timeout=300)


def build(wheel: Path, say: Say = print) -> str:
    """Monta e testa a versão do pacote, sem colocá-la em uso."""
    named = WHEEL.fullmatch(wheel.name)
    if not named or not wheel.is_file():
        raise OmniError(f"Não é um pacote do OmniVision: {wheel.name}")
    version, uv = named[1], _uv()
    base = root() / "versions" / version
    if (base / "install.json").is_file():
        same = json.loads((base / "install.json").read_text(encoding="utf-8")).get("sha256") == sha256(wheel)
        if same:
            _test(base)
            return version
        raise OmniError(f"A versão {version} já está instalada com outro conteúdo; nada foi alterado.")
    shutil.rmtree(base, ignore_errors=True)  # sobra de uma instalação interrompida: nunca chegou a ser usada
    base.mkdir(parents=True)
    try:
        say(f"Montando a versão {version}...")
        python = str(host.venv_python(base / "venv"))
        _run([uv, "venv", "--quiet", "--python", "3.13", str(base / "venv")])
        with tempfile.TemporaryDirectory(dir=config().data_dir) as tmp:
            lock = _lock_of(wheel, Path(tmp))
            if lock:  # dependências exatas, cada arquivo conferido por hash
                _run([uv, "pip", "install", "--quiet", "--python", python, "--require-hashes", "-r", str(lock)])
            _run([uv, "pip", "install", "--quiet", "--python", python, *(["--no-deps"] if lock else []), str(wheel)])
        say("Testando a versão nova...")
        _test(base)
        write_atomic(base / "install.json", json.dumps({"version": version, "sha256": sha256(wheel), "at": time.strftime("%Y-%m-%dT%H:%M:%S")}))
    except BaseException:
        shutil.rmtree(base, ignore_errors=True)
        raise
    return version


def _lock_of(wheel: Path, folder: Path) -> Path | None:
    import zipfile
    with zipfile.ZipFile(wheel) as z:
        if "omnivision/runtime.lock" not in z.namelist():
            return None
        (folder / "runtime.lock").write_bytes(z.read("omnivision/runtime.lock"))
    return folder / "runtime.lock"


def switch(version: str) -> None:
    """Põe a versão em uso; se ela falhar pelo apontador, volta à que estava."""
    before = current()
    host.repoint(root() / "current", root() / "versions" / version)
    try:
        _run([str(program()), "--version"], timeout=120)
    except (OmniError, OSError, subprocess.TimeoutExpired) as exc:
        if before:
            host.repoint(root() / "current", root() / "versions" / before)
        raise OmniError(f"A versão {version} não abriu; {'a ' + before + ' continua em uso' if before else 'nada ficou em uso'}.") from exc


def _prune(keep: str) -> None:
    others = [v for v in installed() if v != keep]
    for old in others[:-KEEP]:
        shutil.rmtree(root() / "versions" / old, ignore_errors=True)


def install(wheel: Path, say: Say = print) -> dict:
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(config().data_dir / "app.lock"):
        before = current()
        if before:  # projetos e preferências de quem já usa
            from .store import backup
            backup("antes-de-atualizar")
        version = build(wheel, say)
        switch(version)
        _prune(version)
    launcher = host.expose(program())
    say(f"OmniVision {version} em uso." + (f" Comando: {launcher}" if launcher else ""))
    return {"version": version, "previous": before, "program": str(program())}


def rollback(version: str = "", say: Say = print) -> dict:
    with file_lock(config().data_dir / "app.lock"):
        now = current()
        older = [v for v in installed() if v != now and (not now or _key(v) < _key(now))]
        target = version or (older[-1] if older else "")
        if not target or target not in installed():
            raise OmniError(f"Não há versão para voltar. Instaladas: {', '.join(installed()) or 'nenhuma'}.")
        _test(root() / "versions" / target)
        switch(target)
    say(f"OmniVision voltou para {target}.")
    return {"version": target, "previous": now}


# -------------------------------------------------------------------------------------- atualizar
def _fetch(url: str, limit: int) -> bytes:
    if not url.startswith(("https://api.github.com/repos/" + REPO, f"https://github.com/{REPO}/releases/download/")):
        raise OmniError("Endereço de atualização inesperado; nada foi baixado.")
    request = urllib.request.Request(url, headers={"Accept": "application/octet-stream, application/json", "User-Agent": "omnivision"})
    try:
        with urllib.request.urlopen(request, timeout=60) as r:
            data = r.read(limit + 1)
    except (OSError, urllib.error.URLError) as exc:
        raise OmniError(f"Não foi possível consultar as versões ({type(exc).__name__}). A versão atual continua em uso.") from exc
    if len(data) > limit:
        raise OmniError("Arquivo de atualização maior que o esperado; nada foi instalado.")
    return data


def available() -> dict:
    """Última versão publicada: {version, url, sha256, name}."""
    info = json.loads(_fetch(LATEST, 5 * 1024**2))
    for asset in info.get("assets", []):
        if (m := WHEEL.fullmatch(asset.get("name", ""))) and info.get("tag_name") == f"v{m[1]}":
            digest = str(asset.get("digest") or "")
            if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
                raise OmniError("A versão publicada não traz o SHA-256; nada foi baixado.")
            return {"version": m[1], "url": asset["browser_download_url"], "sha256": digest[7:], "name": asset["name"]}
    raise OmniError("A última publicação não tem um pacote instalável.")


def _attested(wheel: Path, say: Say) -> None:
    """Com o GitHub CLI presente, confere também que o pacote saiu do nosso fluxo de publicação."""
    gh = shutil.which("gh")
    if not gh:
        say("Origem conferida por SHA-256. (Com o GitHub CLI instalado, a assinatura de origem também é conferida.)")
        return
    r = subprocess.run([gh, "attestation", "verify", str(wheel), "--repo", REPO], stdin=subprocess.DEVNULL, capture_output=True, timeout=120)
    if r.returncode == 0:
        say("Assinatura de origem conferida.")
    else:  # sem login ou sem rede não é prova de fraude; o SHA-256 já conferiu
        log().warning("atestado não conferido: %s", r.stderr[-300:].decode(errors="replace"))
        say("A assinatura de origem não pôde ser conferida (o GitHub CLI pede login); o SHA-256 confere.")


def update(check_only: bool = False, first: bool = False, say: Say = print) -> dict:
    """`first`: primeira instalação, feita por uma cópia temporária (uvx) que pode já ser a última versão."""
    new, now = available(), current() or ("0.0.0" if first else __version__)
    if _key(new["version"]) <= _key(now):
        say(f"OmniVision {now} já é a versão mais nova.")
        return {"version": now, "updated": False}
    if check_only:
        say(f"Há uma versão nova: {new['version']} (em uso: {now}). Rode: omnivision update")
        return {"version": now, "available": new["version"], "updated": False}
    say(f"Baixando {new['version']}...")
    with tempfile.TemporaryDirectory(dir=config().cache_dir) as tmp:
        wheel = Path(tmp) / new["name"]
        wheel.write_bytes(_fetch(new["url"], MAX_WHEEL))
        if sha256(wheel) != new["sha256"]:
            raise OmniError("O pacote baixado não confere com o publicado (SHA-256); nada foi instalado.")
        _attested(wheel, say)
        return install(wheel, say) | {"updated": True}


def uninstall(say: Say = print) -> dict:
    """Tira o programa. Projetos, preferências, modelos e backups ficam."""
    from . import clients
    clients.apply(remove=True, say=say)
    host.unexpose(program())
    host.remove_link(root() / "current")
    shutil.rmtree(root(), ignore_errors=True)
    left = root().exists()
    say(f"Programa removido. Seus dados continuam em {config().data_dir} e {config().studio_dir}."
        + (" Alguns arquivos estavam em uso; apague a pasta 'app' depois de fechar os agentes." if left else ""))
    return {"removed": not left, "kept": [str(config().data_dir), str(config().studio_dir)]}


# -------------------------------------------------------------------------------------- autoteste
def selftest() -> dict:
    """O mínimo para confiar numa versão: tudo importa, os bancos abrem (numa cópia) e o servidor lista as ferramentas."""
    import asyncio
    import sqlite3

    from . import ops, server, store
    done = [f"{len(ops.FLAT)} operações"]
    data = config().data_dir / "studio.db"
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / "studio.db"
        if data.is_file():
            source, target = sqlite3.connect(f"{data.as_uri()}?mode=ro", uri=True), sqlite3.connect(copy)
            with target:
                source.backup(target)
            source.close()
            target.close()
        con = sqlite3.connect(copy, isolation_level=None)
        try:
            con.row_factory = sqlite3.Row
            store._migrate(con, keep_copy=False)
            if con.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise OmniError("O banco do estúdio está corrompido.")
        finally:
            con.close()
    done.append("banco aberto numa cópia" if data.is_file() else "banco novo")
    tools = asyncio.run(server.mcp.list_tools())
    if len(tools) < 10:
        raise OmniError(f"O servidor só listou {len(tools)} ferramentas.")
    return {"ok": True, "version": __version__, "checked": [*done, f"{len(tools)} ferramentas MCP"]}
