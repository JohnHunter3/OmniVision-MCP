"""Painel web local opcional (só biblioteca padrão). O MCP e a CLI não dependem dele.

Escuta apenas em 127.0.0.1. Cada execução tem um token na URL de abertura, trocado por um cookie HttpOnly;
POSTs exigem também o token CSRF e um Origin local. Toda função passa por `ops.run` ou pela fila.
"""

from __future__ import annotations

import inspect
import json
import mimetypes
import secrets
import threading
import time
import webbrowser
from dataclasses import fields
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import __version__, capabilities, host, jobs, models, ops, perf, projects
from .core import IMAGE_EXT, MEDIA_EXT, VIDEO_EXT, OmniError, cache_status, config, local_path, log, safe_path
from .media import get_metadata
from .timeline import duration, layout, validate

WEB = Path(__file__).parent / "web"
MAX_BODY = 1 << 20
STATIC = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".css": "text/css; charset=utf-8"}
CSP = ("default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self'; connect-src 'self'; "
       "base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
# Executadas na hora (POST /api/run). Todo o resto vai para a fila.
QUERIES = {"get_metadata", "get_project", "list_projects", "get_edit", "library_status", "search_assets", "find_duplicates",
           "get_creative_profile", "explain_preference", "recall", "models_status", "cache_status", "list_integrations",
           "list_plugins", "list_styles", "get_style", "providers", "list_backups", "search_content", "load_timeline"}
# alterações rápidas acionadas por um botão; as destrutivas exigem {"confirm": true}
ACTIONS = {"restore_version", "register_feedback", "forget", "forget_folder", "tag_asset", "cache_clean"}
DESTRUCTIVE = {"forget", "forget_folder", "cache_clean"}
# entregas que o próprio OmniVision grava e que podem ser baixadas (nunca exibidas como documento)
ARTIFACTS = {".json", ".csv", ".md", ".txt", ".edl", ".otio", ".mlt", ".kdenlive", ".mid", ".svg", ".blend", ".lua", ".zip"}
_thumbs = threading.BoundedSemaphore(2)
_saving = threading.Lock()  # confere a revisão e grava sem que outro cliente do painel entre no meio


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _int(value: str, default: int, low: int, high: int) -> int:
    try:
        return max(low, min(high, int(value))) if value else default
    except ValueError:
        raise OmniError(f"Número inválido: {value}") from None


# ------------------------------------------------------------------------------ consultas
def status_data() -> dict:
    queue = jobs.list_jobs(limit=8)
    return {"version": __version__, "system": perf.system_status(), "queue": queue, "projects": projects.list_projects()[:6],
            "capabilities": capabilities.get_capabilities()["capabilities"], "library": ops.run("library_status", {}),
            "studio_dir": str(config().studio_dir)}


def config_data() -> dict:
    cfg = config()
    values = {f.name: getattr(cfg, f.name) for f in fields(cfg)}
    values = {k: [str(x) for x in v] if isinstance(v, list) else str(v) if isinstance(v, Path) else v for k, v in values.items()}
    return {"config": values, "cache": cache_status(), "models": models.status(), "integrations": capabilities.list_integrations()}


def operations_data(group: str = "") -> dict:
    """`describe` acrescido dos parâmetros estruturados, para gerar formulários."""
    out = ops.describe(group)
    if not group:
        return out
    result = {}
    for name, fn in ops.REGISTRY[group].items():
        params = []
        for p in inspect.signature(fn).parameters.values():
            if p.kind is p.VAR_POSITIONAL:
                continue
            extra = p.kind is p.VAR_KEYWORD  # **campos: opcionais, informados como um objeto
            required = p.default is inspect.Parameter.empty and not extra
            params.append({"name": p.name, "required": required,
                           "type": "kwargs" if extra else "" if p.annotation is inspect.Parameter.empty else str(p.annotation),
                           "default": None if required or extra else p.default})
        doc = (fn.__doc__ or "").strip() if fn.__name__ != "<lambda>" else ""
        result[name] = {"signature": out[name], "doc": " ".join(doc.split()), "params": params}
    return {"group": group, "operations": result}


def _params(body: dict) -> tuple[str, dict]:
    operation, params = body.get("operation"), body.get("params") or {}
    if not isinstance(operation, str) or not isinstance(params, dict):
        raise OmniError("Informe 'operation' (texto) e 'params' (objeto).")
    return operation, params


def run_now(body: dict) -> dict:
    operation, params = _params(body)
    if operation not in QUERIES | ACTIONS:
        raise HttpError(403, f"'{operation}' não é uma consulta rápida; envie para a fila.")
    if operation in DESTRUCTIVE and body.get("confirm") is not True:
        raise OmniError("Operação destrutiva: confirmação ausente.")
    return {"result": ops.run(operation, params)}


def submit_job(body: dict) -> dict:
    operation, params = _params(body)
    if ops.ALIASES.get(operation, operation) in ops.REGISTRY["jobs"]:
        raise HttpError(403, "Operações de fila não podem ser enfileiradas.")
    return jobs.submit(operation, params, _int(str(body.get("priority") or ""), 5, 1, 9))


# --------------------------------------------------------------------------------- jornada
def clip_project(body: dict) -> dict:
    """Projeto novo com um único trecho de um vídeo local; a timeline é conferida antes de criar a pasta."""
    name, path = str(body.get("name") or "").strip(), str(body.get("path") or "")
    if not name:
        raise OmniError("Informe o nome do projeto.")
    src = safe_path(path, VIDEO_EXT)
    meta = get_metadata(str(src))
    video = meta.get("video") or {}
    tl = validate({"name": name, "fps": min(120, max(1, video.get("fps") or 30)), "width": min(4096, video.get("width") or 1080),
                   "height": min(4096, video.get("height") or 1920),
                   "video": [{"src": str(src), "in": body.get("start", 0), "out": body.get("end", meta.get("duration_s", 0))}]})
    pid = ops.run("create_project", {"name": name, "sources": [str(src)]})["project"]
    return ops.run("save_timeline", {"project": pid, "tl": tl, "note": "trecho escolhido no painel"})


def correct_timeline(project: str, body: dict) -> dict:
    """Ajusta entrada/saída de clipes e palavras das legendas sobre a revisão que o navegador leu (409 se mudou).
    O navegador nunca envia caminhos: a timeline parte sempre da versão salva."""
    with _saving:
        current = projects.manifest(project)["timeline_version"]
        if body.get("base_version") != current:
            raise HttpError(409, f"O projeto mudou (agora na v{current}). Recarregue antes de salvar; nada foi gravado.")
        old = projects.load_timeline(project)
        clips, words = [dict(c) for c in old["video"]], [dict(w) for w in old["captions"]["words"]]
        try:
            trimmed = False
            for change in body.get("clips") or []:
                i = int(change["index"])
                if not 0 <= i < len(clips):
                    raise OmniError("Clipe inexistente.")
                a, b = float(change["in"]), float(change["out"])
                trimmed |= (a, b) != (clips[i]["in"], clips[i]["out"])
                clips[i] |= {"in": a, "out": b}
            for key, text in (body.get("words") or {}).items():
                i = int(key)
                if not 0 <= i < len(words):
                    raise OmniError("Palavra inexistente.")
                words[i]["w"] = str(text).strip()
            words = [w for w in words if w["w"]]
            add = body.get("add")
            add = (str(add["text"]).split(), float(add["start"]), float(add["end"])) if add else None
        except (KeyError, TypeError, ValueError, AttributeError):
            raise OmniError("Correção inválida: confira os números e os campos enviados.") from None
        tl = old | {"video": clips}
        new = validate(tl | {"captions": {"style": old["captions"]["style"], "words": []}})
        if trimmed:
            words = _remap(old, new, words)
        if add and add[0]:
            text, start, end = add
            if not 0 <= start < end <= duration(new) + 1e-3:
                raise OmniError(f"A legenda deve caber entre 0 e {duration(new):.2f} s.")
            step = (end - start) / len(text)
            words += [{"w": w, "start": start + n * step, "end": start + (n + 1) * step} for n, w in enumerate(text)]
        tl["captions"] = {"style": old["captions"]["style"], "words": words}
        return ops.run("save_timeline", {"project": project, "tl": tl, "note": "correção no painel", "base_version": current})


def _remap(old: dict, new: dict, words: list[dict]) -> list[dict]:
    """Leva cada palavra ao novo instante do mesmo ponto da mídia; o que saiu do trecho some."""
    before, after, fps, out = layout(old), layout(new), old["fps"], []
    for w in words:
        i = max((n for n, p in enumerate(before) if p["start"] / fps <= w["start"] + 1e-3), default=0)
        was, now = old["video"][i], new["video"][i]
        a, b = (was["in"] + (w[k] - before[i]["start"] / fps) * was["speed"] for k in ("start", "end"))
        if not now["in"] <= (a + b) / 2 < now["out"]:
            continue
        start, end = (after[i]["start"] / new["fps"] + (min(max(t, now["in"]), now["out"]) - now["in"]) / now["speed"] for t in (a, b))
        out.append(w | {"start": start, "end": end})
    return out


# -------------------------------------------------------------------------------- arquivos
def media_path(raw: str) -> Path:
    """Aceita mídia liberada por `safe_path` ou artefatos das pastas do próprio OmniVision."""
    if not raw or "\0" in raw:
        raise OmniError("Caminho vazio ou inválido.")
    cfg = config()
    try:
        p = local_path(raw).resolve(strict=True)
    except (OSError, RuntimeError):
        raise HttpError(404, "Arquivo não encontrado.") from None
    own = (cfg.studio_dir, cfg.exports_dir, cfg.cache_dir / "content")
    if p.is_file() and p.suffix.lower() in MEDIA_EXT | ARTIFACTS and any(p.is_relative_to(d.resolve()) for d in own) \
            and not any(p.is_relative_to(d.resolve()) for d in cfg.denied_dirs):
        return p
    try:
        return safe_path(raw)
    except OmniError as exc:
        raise HttpError(403, str(exc)) from None


def thumbnail(raw: str, at: str) -> bytes:
    from .media import jpeg_bytes, load_frame
    p = media_path(raw)
    if p.suffix.lower() not in IMAGE_EXT | VIDEO_EXT:
        raise OmniError("Só imagens e vídeos têm miniatura.")
    try:
        time_s = max(0.0, float(at or 0))
    except ValueError:
        raise OmniError("Tempo inválido.") from None
    with _thumbs:
        return jpeg_bytes(load_frame(str(p), time_s, 384)[0], 384, 76)


def byte_range(header: str, size: int) -> tuple[int, int] | None:
    """(início, fim inclusivo) de um cabeçalho Range simples; None = arquivo inteiro."""
    if not header.startswith("bytes=") or "," in header:
        return None
    first, _, last = header[6:].strip().partition("-")
    try:
        if not first:
            start, end = max(0, size - int(last)), size - 1
        else:
            start, end = int(first), min(size - 1, int(last)) if last else size - 1
    except ValueError:
        return None
    if start > end or start >= size:
        raise HttpError(416, "Intervalo fora do arquivo.")
    return start, end


# --------------------------------------------------------------------------------- servidor
class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port: int):
        self.allow_reuse_address = not host.WINDOWS
        super().__init__(("127.0.0.1", port), Handler)
        self.port = self.server_address[1]
        self.token, self.csrf = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        self.cookie = f"omni_{self.port}"
        # cookies não separam portas: outro servidor em 127.0.0.1 receberia o nosso. O caminho sorteado impede, porque o
        # navegador só manda o cookie para endereços dentro dele.
        self.base = f"/s-{secrets.token_urlsafe(16)}"
        self.hosts = {f"127.0.0.1:{self.port}", f"localhost:{self.port}"}
        self.url = f"http://127.0.0.1:{self.port}/?token={self.token}"

    def server_bind(self) -> None:
        host.exclusive_port(self.socket)
        super().server_bind()

    def handle_error(self, request, client_address) -> None:
        log().info("painel: conexão encerrada pelo navegador")


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version, sys_version = "OmniVision", ""
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, format, *args) -> None:  # nunca registrar URLs: contêm o token
        pass

    # ---- resposta
    def _headers(self, status: int, ctype: str, length: int, extra: dict | None = None) -> None:
        self.send_response(status)
        base = {"Content-Type": ctype, "Content-Length": str(length), "Content-Security-Policy": CSP,
                "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store",
                "Cross-Origin-Resource-Policy": "same-origin", "X-Frame-Options": "DENY"}
        for k, v in (base | (extra or {})).items():
            self.send_header(k, v)
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()

    def _send(self, status: int, data: bytes, ctype: str, extra: dict | None = None) -> None:
        self._headers(status, ctype, len(data), extra)
        if self.command != "HEAD":
            self.wfile.write(data)

    def _json(self, obj, status: int = 200) -> None:
        self._send(status, json.dumps(obj, ensure_ascii=False, default=str).encode(), "application/json; charset=utf-8")

    # ---- segurança
    def _authorized(self) -> bool:
        try:
            jar = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return False
        got = jar.get(self.server.cookie)
        return bool(got) and secrets.compare_digest(got.value.encode(), self.server.token.encode())

    def _guard(self, handler) -> None:
        try:
            if self.headers.get("Host", "") not in self.server.hosts:
                raise HttpError(421, "Cabeçalho Host não permitido.")
            url = urlsplit(self.path)
            if url.path.startswith(f"{self.server.base}/"):
                url = url._replace(path=url.path.removeprefix(self.server.base))
            handler(url)
        except HttpError as exc:
            self.close_connection = True
            self._json({"error": str(exc)}, exc.status)
        except OmniError as exc:
            self.close_connection = True
            self._json({"error": str(exc)}, 400)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except Exception as exc:
            log().exception("painel: %s", self.command)
            self.close_connection = True
            self._json({"error": f"Erro interno ({type(exc).__name__}); detalhes no log local."}, 500)

    def do_GET(self) -> None:
        self._guard(self._get)

    do_HEAD = do_GET

    def do_POST(self) -> None:
        self._guard(self._post)

    # ---- rotas
    def _get(self, url) -> None:
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        if url.path == "/" and "token" in query:
            if not secrets.compare_digest(query["token"].encode(), self.server.token.encode()):
                raise HttpError(401, "Token inválido. Use a URL mostrada ao iniciar o painel.")
            cookie = f"{self.server.cookie}={self.server.token}; HttpOnly; SameSite=Strict; Path={self.server.base}/"
            return self._send(HTTPStatus.SEE_OTHER, b"", "text/plain", {"Location": f"{self.server.base}/", "Set-Cookie": cookie})
        if not self._authorized():
            raise HttpError(401, "Não autorizado. Abra a URL com token mostrada ao iniciar o painel.")
        if not url.path.startswith("/api/"):
            return self._static(url.path)
        route = [unquote(x) for x in url.path[5:].split("/")]
        match route:
            case ["session"]:
                self._json({"csrf": self.server.csrf, "version": __version__})
            case ["status"]:
                self._json(status_data())
            case ["config"]:
                self._json(config_data())
            case ["operations"]:
                self._json(operations_data(query.get("group", "")))
            case ["jobs"]:
                self._json(jobs.list_jobs(query.get("status", ""), _int(query.get("limit", ""), 50, 1, 200)))
            case ["jobs", job_id]:
                self._json(jobs.get_job(job_id))
            case ["projects"]:
                self._json({"projects": projects.list_projects(query.get("archived") == "1")})
            case ["projects", name]:
                self._json(projects.get_project(name))
            case ["media"]:
                self._file(media_path(query.get("path", "")), query.get("download") == "1")
            case ["thumb"]:
                self._send(200, thumbnail(query.get("path", ""), query.get("t", "")), "image/jpeg",
                           {"Cache-Control": "private, max-age=300"})
            case ["clip"] | ["projects", _, "correct"]:
                raise HttpError(405, "Esta rota só aceita POST.")
            case _:
                raise HttpError(404, "Rota inexistente.")

    def _post(self, url) -> None:
        self.close_connection = True  # nada de reaproveitar conexões com corpo não lido
        if not self._authorized():
            raise HttpError(401, "Não autorizado.")
        origin = self.headers.get("Origin", "")
        if origin.removeprefix("http://") not in self.server.hosts or not origin.startswith("http://"):
            raise HttpError(403, "Origin não permitido.")
        if not secrets.compare_digest(self.headers.get("X-OmniVision-CSRF", "").encode(), self.server.csrf.encode()):
            raise HttpError(403, "Token CSRF ausente ou inválido.")
        if self.headers.get_content_type() != "application/json":
            raise HttpError(415, "Envie application/json.")
        length = self.headers.get("Content-Length", "")
        if not length.isdigit() or "Transfer-Encoding" in self.headers:
            raise HttpError(411, "Content-Length obrigatório.")
        if int(length) > MAX_BODY:
            raise HttpError(413, "Corpo grande demais.")
        try:
            body = json.loads(self.rfile.read(int(length)) or b"{}")
        except (ValueError, RecursionError):
            raise OmniError("JSON inválido.") from None
        if not isinstance(body, dict):
            raise OmniError("O corpo deve ser um objeto JSON.")
        match url.path.split("/")[2:] if url.path.startswith("/api/") else []:
            case ["run"]:
                self._json(run_now(body))
            case ["jobs"]:
                self._json(submit_job(body), 202)
            case ["jobs", job_id, "cancel"]:
                self._json(jobs.cancel_job(job_id))
            case ["jobs", job_id, "resume"]:
                self._json(jobs.resume_job(job_id))
            case ["clip"]:
                self._json(clip_project(body))
            case ["projects", name, "correct"]:
                self._json(correct_timeline(unquote(name), body))
            case _:
                raise HttpError(404, "Rota inexistente.")

    def _static(self, path: str) -> None:
        name = "index.html" if path == "/" else path.lstrip("/")
        file = WEB / name
        if "/" in name or file.suffix not in STATIC or not file.is_file():
            raise HttpError(404, "Arquivo não encontrado.")
        self._send(200, file.read_bytes(), STATIC[file.suffix])

    def _file(self, path: Path, download: bool) -> None:
        size = path.stat().st_size
        ctype = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        # só áudio, vídeo e imagem rasterizada são exibidos; o resto é sempre anexo
        inline = not download and ctype.split("/")[0] in ("video", "audio", "image") and ctype != "image/svg+xml" \
            and path.suffix.lower() in MEDIA_EXT
        extra = {"Accept-Ranges": "bytes", "Content-Security-Policy": "default-src 'none'; sandbox",
                 "Content-Disposition": f"{'inline' if inline else 'attachment'}; filename*=UTF-8''{quote(path.name)}"}
        try:
            span = byte_range(self.headers.get("Range", ""), size)
        except HttpError as exc:
            return self._send(exc.status, b"", "text/plain", {"Content-Range": f"bytes */{size}"})
        start, end = span or (0, size - 1)
        if span:
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        length = max(0, end - start + 1)
        with path.open("rb") as fh:
            self._headers(206 if span else 200, ctype if inline else "application/octet-stream", length, extra)
            if self.command == "HEAD":
                return
            fh.seek(start)
            try:
                while length and (chunk := fh.read(min(length, 1 << 18))):
                    self.wfile.write(chunk)
                    length -= len(chunk)
            except OSError:  # o player desistiu do trecho
                self.close_connection = True
            if length:
                self.close_connection = True


def make_server(port: int = 0) -> Server:
    """Servidor pronto para `serve_forever`; porta 0 escolhe uma livre. `.url` traz o token."""
    if not (WEB / "index.html").is_file():
        raise OmniError("Arquivos do painel ausentes nesta instalação (pasta web/).")
    try:
        return Server(port)
    except (OSError, OverflowError) as exc:
        raise OmniError(f"Não foi possível abrir a porta {port}: {exc}") from exc


def serve(port: int = 8766, open_browser: bool = True) -> int:
    """Inicia o painel e bloqueia até Ctrl+C."""
    server = make_server(port)
    print(f"Painel OmniVision: {server.url}\n(acesso só nesta máquina; Ctrl+C encerra)", flush=True)
    if open_browser and host.can_open_browser():
        threading.Thread(target=lambda: (time.sleep(0.2), webbrowser.open(server.url)), daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPainel encerrado.")
    finally:
        server.server_close()
    return 0
