"""Registra o OmniVision nos agentes de IA instalados, sem mexer no que já estava configurado.

Claude Code e Codex têm comando próprio para isso; Claude Desktop e Cursor leem um JSON. Antes de gravar um JSON o arquivo
original é copiado, e um arquivo que não dá para ler não é tocado. Nenhum agente é executado para fazer inferência.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path
from typing import Callable

from . import host
from .core import OmniError, config, write_atomic

Say = Callable[[str], None]
SKILLS = ("omnivision-analysis", "omnivision-studio")


def command() -> list[str]:
    """O que o agente executa: a versão em uso da instalação própria, ou o comando desta instalação."""
    from . import installer
    if installer.current():
        return [str(installer.program()), "serve"]
    found = shutil.which("omnivision")
    if not found:
        raise OmniError("O comando 'omnivision' não está no PATH. Rode 'omnivision install' primeiro.")
    return [found, "serve"]


def _json_file(path: Path, remove: bool) -> str:
    if not path.parent.is_dir():
        return "não instalado"
    if not path.is_file() and remove:
        return "não registrado"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() and path.stat().st_size else {}
        servers = data.setdefault("mcpServers", {})
        if not isinstance(servers, dict):
            raise ValueError
    except (ValueError, AttributeError):
        return f"configuração ilegível, não alterada: {path}"
    if remove and "omnivision" not in servers:
        return "não registrado"
    before = json.dumps(data, sort_keys=True)
    if remove:
        del servers["omnivision"]
    else:
        program, *args = command()
        servers["omnivision"] = {**servers.get("omnivision", {}), "command": program, "args": args}
    if json.dumps(data, sort_keys=True) == before:
        return "já registrado"
    if path.is_file():
        folder = config().data_dir / "backups" / "clients"
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        shutil.copy2(path, folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{path.name}")
    write_atomic(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    return "removido" if remove else "registrado (reinicie o aplicativo)"


def _cli(name: str, scope: list[str], remove: bool) -> str:
    exe = shutil.which(name)
    if not exe:
        return "não instalado"
    call = lambda *args: subprocess.run([exe, "mcp", *args], stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                                        errors="replace", timeout=90)
    had = call("remove", *scope, "omnivision").returncode == 0
    if remove:
        return "removido" if had else "não registrado"
    r = call("add", *scope, "omnivision", "--", *command())
    return "registrado" if r.returncode == 0 else f"falhou: {(r.stderr or r.stdout).strip()[-200:]}"


CLIENTS: dict[str, Callable[[bool], str]] = {
    "Claude Code": lambda remove: _cli("claude", ["--scope", "user"], remove),
    "Claude Desktop": lambda remove: _json_file(host.user_config("Claude") / "claude_desktop_config.json", remove),
    "Codex": lambda remove: _cli("codex", [], remove),
    "Cursor": lambda remove: _json_file(Path.home() / ".cursor/mcp.json", remove),
}


def _skill_source(name: str) -> Path | None:
    here = Path(__file__).resolve()
    return next((p for p in (here.parent / "skills" / name, here.parents[2] / "skills" / name) if (p / "SKILL.md").is_file()), None)


def skills(remove: bool) -> str:
    """Cópia, não link: a pasta da versão antiga pode sumir depois de uma atualização."""
    done = []
    for base in (Path.home() / ".claude/skills", Path.home() / ".agents/skills"):
        if not base.parent.is_dir():
            continue
        for name in SKILLS:
            target, source = base / name, _skill_source(name)
            ours = target.is_symlink() or (target / ".omnivision").is_file()
            if target.exists() and not ours:
                done.append(f"{target} é de outra origem, mantida")
                continue
            if target.is_symlink():
                target.unlink()
            elif target.is_dir():
                shutil.rmtree(target)
            if not remove and source:
                shutil.copytree(source, target)
                (target / ".omnivision").write_text("copiada pelo OmniVision; é substituída nas atualizações\n", encoding="utf-8")
        done.append(f"{base}: {'removidas' if remove else 'instaladas'}")
    return "; ".join(done) or "nenhum agente com pasta de skills"


def apply(remove: bool = False, say: Say = print) -> dict:
    result = {}
    for name, step in (*CLIENTS.items(), ("Skills", skills)):
        try:
            result[name] = step(remove)
        except (OSError, OmniError, subprocess.TimeoutExpired) as exc:
            result[name] = f"falhou: {exc}"
        say(f"  {name}: {result[name]}")
    return result
