"""Projetos criativos em disco: manifesto, briefing, timeline versionada, entregas e histórico."""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from .core import OmniError, config, content_id, file_lock, safe_path, write_atomic
from .memory import DOMAINS, fold

SCHEMA = 1
FOLDERS = ("versions", "previews", "exports", "editable", "reports", "assets")
STUDIO = ("Projects", "Assets", "References", "Styles", "Templates", "Exports", "Archive")


def studio_root() -> Path:
    root = config().studio_dir
    for name in STUDIO:
        (root / name).mkdir(parents=True, exist_ok=True)
    return root


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", fold(name)).strip("-")[:60]
    if not s:
        raise OmniError("Nome de projeto inválido.")
    return s


def folder(project: str) -> Path:
    d = config().studio_dir / "Projects" / slug(project)
    if not (d / "project.json").is_file():
        raise OmniError(f"Projeto não encontrado: {project}. Use list_projects.")
    return d


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise OmniError(f"Arquivo do projeto ilegível: {path.name} ({type(exc).__name__})") from exc


def manifest(project: str) -> dict:
    m = _read(folder(project) / "project.json")
    if m.get("schema", 0) > SCHEMA:
        raise OmniError("Projeto criado por uma versão mais nova do OmniVision.")
    return m


def _save(d: Path, m: dict) -> None:
    m["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    write_atomic(d / "project.json", json.dumps(m, ensure_ascii=False, indent=1))


def log_event(project: str, event: str, **data) -> None:
    line = json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event, **data}, ensure_ascii=False)
    with (folder(project) / "history.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def create_project(name: str, domain: str = "", sources: list[str] | None = None, brief: dict | None = None) -> dict:
    """Cria a pasta do projeto. As mídias são referenciadas pelo caminho, nunca copiadas."""
    if domain and domain not in DOMAINS:
        raise OmniError(f"domain deve ser um de: {', '.join(DOMAINS)}")
    files = [safe_path(s) for s in sources or []]
    d = studio_root() / "Projects" / slug(name)
    try:
        d.mkdir(mode=0o700)
    except FileExistsError:
        raise OmniError(f"Já existe um projeto '{slug(name)}'.") from None
    for f in FOLDERS:
        (d / f).mkdir()
    m = {"schema": SCHEMA, "name": name, "id": slug(name), "domain": domain, "status": "ativo",
         "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "timeline_version": 0,
         "sources": [{"path": str(f), "content_id": content_id(f)} for f in files]}
    _save(d, m)
    if brief:
        write_atomic(d / "brief.json", json.dumps(brief, ensure_ascii=False, indent=1))
    log_event(name, "criado", sources=len(files))
    return {"project": m["id"], "path": str(d), "sources": len(files)}


def create_numbered(name: str, domain: str = "", sources: list[str] | None = None, brief: dict | None = None) -> dict:
    """Como create_project, mas acrescenta 2, 3... quando o nome (gerado, não escolhido pelo usuário) já existe."""
    base = studio_root() / "Projects"
    for n in range(1, 1000):
        candidate = name if n == 1 else f"{name[:70]} {n}"
        if not (base / slug(candidate)).exists():
            return create_project(candidate, domain, sources, brief)
    raise OmniError(f"Há projetos demais com o nome '{name}'.")


def list_projects(archived: bool = False) -> list[dict]:
    root = config().studio_dir / ("Archive" if archived else "Projects")
    out = []
    for f in root.glob("*/project.json"):
        try:
            m = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            continue
        out.append({k: m.get(k) for k in ("id", "name", "domain", "updated", "timeline_version")})
    return sorted(out, key=lambda m: m["updated"] or "", reverse=True)


def add_sources(project: str, sources: list[str]) -> dict:
    d = folder(project)
    with file_lock(d / ".lock"):
        m = manifest(project)
        known = {s["path"] for s in m["sources"]}
        for s in sources:
            p = safe_path(s)
            if str(p) not in known:
                m["sources"].append({"path": str(p), "content_id": content_id(p)})
        _save(d, m)
    return {"sources": len(m["sources"])}


def get_project(project: str) -> dict:
    """Situação do projeto: fontes ausentes ou alteradas, versões, entregas e últimos eventos."""
    d, m = folder(project), manifest(project)
    sources = []
    for s in m["sources"]:
        p = Path(s["path"])
        state = "ausente" if not p.is_file() else "ok" if content_id(p) == s["content_id"] else "alterada"
        sources.append({"path": s["path"], "state": state})
    files = {f: sorted(str(x.relative_to(d)) for x in (d / f).iterdir() if x.is_file())
             for f in ("previews", "exports", "editable", "reports")}
    hist = (d / "history.jsonl").read_text(encoding="utf-8").splitlines()[-8:] if (d / "history.jsonl").is_file() else []
    return m | {"path": str(d), "sources": sources, "files": files, "versions": list_versions(project),
                "brief": _read(d / "brief.json") if (d / "brief.json").is_file() else None,
                "recent": [json.loads(h) for h in hist]}


# --------------------------------------------------------------------------------- versões
def save_timeline(project: str, tl: dict, note: str = "", base_version: int | None = None) -> dict:
    from .timeline import validate
    d = folder(project)
    tl = validate(tl)
    with file_lock(d / ".lock"):
        m = manifest(project)
        if base_version is not None and base_version != m["timeline_version"]:  # outro cliente gravou depois da leitura
            raise OmniError(f"O projeto mudou (agora na v{m['timeline_version']}, a edição partiu da v{base_version}). "
                            "Recarregue e refaça; nada foi gravado.")
        n = max([v["version"] for v in list_versions(project)], default=0) + 1
        write_atomic(d / "versions" / f"v{n:03d}.json",
                     json.dumps({"note": note, "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "timeline": tl},
                                ensure_ascii=False, indent=1))
        m["timeline_version"] = n
        _save(d, m)
    log_event(project, "versão salva", version=n, note=note)
    return {"project": m["id"], "version": n}


def load_timeline(project: str, version: int = 0) -> dict:
    d = folder(project)
    n = version or manifest(project)["timeline_version"]
    f = d / "versions" / f"v{int(n):03d}.json"
    if not n or not f.is_file():
        raise OmniError(f"O projeto não tem a versão {n or 'atual'} da timeline.")
    return _read(f)["timeline"]


def list_versions(project: str) -> list[dict]:
    out = []
    for f in sorted((folder(project) / "versions").glob("v*.json")):
        v = _read(f)
        out.append({"version": int(f.stem[1:]), "note": v.get("note", ""), "at": v.get("at")})
    return out


def restore_version(project: str, version: int) -> dict:
    """Volta a uma versão anterior criando uma nova; nada é apagado."""
    return save_timeline(project, load_timeline(project, version), f"restaurada da v{version}")


def duplicate_project(project: str, new_name: str) -> dict:
    src, dst = folder(project), config().studio_dir / "Projects" / slug(new_name)
    if dst.exists():
        raise OmniError(f"Já existe um projeto '{slug(new_name)}'.")
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("previews", "exports", ".lock"))
    for f in ("previews", "exports"):
        (dst / f).mkdir()
    m = _read(dst / "project.json") | {"name": new_name, "id": slug(new_name)}
    _save(dst, m)
    return {"project": m["id"], "path": str(dst)}


def archive_project(project: str, restore: bool = False) -> dict:
    """Move para Archive (ou de volta). Não apaga nada."""
    root = studio_root()
    a, b = (root / "Archive", root / "Projects") if restore else (root / "Projects", root / "Archive")
    src, dst = a / slug(project), b / slug(project)
    if not (src / "project.json").is_file():
        raise OmniError(f"Projeto não encontrado em {a.name}: {project}")
    if dst.exists():
        raise OmniError(f"Já existe '{dst.name}' em {b.name}.")
    src.rename(dst)
    return {"project": dst.name, "path": str(dst)}


def out_file(project: str, sub: str, name: str) -> Path:
    """Caminho livre para uma entrega: nunca sobrescreve uma anterior."""
    d = folder(project) / sub
    p, i = d / name, 2
    while p.exists():
        p = d / f"{Path(name).stem}_{i}{Path(name).suffix}"
        i += 1
    return p


def write_report(project: str, name: str, data: dict) -> str:
    p = out_file(project, "reports", name)
    write_atomic(p, json.dumps(data, ensure_ascii=False, indent=1))
    return str(p)
