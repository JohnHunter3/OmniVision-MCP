"""Prova da instalação própria em qualquer sistema, numa pasta pessoal temporária: instala, atualiza, recebe uma versão quebrada,
volta e remove. Precisa do uv e de rede (ou do cache do uv). Uso: python scripts/check_install.py
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINDOWS = sys.platform == "win32"
BREAK = 'raise RuntimeError("versão quebrada de propósito")\n'


def wheel(work: Path, version: str, broken: bool = False) -> Path:
    src = work / f"src-{version}"
    shutil.copytree(ROOT, src, ignore=shutil.ignore_patterns(".git", ".venv", ".claude", "__pycache__", ".pytest_cache", "dist", ".mypy_cache", ".ruff_cache"))
    init = src / "src/omnivision/__init__.py"
    init.write_text("\n".join(f'__version__ = "{version}"' if line.startswith("__version__") else line
                              for line in init.read_text(encoding="utf-8").splitlines()) + "\n", encoding="utf-8")
    if broken:
        with (src / "src/omnivision/server.py").open("a", encoding="utf-8") as fh:
            fh.write(BREAK)
    subprocess.run(["uv", "build", "-q", "--wheel", "-o", str(work / "dist"), str(src)], check=True)
    return work / "dist" / f"omnivision_mcp-{version}-py3-none-any.whl"


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="omni instalação ") as tmp:
        work, home = Path(tmp), Path(tmp) / "casa"
        (home / ".cursor").mkdir(parents=True)
        (home / ".cursor/mcp.json").write_text('{"mcpServers": {"outro": {"command": "x"}}}', encoding="utf-8")
        cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True, check=True, encoding="utf-8").stdout.strip()
        python = subprocess.run(["uv", "python", "dir"], capture_output=True, text=True, check=True, encoding="utf-8").stdout.strip()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("XDG_", "OMNIVISION_", "PYTHON"))}
        env |= {"HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "Local"), "APPDATA": str(home / "Roaming"),
                "UV_CACHE_DIR": cache, "UV_PYTHON_INSTALL_DIR": python, "OMNIVISION_NO_PATH": "1"}

        def call(*cmd, ok: bool = True) -> str:
            r = subprocess.run([str(c) for c in cmd], env=env, cwd=home, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=900)
            if (r.returncode == 0) != ok:
                raise SystemExit(f"FALHOU (código {r.returncode}): {' '.join(map(str, cmd))}\n{r.stdout[-1500:]}\n{r.stderr[-3000:]}")
            return r.stdout + r.stderr

        first, second, bad = wheel(work, "6.90.1"), wheel(work, "6.90.2"), wheel(work, "6.90.3", broken=True)
        out = call("uvx", "-q", "--from", first, "omnivision", "install", "--wheel", first)
        program = Path(json.loads(out[out.index("{"):out.index("}") + 1])["program"])
        assert "6.90.1" in call(program, "--version")
        print("ok  instalação com um comando")
        servers = json.loads((home / ".cursor/mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        assert servers["outro"] == {"command": "x"} and servers["omnivision"]["command"] == str(program)
        print("ok  agente registrado sem mexer no que já havia")
        call(program, "install", "--no-clients", "--wheel", second)
        assert "6.90.2" in call(program, "--version")
        print("ok  atualização, com o mesmo endereço para os agentes")
        said = call(program, "install", "--no-clients", "--wheel", bad, ok=False)
        assert "quebrada" in said and "6.90.2" in call(program, "--version"), said
        print("ok  versão quebrada recusada; a anterior continua em uso")
        call(program, "rollback")
        assert "6.90.1" in call(program, "--version")
        print("ok  volta para a versão anterior")
        # pelo Python da própria versão o Windows não deixa apagar o que está aberto: remove por uma cópia de fora
        call("uvx", "-q", "--from", first, "omnivision", "uninstall")
        assert not program.exists() and "omnivision" not in json.loads((home / ".cursor/mcp.json").read_text(encoding="utf-8"))["mcpServers"]
        assert any(home.rglob("studio.db"))
        print("ok  remoção, com os dados preservados")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
