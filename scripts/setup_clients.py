#!/usr/bin/env python3
"""Registra (ou remove com --remove) o OmniVision no Claude Code, Claude Desktop e Codex.

Faz backup antes de qualquer alteração e preserva os servidores já existentes.
Não executa nenhuma inferência em cliente algum.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HOME = Path.home()
ROOT = Path(__file__).resolve().parents[1]
WRAPPER = HOME / ".local/bin/omnivision"
SKILLS = [ROOT / "skills" / n for n in ("omnivision-analysis", "omnivision-studio")]
BACKUPS = HOME / ".local/share/omnivision/backups"
DESKTOP = HOME / ".config/Claude/claude_desktop_config.json"
CODEX = HOME / ".codex/config.toml"
FILES = [DESKTOP, CODEX, HOME / ".claude.json", HOME / ".claude/CLAUDE.md", HOME / ".codex/AGENTS.md"]
MARK = "<!-- omnivision -->"
POINTER = (f"\n{MARK}\n## OmniVision (vídeo, áudio e criação local)\n"
           "- Recebeu ou foi citado um arquivo de vídeo/áudio para analisar: use o MCP `omnivision` "
           "(skill `omnivision-analysis`), sem esperar o usuário pedir pela ferramenta.\n"
           "- Pedido para criar, editar, legendar, animar, narrar, compor, desenhar peça gráfica ou cortar vídeo: "
           "mesmo MCP (skill `omnivision-studio`). Pedido completo: `produce_video`; tarefa específica: `list_operations` e `run_operation`.\n"
           "- O usuário disse do que gostou ou não num trabalho: registre com `creative_memory`.\n"
           "- Tudo roda localmente. Nunca publicar, enviar mídia a serviços externos ou alterar originais.\n"
           f"{MARK}\n")


def backup() -> Path:
    dest = BACKUPS / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True, mode=0o700)
    manifest = {}
    for i, f in enumerate(FILES):
        if f.is_file():
            shutil.copy2(f, dest / f"{i}-{f.name}")
            manifest[f"{i}-{f.name}"] = str(f)
    (dest / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(f"backup: {dest}")
    return dest


def desktop(remove: bool) -> None:
    if not DESKTOP.parent.is_dir():
        print("Claude Desktop: não instalado")
        return
    data = json.loads(DESKTOP.read_text(encoding="utf-8")) if DESKTOP.is_file() else {}
    servers = data.setdefault("mcpServers", {})
    if remove:
        servers.pop("omnivision", None)
    else:
        servers["omnivision"] = {"command": str(WRAPPER), "args": ["serve"]}
    tmp = DESKTOP.with_suffix(".tmp-omnivision")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    os.chmod(tmp, DESKTOP.stat().st_mode if DESKTOP.is_file() else 0o600)
    tmp.replace(DESKTOP)
    print(f"Claude Desktop: {'removido' if remove else 'registrado'} (reinicie o aplicativo)")


def claude_code(remove: bool) -> None:
    if not shutil.which("claude"):
        print("Claude Code: não instalado")
        return
    subprocess.run(["claude", "mcp", "remove", "--scope", "user", "omnivision"], capture_output=True)
    if not remove:
        subprocess.run(["claude", "mcp", "add", "--scope", "user", "omnivision", "--", str(WRAPPER),
                        "serve"], check=True)
    print(f"Claude Code: {'removido' if remove else 'registrado'}")


def codex(remove: bool) -> None:
    if not shutil.which("codex"):
        print("Codex: não instalado")
        return
    subprocess.run(["codex", "mcp", "remove", "omnivision"], capture_output=True)
    if not remove:
        subprocess.run(["codex", "mcp", "add", "omnivision", "--", str(WRAPPER), "serve"], check=True)
        # análises longas passam do tempo padrão de 60 s
        text = CODEX.read_text(encoding="utf-8")
        header = "[mcp_servers.omnivision]\n"
        if header in text:
            CODEX.write_text(text.replace(header, header + "startup_timeout_sec = 30\n"
                                          "tool_timeout_sec = 900\n", 1), encoding="utf-8")
    print(f"Codex: {'removido' if remove else 'registrado'}")


def _without_block(text: str) -> str:
    """Tira só o nosso bloco; o resto do arquivo do usuário fica intacto."""
    head, _, rest = text.partition(f"\n{MARK}\n")
    return head + rest.partition(f"{MARK}\n")[2]


def skills(remove: bool) -> None:
    for base in (HOME / ".claude/skills", HOME / ".agents/skills"):
        for source in SKILLS:
            link = base / source.name
            if link.is_symlink():
                link.unlink()
            if not remove:
                base.mkdir(parents=True, exist_ok=True)
                if link.exists():
                    print(f"skill: {link} já existe e não é um link; mantido")
                    continue
                link.symlink_to(source)
    for doc in (HOME / ".claude/CLAUDE.md", HOME / ".codex/AGENTS.md"):
        text = doc.read_text(encoding="utf-8") if doc.is_file() else ""
        if text.count(MARK) == 1:
            print(f"{doc}: bloco do OmniVision incompleto; não mexi")
        elif remove and MARK in text:
            doc.write_text(_without_block(text), encoding="utf-8")
        elif not remove and doc.is_file():
            if MARK not in text:
                doc.write_text(text.rstrip("\n") + "\n" + POINTER, encoding="utf-8")
            elif POINTER not in text:  # troca o bloco no mesmo lugar
                head, _, rest = text.partition(f"\n{MARK}\n")
                doc.write_text(head + POINTER + rest.partition(f"{MARK}\n")[2], encoding="utf-8")
    print(f"skills omnivision-analysis e omnivision-studio: {'removidas' if remove else 'instaladas (Claude e Codex)'}")


if __name__ == "__main__":
    remove = "--remove" in sys.argv
    if not remove and not WRAPPER.exists():
        sys.exit(f"{WRAPPER} não existe; rode scripts/install.sh primeiro.")
    backup()
    steps = [skills] if "--only-skills" in sys.argv else [claude_code, desktop, codex, skills]
    for step in steps:
        step(remove)
