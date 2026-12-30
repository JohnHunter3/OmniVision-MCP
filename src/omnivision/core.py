"""Configuração, segurança, subprocessos, cache compartilhado e recursos."""

from __future__ import annotations

import contextlib
import contextvars
import fcntl
import hashlib
import functools
import sys
import json
import logging
import os
import shutil
import signal
import sqlite3
import subprocess
import tempfile
import threading
import time
import tomllib
import uuid
from dataclasses import dataclass, field, fields
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, Callable

from . import __version__

SCHEMA = 1
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".ts",
             ".mts", ".m2ts", ".flv", ".wmv", ".3gp", ".ogv"}
AUDIO_EXT = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aif", ".aiff"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff", ".gif"}
SUB_EXT = {".srt", ".vtt", ".ass"}
MEDIA_EXT = VIDEO_EXT | AUDIO_EXT | IMAGE_EXT | SUB_EXT


class OmniError(Exception):
    """Erro esperado, com mensagem segura para o cliente."""


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default) / "omnivision"


@dataclass
class Config:
    cache_dir: Path = field(default_factory=lambda: _xdg("XDG_CACHE_HOME", ".cache"))
    data_dir: Path = field(default_factory=lambda: _xdg("XDG_DATA_HOME", ".local/share"))
    allowed_dirs: list[Path] = field(default_factory=lambda: [Path.home(), Path("/tmp")])
    denied_dirs: list[Path] = field(default_factory=lambda: [
        Path.home() / p for p in (".ssh", ".gnupg", ".aws", ".config/gh", ".config/gcloud", ".kube", ".docker",
        ".local/share/keyrings")])
    max_file_gb: float = 20.0
    cache_limit_gb: float = 5.0
    timeout_s: int = 3600
    whisper_model: str = ""
    language: str = "auto"
    use_gpu: str = "auto"  # auto | never | always
    min_free_vram_mb: int = 1200
    threads: int = 4
    ollama_url: str = "http://127.0.0.1:11434"
    ollama_vision_model: str = ""
    studio_dir: Path = field(default_factory=lambda: Path.home() / "OmniVision-Studio")
    performance_mode: str = "standard"  # economy | quick | standard | deep | professional
    min_free_disk_gb: float = 3.0
    max_gpu_temp_c: int = 84
    music_studio_dir: Path = field(default_factory=lambda: Path.home() / "Music/Production")
    sonora_dir: Path = field(default_factory=lambda: Path.home() / "Music/SONORA")
    remotion_dir: Path = field(default_factory=lambda: Path.home() / "VideoStudio/remotion")

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def exports_dir(self) -> Path:
        return self.data_dir / "exports"

    @staticmethod
    def load(path: str | os.PathLike | None = None) -> "Config":
        cfg = Config()
        path = Path(path or os.environ.get("OMNIVISION_CONFIG")
                    or _xdg("XDG_CONFIG_HOME", ".config") / "config.toml")
        data: dict[str, Any] = tomllib.loads(path.read_text()) if path.is_file() else {}
        for f in fields(cfg):
            value = os.environ.get("OMNIVISION_" + f.name.upper(), data.get(f.name))
            if value is None:
                continue
            current = getattr(cfg, f.name)
            if isinstance(current, list):
                if isinstance(value, str):
                    value = value.split(os.pathsep)
                value = [Path(v).expanduser() for v in value]
            elif isinstance(current, Path):
                value = Path(value).expanduser()
            else:
                value = type(current)(value)
            setattr(cfg, f.name, value)
        return cfg


_config: Config | None = None


def config() -> Config:
    global _config
    if _config is None:
        _config = Config.load()
        for d in (_config.cache_dir, _config.data_dir, _config.models_dir, _config.exports_dir):
            d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return _config


def reset_config() -> None:
    global _config
    _config = None


def log() -> logging.Logger:
    logger = logging.getLogger("omnivision")
    if not logger.handlers:
        handler = RotatingFileHandler(config().data_dir / "omnivision.log", maxBytes=1_000_000,
                                      backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


# --------------------------------------------------------------------------- segurança
def safe_path(path: str | os.PathLike, kinds: set[str] | None = None) -> Path:
    """Resolve o caminho (inclusive links) e aplica as regras de acesso."""
    cfg = config()
    if not str(path).strip() or "\0" in str(path):
        raise OmniError("Caminho vazio ou inválido.")
    if "://" in str(path):
        raise OmniError("Somente arquivos locais são aceitos (URLs não são permitidas).")
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError as exc:
        raise OmniError(f"Arquivo não encontrado: {path}") from exc
    if not p.is_file():
        raise OmniError(f"Não é um arquivo regular: {p}")
    if any(p.is_relative_to(d.resolve()) for d in cfg.denied_dirs):
        raise OmniError(f"Diretório bloqueado por segurança: {p.parent}")
    if not any(p.is_relative_to(d.resolve()) for d in cfg.allowed_dirs):
        raise OmniError(f"Fora dos diretórios autorizados (allowed_dirs): {p}")
    allowed = kinds or MEDIA_EXT
    if p.suffix.lower() not in allowed:
        raise OmniError(f"Tipo de arquivo não suportado: '{p.suffix}' em {p.name}")
    if p.stat().st_size == 0:
        raise OmniError(f"Arquivo vazio: {p.name}")
    if p.stat().st_size > cfg.max_file_gb * 1024**3:
        raise OmniError(f"Arquivo acima do limite de {cfg.max_file_gb} GB: {p.name}")
    return p


def safe_output(path: Path) -> Path:
    """Saídas só em pastas próprias do OmniVision; nunca sobre uma mídia do usuário."""
    cfg = config()
    p = Path(path).expanduser().resolve()
    if not any(p.is_relative_to(d.resolve()) for d in (cfg.studio_dir, cfg.data_dir, cfg.cache_dir)):
        raise OmniError(f"Saída fora das pastas do OmniVision: {p}")
    p.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(p.parent).free / 1024**3
    if free < cfg.min_free_disk_gb:
        raise OmniError(f"Espaço em disco insuficiente: {free:.1f} GB livres "
                        f"(mínimo configurado: {cfg.min_free_disk_gb} GB).")
    return p


# --------------------------------------------------------------------- jobs/subprocessos
@dataclass
class Job:
    deadline: float | None = None
    cancel: threading.Event = field(default_factory=threading.Event)
    progress: Callable[[float, str], None] | None = None

    def check(self) -> None:
        if self.cancel.is_set():
            raise OmniError("Processamento cancelado.")
        if self.deadline and time.monotonic() > self.deadline:
            raise OmniError("Tempo máximo de processamento excedido.")


current_job: contextvars.ContextVar[Job] = contextvars.ContextVar("job", default=Job())


def report(fraction: float, step: str = "") -> None:
    """Progresso (0..1) para quem estiver acompanhando; também é ponto de cancelamento."""
    job = current_job.get()
    job.check()
    if job.progress:
        job.progress(min(1.0, max(0.0, fraction)), step)


def kill(proc: subprocess.Popen) -> None:
    if proc.poll() is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        proc.wait()


def run(cmd: list[str], timeout: float | None = None, check: bool = True,
        env: dict | None = None) -> subprocess.CompletedProcess:
    """Executa sem shell, com timeout e cancelamento. stdout/stderr em bytes."""
    job = current_job.get()
    job.check()
    limit = time.monotonic() + (timeout or config().timeout_s)
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                start_new_session=True, env=env)
        try:
            while True:
                try:
                    proc.wait(0.1)
                    break
                except subprocess.TimeoutExpired:
                    job.check()
                    if time.monotonic() > limit:
                        raise OmniError(f"Timeout executando {Path(cmd[0]).name}.")
        finally:
            kill(proc)
        out.seek(0)
        err.seek(0)
        result = subprocess.CompletedProcess(cmd, proc.returncode, out.read(), err.read())
    if check and result.returncode != 0:
        tail = result.stderr.decode(errors="replace").strip().splitlines()[-4:]
        raise OmniError(f"{Path(cmd[0]).name} falhou (código {result.returncode}): " + " | ".join(tail))
    return result


def tool(name: str) -> str:
    found = shutil.which(name)
    if not found:
        raise OmniError(f"Dependência ausente: {name}. Rode 'omnivision doctor'.")
    return found


def ffmpeg_input(path: Path) -> list[str]:
    # Impede que um arquivo (ex.: playlist disfarçada) faça o ffmpeg acessar a rede.
    return ["-protocol_whitelist", "file,pipe,crypto,data", "-i", str(path)]


# ------------------------------------------------------------------------------- cache
def _db() -> sqlite3.Connection:
    con = sqlite3.connect(config().cache_dir / "index.db", timeout=30)
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript("""
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, size INT, mtime INT, ctime INT, sha TEXT);
        CREATE TABLE IF NOT EXISTS content(sha TEXT PRIMARY KEY, path TEXT, used REAL);
        CREATE TABLE IF NOT EXISTS analyses(id TEXT PRIMARY KEY, sha TEXT, path TEXT, data TEXT, created REAL);
    """)
    return con


@contextlib.contextmanager
def db():
    con = _db()
    try:
        with con:
            yield con
    finally:
        con.close()


def content_id(path: Path) -> str:
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns)
    with db() as con:
        row = con.execute("SELECT sha FROM files WHERE path=? AND size=? AND mtime=? AND ctime=?",
                          key).fetchone()
    if row:
        sha = row[0]
    else:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            while chunk := fh.read(4 << 20):
                current_job.get().check()
                digest.update(chunk)
        sha = digest.hexdigest()[:32]
        with db() as con:
            con.execute("INSERT OR REPLACE INTO files VALUES(?,?,?,?,?)", (*key, sha))
    with db() as con:
        con.execute("INSERT OR REPLACE INTO content VALUES(?,?,?)", (sha, str(path), time.time()))
    return sha


def work_dir(sha: str) -> Path:
    d = config().cache_dir / "content" / sha
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    return d


def digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()[:12]


@contextlib.contextmanager
def file_lock(path: Path):
    """Trava entre processos; liberada pelo kernel se o processo morrer."""
    with path.open("a") as fh:
        while True:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                current_job.get().check()
                time.sleep(0.1)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def write_atomic(path: Path, data: str | bytes) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data.encode() if isinstance(data, str) else data)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def write_once(base: Path, data: bytes) -> Path:
    """Grava `data` em `base`, ou em `base_2`, `base_3`..., sem nunca tocar num arquivo existente. Se um deles já tem
    exatamente esse conteúdo, devolve-o sem escrever. O arquivo aparece inteiro ou não aparece."""
    part = base.parent / f".{base.name}.{uuid.uuid4().hex}.tmp"
    try:
        n, target = 1, base
        while True:
            if target.exists():
                if target.read_bytes() == data:
                    return target
                n += 1
                target = base.with_name(f"{base.stem}_{n}{base.suffix}")
                continue
            if not part.exists():
                with part.open("xb") as fh:
                    fh.write(data)
                    fh.flush()
                    os.fsync(fh.fileno())
            try:
                os.link(part, target)  # atômico e exclusivo: se outra chamada chegou antes, confere o que ela gravou
            except FileExistsError:
                continue
            except OSError:  # sistema de arquivos sem hard link
                try:
                    with target.open("xb") as fh:
                        fh.write(data)
                except FileExistsError:
                    continue
                except OSError:
                    target.unlink(missing_ok=True)  # acabamos de criar
                    raise
            return target
    finally:
        part.unlink(missing_ok=True)


@functools.lru_cache(maxsize=256)
def _code_mark(module: str) -> str:
    """Impressão digital do código do módulo: mudou o algoritmo, o resultado antigo não vale mais."""
    file = getattr(sys.modules.get(module), "__file__", None)
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()[:12] if file else ""


def cached(path: Path, op: str, params: dict, compute: Callable[[Path], Any],
           keep: Callable[[Any], bool] | None = None) -> tuple[Any, bool]:
    """Retorna (resultado, veio_do_cache). `compute` recebe o diretório de artefatos.

    A chave inclui conteúdo do arquivo, operação, parâmetros, versão do pacote e o
    código do módulo que calcula;
    a trava evita que dois clientes processem a mesma coisa ao mesmo tempo.
    """
    sha = content_id(path)
    key = f"{op}-{digest([params, __version__, SCHEMA, _code_mark(compute.__module__)])}"
    base = work_dir(sha)
    out = base / f"{key}.json"
    art = base / key
    with file_lock(base / f"{key}.lock"):
        if out.is_file():
            try:
                return json.loads(out.read_text()), True
            except ValueError:
                out.unlink()
        art.mkdir(exist_ok=True)
        result = compute(art)
        # `keep` evita eternizar um resultado parcial (ex.: modelo ausente)
        if keep is None or keep(result):
            write_atomic(out, json.dumps(result, ensure_ascii=False))
    return result, False


def _dir_size(d: Path) -> int:
    return sum(f.stat().st_size for f in d.rglob("*") if f.is_file())


def cache_status() -> dict:
    root = config().cache_dir / "content"
    entries = [d for d in root.glob("*") if d.is_dir()]
    segments = config().cache_dir / "segments"
    return {"dir": str(config().cache_dir), "files": len(entries),
            "size_mb": round(sum(map(_dir_size, entries)) / 1e6, 2),
            "render_segments_mb": round(_dir_size(segments) / 1e6, 2) if segments.is_dir() else 0.0,
            "limit_gb": config().cache_limit_gb}


def _clean_segments(everything: bool) -> None:
    """Trechos de render: até 40% do limite do cache, removendo os menos usados."""
    root = config().cache_dir / "segments"
    if not root.is_dir():
        return
    limit = 0 if everything else config().cache_limit_gb * 0.4 * 1024**3
    try:
        with (config().cache_dir / "heavy.lock").open("a") as fh:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)  # nunca apaga durante um render
            files = sorted((f for f in root.iterdir() if f.is_file()), key=lambda f: f.stat().st_mtime)
            total = sum(f.stat().st_size for f in files)
            for f in files:
                if total <= limit and not everything:
                    break
                total -= f.stat().st_size
                f.unlink(missing_ok=True)
    except BlockingIOError:
        pass


def cache_clean(everything: bool = False, limit_gb: float | None = None) -> dict:
    """LRU: remove os conteúdos usados há mais tempo até caber no limite."""
    root = config().cache_dir / "content"
    _clean_segments(everything)
    limit = 0 if everything else (config().cache_limit_gb if limit_gb is None else limit_gb) * 1024**3
    with db() as con:
        used = dict(con.execute("SELECT sha, used FROM content"))
    entries = sorted((d for d in root.glob("*") if d.is_dir()), key=lambda d: used.get(d.name, 0))
    sizes = {d: _dir_size(d) for d in entries}
    total, removed = sum(sizes.values()), 0
    for d in entries:
        if total <= limit and not everything:
            break
        busy = False
        for lock in d.glob("*.lock"):
            with lock.open("a") as fh:
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    fcntl.flock(fh, fcntl.LOCK_UN)
                except BlockingIOError:
                    busy = True
        if busy:
            continue
        shutil.rmtree(d, ignore_errors=True)
        with db() as con:
            con.execute("DELETE FROM content WHERE sha=?", (d.name,))
            con.execute("DELETE FROM analyses WHERE sha=?", (d.name,))
        total -= sizes[d]
        removed += 1
    return {"removed": removed, "size_mb": round(total / 1e6, 2)}


def trim_cache() -> None:
    """Aplica `cache_limit_gb` sem ninguém pedir. Falhar aqui nunca derruba o servidor nem a fila."""
    try:
        cache_clean()
    except Exception:
        log().exception("limpeza automática do cache")


# ----------------------------------------------------------------------------- recursos
def gpu_info() -> dict | None:
    if not shutil.which("nvidia-smi"):
        return None
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total,memory.free,driver_version",
                            "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
        name, total, free, driver = [x.strip() for x in r.stdout.splitlines()[0].split(",")]
        return {"name": name, "vram_total_mb": int(total), "vram_free_mb": int(free), "driver": driver}
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def gpu_usable() -> bool:
    mode = config().use_gpu
    if mode == "never":
        return False
    gpu = gpu_info()
    return gpu is not None and (mode == "always" or gpu["vram_free_mb"] >= config().min_free_vram_mb)


def uses_librosa(fn):
    """Para funções que importam o librosa. O numba compila no primeiro uso e guarda o resultado em disco; se dois
    processos fizerem isso ao mesmo tempo, o arquivo fica corrompido e derruba o Python dali em diante. Por isso:
    pasta própria (fora do site-packages) e um processo por vez."""
    @functools.wraps(fn)
    def inner(*a, **k):
        folder = Path(os.environ.setdefault("NUMBA_CACHE_DIR", str(config().cache_dir / "numba")))
        folder.mkdir(parents=True, exist_ok=True)
        with heavy_slot():
            return fn(*a, **k)
    return inner


def ram_available_mb() -> int:
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:"):
            return int(line.split()[1]) // 1024
    return 0


_heavy_held: contextvars.ContextVar[bool] = contextvars.ContextVar("heavy", default=False)


@contextlib.contextmanager
def heavy_slot():
    """Fila global: só uma tarefa pesada (modelo, render) por vez entre todos os clientes.

    Reentrante: um render que chama um modelo não trava a si mesmo.
    """
    if _heavy_held.get():
        yield
        return
    with file_lock(config().cache_dir / "heavy.lock"):
        token = _heavy_held.set(True)
        try:
            yield
        finally:
            _heavy_held.reset(token)
