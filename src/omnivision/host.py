"""Tudo o que muda de um sistema operacional para outro: pastas, travas, processos, memória, links e fontes.

Nenhum outro módulo pergunta em qual sistema está nem usa fcntl, msvcrt, resource, /proc ou killpg; o teste
`tests/test_host.py` garante isso. Quem precisar de um comportamento novo por sistema acrescenta uma função aqui.
"""

from __future__ import annotations

import contextlib
import functools
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import IO, Any

import psutil

WINDOWS, MACOS, LINUX = sys.platform == "win32", sys.platform == "darwin", sys.platform.startswith("linux")
NAME = "Windows" if WINDOWS else "macOS" if MACOS else "Linux"
EXE = ".exe" if WINDOWS else ""


# --------------------------------------------------------------------------------- pastas
def _base(kind: str) -> Path:
    home = Path.home()
    if WINDOWS:
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData/Local")
        return Path(os.environ.get("APPDATA") or home / "AppData/Roaming") if kind == "config" else local
    if MACOS:
        return home / ("Library/Caches" if kind == "cache" else "Library/Application Support")
    return home / {"cache": ".cache", "data": ".local/share", "config": ".config"}[kind]


def app_dir(kind: str) -> Path:
    """Pasta do OmniVision para `cache`, `data` ou `config`. XDG_*_HOME vale em qualquer sistema (testes e isolamento)."""
    if xdg := os.environ.get(f"XDG_{kind.upper()}_HOME"):
        return Path(xdg) / "omnivision"
    # no Windows cache e dados dividem a mesma raiz (LOCALAPPDATA); no macOS, dados e configuração
    leaf = {"cache": "cache", "data": "data"}.get(kind, "") if WINDOWS else ""
    return _base(kind) / "omnivision" / leaf


def user_config(name: str) -> Path:
    """Configuração de outro programa do usuário, na pasta padrão do sistema."""
    return _base("config") / name


def temp_dir() -> Path:
    return Path(tempfile.gettempdir()) if WINDOWS or MACOS else Path("/tmp")


def private_dirs() -> list[Path]:
    """Credenciais e chaves: nunca lidas, mesmo dentro de uma pasta autorizada."""
    home = Path.home()
    out = [home / p for p in (".ssh", ".gnupg", ".aws", ".azure", ".config/gh", ".config/gcloud", ".kube", ".docker",
                              ".local/share/keyrings")]
    if WINDOWS:
        roaming, local = _base("config"), _base("data")
        out += [roaming / p for p in ("gnupg", "gcloud", "GitHub CLI", "Microsoft/Credentials", "Microsoft/Protect",
                                      "Microsoft/Crypto")]
        out += [local / p for p in ("Microsoft/Credentials", "Microsoft/Vault")]
    if MACOS:
        out += [home / "Library/Keychains"]
    return out


def is_network_path(path: str) -> bool:
    r"""No Windows, abrir \\servidor\pasta já envia a credencial do usuário para esse servidor: recusar antes de tocar."""
    return WINDOWS and path.lstrip()[:2].replace("/", "\\") == "\\\\"


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if WINDOWS else "bin/python")


# --------------------------------------------------------------------------------- travas
def try_lock(fh: IO[Any]) -> bool:
    """Trava exclusiva entre processos, sem esperar. O sistema a libera se o processo morrer."""
    try:
        if sys.platform == "win32":
            import msvcrt
            os.lseek(fh.fileno(), 0, os.SEEK_SET)  # a trava do Windows vale para o byte na posição atual
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


def unlock(fh: IO[Any]) -> None:
    if sys.platform == "win32":
        import msvcrt
        os.lseek(fh.fileno(), 0, os.SEEK_SET)
        msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fh, fcntl.LOCK_UN)


# ------------------------------------------------------------------------------- processos
def own_group() -> dict[str, Any]:
    """Argumentos do Popen para um processo que `kill_tree` encerra junto com os filhos (e que não abre janela)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW}
    return {"start_new_session": True}


def kill_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        with contextlib.suppress(psutil.Error):
            for child in psutil.Process(proc.pid).children(recursive=True):
                with contextlib.suppress(psutil.Error):
                    child.kill()
        with contextlib.suppress(OSError):
            proc.kill()
    else:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
    proc.wait()


def start_background(cmd: list[str], out: IO[Any]) -> None:
    """Processo que continua depois que este programa fecha."""
    args: dict[str, Any] = {"stdin": subprocess.DEVNULL, "stdout": out, "stderr": out, "cwd": Path(sys.executable).anchor}
    if sys.platform == "win32":
        flags = own_group()["creationflags"]
        with contextlib.suppress(OSError):  # alguns clientes prendem os filhos num job; nem todos deixam sair dele
            subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **args)
            return
        subprocess.Popen(cmd, creationflags=flags, **args)
    else:
        subprocess.Popen(cmd, start_new_session=True, **args)


def command_line(pid: int) -> str:
    """Linha de comando de um processo vivo; vazia se ele não existe ou não pode ser lido."""
    try:
        return " ".join(psutil.Process(pid).cmdline())
    except (psutil.Error, OSError):
        return ""


@functools.lru_cache(maxsize=1)
def sandbox_problem() -> str:
    """Vazio quando dá para isolar um programa nesta máquina; senão, o motivo. Sem isolamento, extensão não roda."""
    if not LINUX:
        return f"o isolamento de extensões ainda não existe no {NAME}"
    if not shutil.which("bwrap"):
        return "falta o bubblewrap, que isola a extensão (Arch: sudo pacman -S bubblewrap  |  Debian/Ubuntu: sudo apt install bubblewrap)"
    try:
        r = subprocess.run(sandboxed([sys.executable, "-I", "-c", "print(1)"], [], None), stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return "o bubblewrap não respondeu"
    return "" if r.returncode == 0 else f"o sistema não deixou o bubblewrap isolar um programa ({r.stderr.decode(errors='replace').strip()[-160:]})"


def sandboxed(cmd: list[str], readable: list[Path], writable: Path | None) -> list[str]:
    """O comando dentro do bubblewrap: sem rede, sem ver outros processos nem a pasta do usuário. Só enxerga o sistema e o
    Python em leitura, `readable` em leitura e `writable`."""
    out = ["bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
           "--ro-bind", "/usr", "/usr", "--ro-bind-try", "/etc/ld.so.cache", "/etc/ld.so.cache", "--ro-bind-try", "/etc/localtime", "/etc/localtime"]
    for name in ("/bin", "/sbin", "/lib", "/lib64"):  # links para /usr nas distribuições atuais; pastas nas antigas
        p = Path(name)
        if p.is_symlink():
            out += ["--symlink", str(p.readlink()), name]
        elif p.is_dir():
            out += ["--ro-bind", name, name]
    # o Python do ambiente virtual é um link para outro, que pode ser link de novo: cada pasta do caminho precisa existir lá dentro
    exe, python = Path(sys.executable), {Path(sys.prefix), Path(sys.base_prefix)}
    while exe.is_symlink():
        exe = Path(os.path.normpath(exe.parent / exe.readlink()))
        python.add(exe.parents[1])
    python |= {p.resolve() for p in python}
    for p in sorted({*python, *readable}, key=lambda p: len(p.parts)):
        if not p.is_relative_to("/usr"):
            out += ["--ro-bind", str(p), str(p)]
    if writable:
        out += ["--bind", str(writable), str(writable), "--chdir", str(writable)]
    return [*out, "--remount-ro", "/", "--", *cmd]


def ram_available_mb() -> int:
    return psutil.virtual_memory().available // 1024**2


def peak_ram_mb() -> int:
    """Pico de memória deste processo."""
    if sys.platform == "win32":
        return psutil.Process().memory_info().peak_wset // 1024**2
    import resource
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak // (1024**2 if MACOS else 1024)  # o macOS informa bytes; o Linux, KB


def load_1m() -> float:
    """Carga média do último minuto. No Windows o psutil a estima, e as primeiras leituras são zero."""
    return psutil.getloadavg()[0]


def exclusive_port(sock: socket.socket) -> None:
    """No Windows, sem isto, outro programa pode abrir a mesma porta e receber o que era do painel."""
    if sys.platform == "win32":
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)


def utf8_output() -> None:
    """Terminais do Windows em português usam cp1252, que não tem todos os símbolos das mensagens."""
    for stream in (sys.stdout, sys.stderr):
        if WINDOWS and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")


def can_open_browser() -> bool:
    return WINDOWS or MACOS or bool(shutil.which("xdg-open"))


# ------------------------------------------------------------------------------- programas
# Programas com instalador próprio não entram no PATH do Windows nem no do macOS.
_PLACES = {
    "blender": ("Blender Foundation/Blender*/blender.exe", "Blender.app/Contents/MacOS/Blender"),
    "reaper": ("REAPER*/reaper.exe", "REAPER.app/Contents/MacOS/REAPER"),
    "inkscape": ("Inkscape/bin/inkscape.com", "Inkscape.app/Contents/MacOS/inkscape"),
    "krita": ("Krita*/bin/krita.exe", "krita.app/Contents/MacOS/krita"),
    "kdenlive": ("kdenlive/bin/kdenlive.exe", "kdenlive.app/Contents/MacOS/kdenlive"),
    "melt": ("kdenlive/bin/melt.exe", "kdenlive.app/Contents/MacOS/melt"),
    "espeak-ng": ("eSpeak NG/espeak-ng.exe", ""),
    "magick": ("ImageMagick*/magick.exe", ""),
    "davinci-resolve": ("Blackmagic Design/DaVinci Resolve/Resolve.exe", "DaVinci Resolve/DaVinci Resolve.app/Contents/MacOS/Resolve"),
}
_INSTALL = {
    "Linux": {"uv": "sudo pacman -S uv  |  veja https://docs.astral.sh/uv/getting-started/installation/", "ffmpeg": "sudo pacman -S ffmpeg  |  sudo apt install ffmpeg", "ffprobe": "vem com o ffmpeg",
              "whisper-cli": "Arch: yay -S whisper.cpp  |  compile https://github.com/ggml-org/whisper.cpp (sem ele não há transcrição)"},
    "Windows": {"uv": "winget install astral-sh.uv", "ffmpeg": "winget install Gyan.FFmpeg", "ffprobe": "vem com o ffmpeg",
                "whisper-cli": "omnivision setup  (baixa o pacote oficial do whisper.cpp)"},
    "macOS": {"uv": "brew install uv", "ffmpeg": "brew install ffmpeg-full", "ffprobe": "vem com o ffmpeg", "whisper-cli": "brew install whisper-cpp"},
}


def _numbers(path: Path) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", str(path))]


@functools.lru_cache(maxsize=8)
def _is_mlt(path: str) -> bool:
    """Existe outro programa chamado `melt`; só serve o do MLT."""
    try:
        r = subprocess.run([path, "-version"], stdin=subprocess.DEVNULL, capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return b"mlt" in (r.stdout + r.stderr).lower()


def find_program(name: str) -> str | None:
    """Executável no PATH ou na pasta padrão do instalador; entre várias versões, a mais nova."""
    if LINUX:
        if name == "blender" and (found := sorted(Path("/opt").glob("blender-*/blender"), key=_numbers)):
            return str(found[-1])
        if name == "davinci-resolve":
            return next((p for p in ("/opt/resolve/bin/resolve",) if Path(p).is_file()), None)
        return shutil.which(name)
    if MACOS and name in ("ffmpeg", "ffprobe"):  # o `ffmpeg` comum do Homebrew vem sem legendas nem rubberband; o completo fica fora do PATH
        for prefix in ("/opt/homebrew", "/usr/local"):
            if (full := Path(prefix, "opt/ffmpeg-full/bin", name)).is_file():
                return str(full)
    if WINDOWS and name == "whisper-cli" and (own := app_dir("data") / "bin/whisper/whisper-cli.exe").is_file():
        return str(own)
    on_path = shutil.which(name)
    if on_path and (name != "melt" or _is_mlt(on_path)) and not (WINDOWS and name == "inkscape"):
        return on_path
    pattern = _PLACES.get(name, ("", ""))[0 if WINDOWS else 1]
    roots = [Path(p) for v in ("PROGRAMFILES", "PROGRAMFILES(X86)") if (p := os.environ.get(v))] if WINDOWS else [
        Path("/Applications"), Path.home() / "Applications"]
    hits = [p for r in roots if pattern and r.is_dir() for p in r.glob(pattern) if p.is_file()]
    if hits:
        return str(max(hits, key=_numbers))
    # no Windows o inkscape do PATH costuma ser o da janela, que não espera nem responde: só serve se não houver o de terminal
    return on_path if name == "inkscape" else None


def install_command(name: str) -> list[str]:
    """Comando que instala sem pedir senha. Vazio quando só a pessoa pode fazer (sudo) ou quando não há pacote."""
    if WINDOWS and shutil.which("winget"):
        package = {"ffmpeg": "Gyan.FFmpeg", "uv": "astral-sh.uv"}.get(name)
        return ["winget", "install", "--exact", "--id", package] if package else []
    if MACOS and shutil.which("brew"):
        package = {"ffmpeg": "ffmpeg-full", "whisper-cli": "whisper-cpp", "uv": "uv"}.get(name)
        return ["brew", "install", package] if package else []
    return []


def install_hint(name: str) -> str:
    return _INSTALL[NAME].get(name, "")


# --------------------------------------------------------------------------------- imagens
def read_image(path: str | Path, flags: int = 1) -> Any:  # 1 = cv2.IMREAD_COLOR
    """Como cv2.imread, mas aceita acento no caminho: no Windows o OpenCV não abre esses arquivos."""
    import cv2
    import numpy as np
    data = np.fromfile(path, np.uint8) if Path(path).is_file() else np.empty(0, np.uint8)
    return cv2.imdecode(data, flags) if data.size else None


def write_image(path: str | Path, image: Any) -> None:
    import cv2
    ok, data = cv2.imencode(Path(path).suffix, image)
    if not ok:
        raise OSError(f"não foi possível gravar a imagem: {path}")
    data.tofile(path)


# ----------------------------------------------------------------------------------- links
def link(target: Path, source: Path) -> None:
    """Faz `target` apontar para `source` sem copiar. No Windows, link simbólico exige privilégio: usa junção ou hardlink."""
    try:
        target.symlink_to(source, target_is_directory=source.is_dir())
        return
    except OSError:
        if not WINDOWS:
            raise
    if sys.platform == "win32":
        if source.is_dir():
            import _winapi
            _winapi.CreateJunction(str(source.resolve()), str(target))
            return
        try:
            os.link(source, target)
        except OSError:  # outro disco
            shutil.copyfile(source, target)


def remove_link(target: Path) -> None:
    """Tira o link sem tocar no que ele aponta."""
    if target.is_symlink():
        target.unlink()
    elif WINDOWS and target.is_junction():
        target.rmdir()


def repoint(target: Path, source: Path) -> None:
    """Troca para onde um link de pasta aponta. No Linux e no macOS a troca é atômica; no Windows, quase: há um instante sem link."""
    if target.exists() and not target.is_symlink() and not target.is_junction():
        raise OSError(f"{target} existe e não é um link; não foi alterado")
    if not WINDOWS:
        fresh = target.with_name(f".{target.name}.new")
        remove_link(fresh)
        fresh.symlink_to(source, target_is_directory=True)
        os.replace(fresh, target)
        return
    remove_link(target)
    link(target, source)


# ------------------------------------------------------------------------- comando no terminal
def expose(program: Path) -> str:
    """Deixa `omnivision` disponível no terminal, sem privilégio. Devolve o que foi feito, ou vazio se já havia outro comando."""
    if os.environ.get("OMNIVISION_NO_PATH"):  # testes: o PATH do usuário fica no registro, fora da pasta temporária
        return ""
    if sys.platform == "win32":
        folder = str(program.parent)
        parts = _user_path()
        if folder.lower() not in (p.lower() for p in parts):
            _set_user_path([*parts, folder])
        return f"{program} (abra um terminal novo)"
    launcher = Path.home() / ".local/bin/omnivision"
    if launcher.exists() and not (launcher.is_symlink() and "omnivision" in str(launcher.readlink())):
        return ""
    launcher.parent.mkdir(parents=True, exist_ok=True)
    fresh = launcher.with_name(".omnivision.new")
    fresh.unlink(missing_ok=True)
    fresh.symlink_to(program)
    os.replace(fresh, launcher)
    return str(launcher)


def unexpose(program: Path) -> None:
    if os.environ.get("OMNIVISION_NO_PATH"):
        return
    if sys.platform == "win32":
        _set_user_path([p for p in _user_path() if p.lower() != str(program.parent).lower()])
        return
    launcher = Path.home() / ".local/bin/omnivision"
    if launcher.is_symlink() and launcher.readlink() == program:
        launcher.unlink()


def _user_path() -> list[str]:
    if sys.platform != "win32":
        return []
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
        try:
            return [p for p in str(winreg.QueryValueEx(key, "Path")[0]).split(";") if p]
        except FileNotFoundError:
            return []


def _set_user_path(parts: list[str]) -> None:
    """PATH só do usuário, no registro, mantendo %VARIÁVEIS% como estão. Vale para os próximos programas abertos."""
    if sys.platform != "win32":
        return
    import ctypes
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Path", 0, winreg.REG_EXPAND_SZ, ";".join(parts))
    ctypes.windll.user32.SendMessageTimeoutW(0xFFFF, 0x1A, 0, "Environment", 2, 1000, None)  # avisa os programas abertos


# ---------------------------------------------------------------------------------- fontes
def _font_dirs() -> list[Path]:
    if WINDOWS:
        return [Path(os.environ.get("SYSTEMROOT") or "C:/Windows") / "Fonts", _base("data") / "Microsoft/Windows/Fonts"]
    return [Path("/System/Library/Fonts"), Path("/Library/Fonts"), Path.home() / "Library/Fonts"]


@functools.lru_cache(maxsize=1)
def _font_files() -> dict[str, list[tuple[int, str]]]:
    """Família -> [(peso, arquivo)], sem itálicos. Só onde não há fontconfig."""
    from PIL import ImageFont
    weights = {"thin": 100, "light": 300, "medium": 500, "semibold": 600, "demi": 600, "extrabold": 800, "black": 900,
               "heavy": 900, "bold": 700}
    out: dict[str, list[tuple[int, str]]] = {}
    for d in _font_dirs():
        for p in sorted(d.rglob("*")) if d.is_dir() else []:
            if p.suffix.lower() not in (".ttf", ".otf", ".ttc"):
                continue
            try:
                family, style = ImageFont.truetype(str(p), 16).getname()
            except (OSError, ValueError):
                continue
            style = (style or "").lower()
            if family and "italic" not in style and "oblique" not in style:
                weight = next((v for k, v in weights.items() if k in style.replace(" ", "")), 400)
                out.setdefault(family, []).append((weight, str(p)))
    return out


def font_families() -> list[str]:
    if not shutil.which("fc-list"):
        return sorted(_font_files())
    r = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    return sorted({line.split(",")[0].strip() for line in r.stdout.splitlines()})


_FALLBACK = ("Segoe UI", "Arial", "Helvetica Neue", "Helvetica")


def render_family(family: str) -> str:
    """Família que o libass vai mesmo usar. Sem fontconfig, uma fonte ausente seria trocada por outra na hora de
    desenhar, e a legenda medida com a primeira sairia da margem: aqui a troca é feita antes, uma vez só."""
    if shutil.which("fc-match"):
        return family
    names = {k.lower(): k for k in _font_files()}
    return next((names[f.lower()] for f in (family, *_FALLBACK) if f.lower() in names), family)


@functools.lru_cache(maxsize=256)
def font_file(family: str, weight: int = 400) -> str:
    """Arquivo da fonte instalada mais próxima do pedido; vazio se não houver nenhuma."""
    if shutil.which("fc-match"):
        fc = {400: 80, 500: 100, 700: 200, 900: 210}[weight]
        r = subprocess.run(["fc-match", "-f", "%{file}", "--", f"{family}:weight={fc}"], capture_output=True, timeout=30)
        return os.fsdecode(r.stdout)
    fonts = {k.lower(): v for k, v in _font_files().items()}
    faces = next((fonts[f.lower()] for f in (family, *_FALLBACK) if f.lower() in fonts), next(iter(fonts.values()), []))
    return min(faces, key=lambda f: abs(f[0] - weight))[1] if faces else ""
