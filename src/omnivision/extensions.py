"""Extensões locais declarativas: um manifesto versionado e um programa Python que roda em outro processo.

A extensão roda isolada pelo bubblewrap: sem rede, sem ver outros processos e sem a pasta do usuário; enxerga só o sistema e
o Python em leitura, o próprio código em leitura e a pasta de trabalho do pedido. Onde esse isolamento não existe (Windows,
macOS, Linux sem bubblewrap), ela não roda. O host também impõe: desligada até o usuário habilitar (no terminal, nunca por
ferramenta MCP), código preso ao conteúdo aprovado (hash), ambiente sem credenciais, tempo, memória e tamanho de arquivo
limitados, entradas tipadas copiadas de diretórios autorizados e saídas conferidas antes de serem entregues. Isolamento não é
garantia contra falha do kernel: continue habilitando só código que você leu.

Extensões só são lidas de `data_dir/extensions`; nada dentro de um projeto ou pacote importado é carregado.

    python -m omnivision.extensions install examples/extension_hello
    python -m omnivision.extensions enable hello
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path

from . import host
from .core import (IMAGE_EXT, MEDIA_EXT, OmniError, config, file_lock, local_path, run, safe_output, safe_path,
                   write_atomic)

MANIFEST = 1
API = 1  # contrato request.json/response.json; mudança incompatível sobe este número
ID = re.compile(r"[a-z][a-z0-9_-]{1,40}")
VERSION = re.compile(r"\d{1,4}\.\d{1,4}\.\d{1,4}")
NAME = re.compile(r"[a-z][a-z0-9_]{0,40}")
FILE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,80}")
INPUTS = {"string", "integer", "number", "boolean", "path"}
OUTPUTS = {"string", "integer", "number", "boolean", "array", "object", "file"}
EFFECTS = {"read_media", "write_output"}
OUT_EXT = MEDIA_EXT | IMAGE_EXT | {".json", ".txt", ".srt", ".vtt", ".md"}
MAX_CODE = 1024 * 1024
MAX_JSON = 1024 * 1024
MEMORY = 2 * 1024**3
BOOT = ("import resource,runpy,sys\n"
        "for k,v in ((resource.RLIMIT_FSIZE,int(sys.argv[1])),(resource.RLIMIT_AS,int(sys.argv[2])),"
        "(resource.RLIMIT_CORE,0)):\n    resource.setrlimit(k,(v,v))\n"
        "sys.argv=sys.argv[3:]\nrunpy.run_path(sys.argv[0],run_name='__main__')")


def root() -> Path:
    return config().data_dir / "extensions"


# --------------------------------------------------------------------------- manifesto
def _require(ok: bool, what: str) -> None:
    if not ok:
        raise OmniError(f"Manifesto inválido: {what}.")


def _keys(value, allowed: set, required: set, where: str) -> None:
    _require(isinstance(value, dict), f"{where} deve ser um objeto")
    _require(not set(value) - allowed, f"{where} tem campos desconhecidos: {', '.join(sorted(set(value) - allowed))}")
    _require(not required - set(value), f"{where} não tem: {', '.join(sorted(required - set(value)))}")


def _int(value, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def load_manifest(folder: Path) -> dict:
    f = Path(folder) / "extension.json"
    try:
        _require(f.stat().st_size <= MAX_JSON, "arquivo grande demais")
        m = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OmniError(f"Manifesto inválido: não foi possível ler extension.json ({type(exc).__name__}).") from exc
    top = {"manifest", "id", "version", "license", "api", "description", "entry", "operations", "effects", "limits"}
    _keys(m, top, top - {"limits"}, "o manifesto")
    _require(m["manifest"] == MANIFEST, f"versão de manifesto não suportada (esta aceita {MANIFEST})")
    if m["api"] != API or type(m["api"]) is not int:
        raise OmniError(f"Extensão incompatível: pede a API {m['api']!r} e este OmniVision oferece a {API}.")
    _require(isinstance(m["id"], str) and bool(ID.fullmatch(m["id"])), "id")
    _require(isinstance(m["version"], str) and bool(VERSION.fullmatch(m["version"])), "version deve ser x.y.z")
    _require(all(isinstance(m[k], str) and 0 < len(m[k]) <= 500 for k in ("license", "description")),
             "license e description")
    entry = m["entry"]
    _require(isinstance(entry, str) and bool(FILE.fullmatch(entry)) and entry.endswith(".py")
             and (Path(folder) / entry).is_file() and not (Path(folder) / entry).is_symlink(),
             "entry deve ser um arquivo .py da própria pasta")
    _require(isinstance(m["effects"], list) and all(isinstance(e, str) and e in EFFECTS for e in m["effects"]),
             f"effects aceita {', '.join(sorted(EFFECTS))}")
    limits = m.setdefault("limits", {})
    _keys(limits, {"timeout_s", "max_output_mb"}, set(), "limits")
    _require(_int(limits.setdefault("timeout_s", 60), 1, 600), "limits.timeout_s de 1 a 600")
    _require(_int(limits.setdefault("max_output_mb", 16), 1, 1024), "limits.max_output_mb de 1 a 1024")
    _require(isinstance(m["operations"], dict) and 0 < len(m["operations"]) <= 20, "operations")
    for name, op in m["operations"].items():
        _require(bool(NAME.fullmatch(name)), f"nome de operação '{name}'")
        _keys(op, {"description", "inputs", "outputs"}, {"inputs", "outputs"}, f"operação {name}")
        for part, kinds in (("inputs", INPUTS), ("outputs", OUTPUTS)):
            _require(isinstance(op[part], dict), f"{name}.{part}")
            for key, spec in op[part].items():
                _require(bool(NAME.fullmatch(key)), f"nome '{key}' em {name}.{part}")
                _keys(spec, {"type", "required", "default"} if part == "inputs" else {"type"}, {"type"},
                      f"{name}.{part}.{key}")
                _require(isinstance(spec["type"], str) and spec["type"] in kinds, f"tipo de {name}.{part}.{key}")
                if "default" in spec:
                    _require(spec["type"] != "path" and _is(spec["default"], spec["type"]), f"default de {name}.{key}")
    return m


def _is(value, kind: str) -> bool:
    if kind in ("string", "path", "file"):
        return isinstance(value, str) and len(value) <= 10_000 and "\0" not in value
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float) and math.isfinite(value)
    return type(value) is {"boolean": bool, "array": list, "object": dict}[kind]


# --------------------------------------------------------------- instalação e habilitação
def _files(folder: Path) -> list[Path]:
    """Só arquivos comuns na raiz da pasta: nada de links ou subpastas que escapem do hash."""
    out = []
    for p in sorted(folder.iterdir()):
        if p.name == "__pycache__":
            continue
        if p.is_symlink() or not p.is_file() or not FILE.fullmatch(p.name):
            raise OmniError(f"Extensão com item não permitido: {p.name}")
        if p.stat().st_size > MAX_CODE:
            raise OmniError(f"Arquivo de extensão grande demais: {p.name}")
        out.append(p)
    if not 0 < len(out) <= 20:
        raise OmniError("Uma extensão tem de 1 a 20 arquivos.")
    return out


def _hash(folder: Path) -> str:
    h = hashlib.sha256()
    for p in _files(folder):
        data = p.read_bytes()
        h.update(f"{p.name}\0{len(data)}\0".encode() + data)
    return h.hexdigest()


def _state() -> dict:
    try:
        s = json.loads((root() / "state.json").read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        raise OmniError("state.json das extensões ilegível; nenhuma extensão está habilitada.") from exc
    return s


def _installed(ext: str) -> list[str]:
    if not isinstance(ext, str) or not ID.fullmatch(ext):
        raise OmniError("Identificador de extensão inválido.")
    d = root() / ext
    found = [p.name for p in d.iterdir() if VERSION.fullmatch(p.name)] if d.is_dir() else []
    return sorted(found, key=lambda v: tuple(map(int, v.split("."))))


def install(source: str) -> dict:
    """Copia a extensão para a área do usuário. Não habilita e não substitui uma versão instalada."""
    src = local_path(source).resolve()
    if not src.is_dir():
        raise OmniError(f"Pasta de extensão não encontrada: {source}")
    files, m = _files(src), load_manifest(src)
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(root() / ".lock"):
        dst = root() / m["id"] / m["version"]
        if dst.exists():
            raise OmniError(f"ID repetido: {m['id']} {m['version']} já está instalada.")
        dst.parent.mkdir(exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=root(), prefix=".new-"))
        try:
            for p in files:
                shutil.copyfile(p, tmp / p.name)
            tmp.rename(dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return {"extension": m["id"], "version": m["version"], "enabled": False}


def enable(ext: str, version: str = "") -> dict:
    """Aprova o conteúdo atual de uma versão. Qualquer alteração posterior exige habilitar de novo."""
    versions = _installed(ext)
    version = version or (versions[-1] if versions else "")
    if version not in versions:
        raise OmniError(f"Extensão não instalada: {ext} {version}".strip())
    d = root() / ext / version
    m = load_manifest(d)
    if (m["id"], m["version"]) != (ext, version):
        raise OmniError("Manifesto inválido: id ou version não correspondem à instalação.")
    with file_lock(root() / ".lock"):
        state = _state() | {ext: {"version": version, "sha256": _hash(d)}}
        write_atomic(root() / "state.json", json.dumps(state, indent=1))
    return {"extension": ext, "version": version, "enabled": True, "effects_declared": m["effects"]}


def disable(ext: str) -> dict:
    _installed(ext)
    root().mkdir(parents=True, exist_ok=True, mode=0o700)
    with file_lock(root() / ".lock"):
        state = _state()
        state.pop(ext, None)
        write_atomic(root() / "state.json", json.dumps(state, indent=1))
    return {"extension": ext, "enabled": False}


def remove(ext: str, version: str = "") -> dict:
    """Desinstala (uma versão ou todas). Saídas já geradas e projetos não são tocados."""
    versions = _installed(ext)
    if not versions or (version and version not in versions):
        raise OmniError(f"Extensão não instalada: {ext} {version}".strip())
    if not version or _state().get(ext, {}).get("version") == version:
        disable(ext)
    with file_lock(root() / ".lock"):
        for v in [version] if version else versions:
            shutil.rmtree(root() / ext / v)
    return {"extension": ext, "removed": [version] if version else versions}


def list_extensions() -> dict:
    """Extensões instaladas, se estão habilitadas e suas operações. Habilitar só pelo terminal."""
    state, out = _state(), []
    ids = sorted(p.name for p in root().iterdir() if ID.fullmatch(p.name)) if root().is_dir() else []
    for ext in ids:
        versions = _installed(ext)
        if not versions:
            continue
        on = state.get(ext, {})
        version = on.get("version") if on.get("version") in versions else versions[-1]
        item = {"extension": ext, "versions": versions, "version": version, "enabled": False}
        try:
            m = load_manifest(root() / ext / version)
            item |= {"description": m["description"], "license": m["license"], "effects_declared": m["effects"],
                     "operations": {n: {"inputs": o["inputs"], "outputs": o["outputs"]}
                                    for n, o in m["operations"].items()},
                     "enabled": on.get("version") == version and on.get("sha256") == _hash(root() / ext / version)}
            if on and not item["enabled"]:
                item["problem"] = "o conteúdo mudou desde a habilitação; revise e habilite de novo"
        except OmniError as exc:
            item["problem"] = str(exc)
        out.append(item)
    return {"extensions": out, "isolation": host.sandbox_problem() or "isolada: sem rede, sem acesso aos seus arquivos; recebe só cópias dos arquivos do pedido"}


# ------------------------------------------------------------------------------ execução
def _inputs(spec: dict, params: dict, work: Path) -> dict:
    if not isinstance(params, dict) or set(params) - set(spec):
        raise OmniError(f"Parâmetros inválidos. Aceita: {', '.join(spec) or 'nenhum'}.")
    out = {}
    for name, s in spec.items():
        if name not in params:
            if s.get("required", "default" not in s):
                raise OmniError(f"Parâmetro obrigatório: {name}.")
            if "default" in s:
                out[name] = s["default"]
            continue
        value = params[name]
        if not _is(value, s["type"]):
            raise OmniError(f"Parâmetro {name} deve ser {s['type']}.")
        if s["type"] == "path":
            # a extensão recebe uma cópia: um erro dela não alcança o original
            src = safe_path(value)
            if shutil.disk_usage(work).free < src.stat().st_size + config().min_free_disk_gb * 1024**3:
                raise OmniError("Espaço em disco insuficiente para copiar a entrada.")
            dst = work / f"input_{name}{src.suffix.lower()}"
            shutil.copyfile(src, dst)
            value = str(dst)
        out[name] = value
    return out


def _outputs(spec: dict, work: Path, limit: int) -> tuple[dict, list[Path]]:
    bad = "Saída inválida da extensão: "
    f = work / "response.json"
    if f.is_symlink() or not f.is_file() or f.stat().st_size > MAX_JSON:
        raise OmniError(bad + "response.json ausente ou grande demais.")
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except (ValueError, RecursionError) as exc:
        raise OmniError(bad + "response.json não é JSON.") from exc
    if not isinstance(data, dict) or set(data) != set(spec):
        raise OmniError(bad + f"esperava exatamente os campos {', '.join(spec)}.")
    out_dir, files = (work / "out").resolve(), []
    for name, s in spec.items():
        if not _is(data[name], s["type"]):
            raise OmniError(bad + f"{name} deveria ser {s['type']}.")
        if s["type"] == "file":
            p = work / "out" / data[name]
            if (not FILE.fullmatch(data[name]) or p.is_symlink() or not p.is_file() or p.resolve().parent != out_dir
                    or p.suffix.lower() not in OUT_EXT):
                raise OmniError(bad + f"{name} aponta para um arquivo fora da pasta de saída ou de tipo não aceito.")
            if p not in files:
                files.append(p)
    if sum(p.stat().st_size for p in files) > limit:
        raise OmniError(bad + "arquivos acima do limite declarado.")
    return data, files


def run_extension(extension: str, operation: str, params: dict | None = None) -> dict:
    """Executa uma operação de extensão habilitada (isolada: sem rede e sem acesso aos seus arquivos)."""
    if problem := host.sandbox_problem():
        raise OmniError(f"Extensões só rodam isoladas, e aqui não dá: {problem}.")
    _installed(extension)
    on = _state().get(extension)
    if not on:
        raise OmniError(f"Permissão negada: a extensão '{extension}' não está habilitada. O usuário habilita no "
                        f"terminal: python -m omnivision.extensions enable {extension}")
    d = root() / extension / str(on.get("version"))
    if str(on.get("version")) not in _installed(extension) or _hash(d) != on.get("sha256"):
        raise OmniError("Permissão negada: a extensão mudou desde a habilitação; revise e habilite de novo.")
    m = load_manifest(d)
    op = m["operations"].get(operation)
    if not op:
        raise OmniError(f"Operação não declarada pela extensão: {operation}.")
    limit = m["limits"]["max_output_mb"] * 1024**2
    base = safe_output(config().cache_dir / "extensions" / ".keep").parent
    with tempfile.TemporaryDirectory(dir=base) as tmp:
        work = Path(tmp).resolve()
        (work / "out").mkdir()
        request = {"api": API, "operation": operation, "inputs": _inputs(op["inputs"], params or {}, work),
                   "output_dir": str(work / "out"), "response": str(work / "response.json")}
        (work / "request.json").write_text(json.dumps(request), encoding="utf-8")
        env = {"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work), "LANG": "C.UTF-8"}
        try:
            run(host.sandboxed([sys.executable, "-I", "-B", "-c", BOOT, str(limit), str(MEMORY), str(d / m["entry"]),
                                str(work / "request.json")], [d.resolve()], work), timeout=m["limits"]["timeout_s"], env=env)
        except OmniError as exc:
            msg = str(exc).replace(str(work), "<trabalho>").replace(str(d), "<extensão>") \
                          .replace(str(Path.home()), "~")
            raise OmniError(f"A extensão '{extension}' falhou: {msg[:600]}") from exc
        data, files = _outputs(op["outputs"], work, limit)
        saved = {}
        if files:  # só depois de tudo conferido; a pasta nova aparece completa
            exports = config().exports_dir / "extensions" / extension
            exports.mkdir(parents=True, exist_ok=True)
            stage = Path(tempfile.mkdtemp(dir=exports, prefix=time.strftime("%Y%m%d-%H%M%S-")))
            safe_output(stage / "x")
            for p in files:
                shutil.move(p, stage / p.name)
            saved = {n: str(stage / data[n]) for n, s in op["outputs"].items() if s["type"] == "file"}
    return {"extension": extension, "version": m["version"], "result": data | saved}


def main(argv: list[str]) -> int:
    actions = {"list": list_extensions, "install": install, "enable": enable, "disable": disable, "remove": remove}
    if not argv or argv[0] not in actions:
        print("uso: python -m omnivision.extensions list | install PASTA | enable ID [VERSÃO] | disable ID | "
              "remove ID [VERSÃO]")
        return 2
    try:
        if argv[0] == "enable" and len(argv) > 1:
            if not sys.stdin.isatty():
                raise OmniError("Habilitar exige um terminal interativo.")
            print("Esta extensão rodará isolada, sem rede e sem acesso aos seus arquivos, mas verá os arquivos que você enviar a ela.\nSó habilite código que você leu.")
            if input(f"Digite '{argv[1]}' para habilitar: ").strip() != argv[1]:
                raise OmniError("Nada foi habilitado.")
        print(json.dumps(actions[argv[0]](*argv[1:]), ensure_ascii=False, indent=1))
    except (OmniError, TypeError) as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
