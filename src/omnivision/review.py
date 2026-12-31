"""Pacote portátil de projeto e revisão entre perfis, sem rede.

Os papéis (owner, editor, reviewer) são uma SIMULAÇÃO LOCAL: o nome é declarado por quem chama, não há autenticação.
O pacote é um .zip sem caminhos da máquina de origem: a mídia vira `media://<hash><ext>` e é religada no destino.
Textos vindos de um pacote são conteúdo não confiável.
"""

from __future__ import annotations

import json
import re
import shutil
import stat
import tempfile
import time
import uuid
import zipfile
from pathlib import Path

from . import projects, timeline
from .core import (MEDIA_EXT, OmniError, config, content_id, file_lock, safe_output, safe_path, write_atomic)
from .memory import DOMAINS

PACKAGE = 1
ROLES = {"owner": {"comment", "decide", "resolve", "propose", "roles"},
         "editor": {"comment", "resolve", "propose"},
         "reviewer": {"comment", "decide"}}
DECISIONS = ("aprovado", "rejeitado", "reaberto")
REF = re.compile(r"media://([0-9a-f]{32})(\.[a-z0-9]{1,5})")
ENTRY = re.compile(r"(package|project|brief|review)\.json|versions/v\d{3,6}\.json|media/[0-9a-f]{32}\.[a-z0-9]{1,5}"
                   r"|preview\.mp4")
# caminho absoluto ou ~/ em texto livre: corta daí até o fim, porque nomes com espaço não têm fim reconhecível
LOCAL = re.compile(r"(?:file://|~[\w.-]*[\\/]|(?<![\w/.])/(?=[^/\s][^/\n]*/)|(?<!\w)[A-Za-z]:\\|\\\\).*", re.S)
MAX_JSON = 2 * 1024**2
MAX_JSON_TOTAL = 16 * 1024**2  # somados: cada MB de JSON ocupa dezenas de MB depois de lido
MAX_ENTRIES = 500


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _scrub(value):
    if isinstance(value, str):
        if REF.fullmatch(value):
            return value
        return LOCAL.sub("<caminho>", value.replace(str(Path.home()), "~"))
    if isinstance(value, dict):
        return {_scrub(k): _scrub(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_scrub(v) for v in value]
    return value


def _text(value, limit: int, what: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        raise OmniError(f"{what} inválido (1 a {limit} caracteres).")
    return value.strip()


# --------------------------------------------------------------------------- referências de mídia
def _slots(tl: dict):
    """(objeto, chave) de cada lugar da timeline que aponta para um arquivo."""
    for part in ("video", "overlays", "audio"):
        for c in tl.get(part) or []:
            if isinstance(c, dict):
                yield c, "src"
    if isinstance(tl.get("look"), dict) and tl["look"].get("lut"):
        yield tl["look"], "lut"


def _check_portable(tl) -> dict:
    """Timeline vinda de fora não pode apontar para arquivo desta máquina."""
    if not isinstance(tl, dict) or not all(isinstance(tl.get(p) or [], list) for p in ("video", "overlays", "audio")):
        raise OmniError("Pacote inválido: timeline malformada.")
    if not isinstance(tl.get("look") or {}, dict):  # uma lista de pares passaria pela conferência do lut
        raise OmniError("Pacote inválido: look malformado.")
    for obj, key in _slots(tl):
        v = obj.get(key)
        if not isinstance(v, str) or not (REF.fullmatch(v) or re.fullmatch(r"color:#[0-9a-fA-F]{6}", v)):
            raise OmniError("Pacote inválido: a timeline aponta para um arquivo fora do pacote.")
    return tl


def _cid(value: str, known: dict) -> str | None:
    """Hash do conteúdo por trás de um `src` (referência, caminho conhecido ou arquivo presente)."""
    if m := REF.fullmatch(value):
        return m[1]
    if value in known:
        return known[value]
    p = Path(value)
    return content_id(p) if not value.startswith("color:") and p.is_file() else None


def _known(project: str) -> dict:
    return {s["path"]: s["content_id"] for s in projects.manifest(project)["sources"]}


def _portable(tl: dict, known: dict, media: dict) -> dict:
    tl = json.loads(json.dumps(tl))
    for obj, key in _slots(tl):
        v = obj[key]
        if v.startswith("color:") or REF.fullmatch(v):
            continue
        cid = _cid(v, known)
        if not cid:
            raise OmniError(f"Mídia ausente, sem como identificar: {Path(v).name}. Religue antes de exportar.")
        ref = f"media://{cid}{Path(v).suffix.lower()}"
        media[cid] = (ref, v)
        obj[key] = ref
    return _scrub(tl)


# --------------------------------------------------------------------------------- estado
def _load(project: str) -> dict:
    f = projects.folder(project) / "review" / "review.json"
    if not f.is_file():
        return {"roles": {}, "comments": [], "decisions": [], "exports": {}}
    return projects._read(f)


def _store(project: str, data: dict) -> None:
    d = projects.folder(project) / "review"
    d.mkdir(exist_ok=True)
    write_atomic(d / "review.json", json.dumps(data, ensure_ascii=False, indent=1))


def _lock(project: str):
    return file_lock(projects.folder(project) / ".review.lock")


def _allow(data: dict, person: str, action: str) -> str:
    person = _text(person, 60, "Nome do revisor")
    role = data["roles"].get(person)
    if not role:
        raise OmniError(f"'{person}' não tem papel neste projeto (set_reviewer_role).")
    if action not in ROLES[role]:
        raise OmniError(f"O papel {role} não permite esta ação ({action}).")
    return person


def set_reviewer_role(project: str, person: str, role: str, by: str = "") -> dict:
    """Define o papel de um perfil (simulação local). O primeiro perfil precisa ser o owner."""
    person = _text(person, 60, "Nome do revisor")
    if role not in ROLES:
        raise OmniError(f"role deve ser um de: {', '.join(ROLES)}")
    with _lock(project):
        data = _load(project)
        if data["roles"]:
            _allow(data, by, "roles")
            if role != "owner" and data["roles"].get(person) == "owner" \
                    and list(data["roles"].values()).count("owner") == 1:
                raise OmniError("O projeto precisa de ao menos um owner.")
        elif role != "owner":
            raise OmniError("O primeiro perfil do projeto precisa ser o owner.")
        data["roles"][person] = role
        _store(project, data)
    return {"roles": data["roles"], "identity": "simulação local, sem autenticação"}


def _anchor(tl: dict, known: dict, t: float) -> dict | None:
    for c, pos in zip(tl["video"], timeline.layout(tl)):
        start = pos["start"] / tl["fps"]
        if start - 1e-6 <= t < start + pos["frames"] / tl["fps"]:
            cid = _cid(c["src"], known) or c["src"]
            return {"clip": c.get("id"), "cid": cid, "src_time": round(c["in"] + (t - start) * c.get("speed", 1), 4)}
    return None


def _locate(tl: dict, known: dict, anchor: dict | None) -> float | None:
    if not anchor:
        return None
    found = None
    for c, pos in zip(tl["video"], timeline.layout(tl)):
        t = anchor["src_time"]
        if (_cid(c["src"], known) or c["src"]) == anchor["cid"] and c["in"] - 1e-3 <= t <= c["out"] + 1e-3:
            where = pos["start"] / tl["fps"] + (t - c["in"]) / c.get("speed", 1)
            if c.get("id") == anchor["clip"]:
                return round(where, 3)
            found = found if found is not None else round(where, 3)
    return found


def add_comment(project: str, author: str, text: str, time_s: float, end_s: float | None = None,
                version: int = 0) -> dict:
    """Comentário preso à versão, ao instante e ao trecho da fonte."""
    text = _text(text, 2000, "Comentário")
    version = version or projects.manifest(project)["timeline_version"]
    tl = projects.load_timeline(project, version)
    total = timeline.duration(tl)
    if not 0 <= float(time_s) <= total or (end_s is not None and not float(time_s) <= float(end_s) <= total):
        raise OmniError(f"Instante fora do vídeo (0 a {total:.2f} s).")
    anchor = _anchor(tl, _known(project), float(time_s))
    with _lock(project):
        data = _load(project)
        author = _allow(data, author, "comment")
        c = {"id": uuid.uuid4().hex[:12], "author": author, "text": text, "version": version,
             "time_s": round(float(time_s), 3), "end_s": None if end_s is None else round(float(end_s), 3),
             "anchor": anchor, "status": "aberto", "history": [{"at": _now(), "by": author, "event": "criado"}]}
        data["comments"].append(c)
        _store(project, data)
    return c


def resolve_comment(project: str, comment: str, by: str, reopen: bool = False) -> dict:
    with _lock(project):
        data = _load(project)
        by = _allow(data, by, "resolve")
        c = next((c for c in data["comments"] if c["id"] == comment), None)
        if not c:
            raise OmniError("Comentário não encontrado.")
        c["status"] = "aberto" if reopen else "resolvido"
        c["history"].append({"at": _now(), "by": by, "event": "reaberto" if reopen else "resolvido"})
        _store(project, data)
    return c


def decide_review(project: str, by: str, decision: str, expected_version: int, note: str = "") -> dict:
    """Aprova, rejeita ou reabre a versão que o revisor realmente viu."""
    if decision not in DECISIONS:
        raise OmniError(f"decision deve ser um de: {', '.join(DECISIONS)}")
    with _lock(project):
        data = _load(project)
        by = _allow(data, by, "decide")
        current = projects.manifest(project)["timeline_version"]
        if expected_version != current:
            raise OmniError(f"Conflito: o projeto está na v{current} e a decisão é sobre a v{expected_version}. "
                            "Nada foi gravado.")
        data["decisions"].append({"id": uuid.uuid4().hex[:12], "by": by, "decision": decision, "version": current,
                                  "note": str(note)[:500], "at": _now()})
        _store(project, data)
    return {"version": current, "decision": decision}


def list_review(project: str) -> dict:
    """Comentários recolocados na versão atual (deslocados ou órfãos) e situação da aprovação."""
    data, current = _load(project), projects.manifest(project)["timeline_version"]
    comments = [dict(c) for c in data["comments"]]
    if comments and current:
        tl, known = projects.load_timeline(project), _known(project)
        for c in comments:
            now = c["time_s"] if c["version"] == current else _locate(tl, known, c["anchor"])
            c["placement"] = "órfão" if now is None else "mantido" if abs(now - c["time_s"]) < 0.05 else "deslocado"
            c["current_time_s"] = now
            c["shift_s"] = None if now is None else round(now - c["time_s"], 3)
    valid = [d for d in data["decisions"] if d["version"] == current]
    return {"version": current, "approval": valid[-1]["decision"] if valid else "pendente", "roles": data["roles"],
            "comments": comments, "decisions": data["decisions"]}


# --------------------------------------------------------------------------------- pacote
def _zip(out: Path, texts: dict[str, object], files: dict[str, Path]) -> None:
    fd, tmp = tempfile.mkstemp(dir=out.parent, suffix=".tmp")
    open(fd, "wb").close()
    try:
        with zipfile.ZipFile(tmp, "w") as z:
            for name, data in texts.items():
                z.writestr(name, json.dumps(data, ensure_ascii=False, indent=1), zipfile.ZIP_DEFLATED)
            for name, path in files.items():
                z.write(path, name, zipfile.ZIP_STORED)
        Path(tmp).rename(out)
    finally:
        Path(tmp).unlink(missing_ok=True)


def export_package(project: str, include_media: bool = False, include_preview: bool = False) -> dict:
    """Pacote portátil (.zip) para outro perfil. Mídia e prévia só entram se pedidas."""
    d, m = projects.folder(project), projects.manifest(project)
    known, media, versions = _known(project), {}, {}
    for v in projects.list_versions(project):
        raw = projects._read(d / "versions" / f"v{v['version']:03d}.json")
        versions[f"versions/v{v['version']:03d}.json"] = {
            "note": _scrub(raw.get("note", "")), "at": raw.get("at"),
            "timeline": _portable(raw["timeline"], known, media)}
    for s in m["sources"]:
        ref = REF.fullmatch(s["path"])
        media.setdefault(s["content_id"],
                         (s["path"] if ref else f"media://{s['content_id']}{Path(s['path']).suffix.lower()}", s["path"]))
    files, missing = {}, []
    if include_media:
        for cid, (ref, path) in media.items():
            if Path(path).is_file():
                p = safe_path(path, MEDIA_EXT | {".cube"})
                if content_id(p) != cid:
                    raise OmniError(f"A mídia {p.name} mudou desde que entrou no projeto; nada foi exportado.")
                files["media/" + ref.removeprefix("media://")] = p
            else:
                missing.append(cid)
    if include_preview:
        previews = sorted((d / "previews").glob("*.mp4"), key=lambda p: p.stat().st_mtime)
        if not previews:
            raise OmniError("O projeto ainda não tem prévia; rode render_preview.")
        files["preview.mp4"] = safe_path(previews[-1])
    package = uuid.uuid4().hex
    base = m["timeline_version"]
    meta = {"package": PACKAGE, "kind": "project", "id": package, "base_version": base, "exported": _now()}
    project_json = _scrub({"name": m["name"], "domain": m.get("domain", ""), "timeline_version": base}) | {
        "sources": [{"path": ref, "content_id": cid, "name": _scrub(Path(path).name)}
                    for cid, (ref, path) in media.items()]}
    with _lock(project):
        data = _load(project)
        texts = {"package.json": meta, "project.json": project_json, **versions,
                 "review.json": _scrub({k: data[k] for k in ("roles", "comments", "decisions")})}
        if (d / "brief.json").is_file():
            texts["brief.json"] = _scrub(projects._read(d / "brief.json"))
        out = safe_output(projects.out_file(project, "exports", f"{m['id']}_pacote.zip"))
        _zip(out, texts, files)
        data["exports"][package] = base  # o dono confia neste registro, não no número que voltar no arquivo
        _store(project, data)
    return {"package": str(out), "base_version": base, "media": len([f for f in files if f.startswith("media/")]),
            "missing_media": len(missing)}


def _open(path: str) -> tuple[zipfile.ZipFile, dict]:
    p = safe_path(path, {".zip"})
    try:
        z = zipfile.ZipFile(p)
    except (zipfile.BadZipFile, OSError) as exc:
        raise OmniError("Pacote inválido: não é um zip legível.") from exc
    try:
        infos = z.infolist()
        names = [i.filename for i in infos]
        if len(infos) > MAX_ENTRIES or len(set(names)) != len(names):
            raise OmniError("Pacote inválido: entradas demais ou repetidas.")
        for i in infos:
            mode = i.external_attr >> 16
            if not ENTRY.fullmatch(i.filename) or (stat.S_IFMT(mode) not in (0, stat.S_IFREG)) or i.flag_bits & 1:
                raise OmniError(f"Pacote recusado: entrada não permitida ({i.filename[:80]!r}).")
            if i.filename.endswith(".json") and i.file_size > MAX_JSON:
                raise OmniError("Pacote recusado: JSON grande demais.")
        if sum(i.file_size for i in infos if i.filename.endswith(".json")) > MAX_JSON_TOTAL:
            raise OmniError("Pacote recusado: versões demais ou grandes demais.")
        if sum(i.file_size for i in infos) > config().max_file_gb * 1024**3:
            raise OmniError("Pacote recusado: conteúdo acima do limite de tamanho.")
        meta = _json(z, "package.json")
        if not isinstance(meta.get("package"), int) or meta["package"] != PACKAGE:
            raise OmniError("Pacote de versão incompatível.")
    except BaseException:
        z.close()
        raise
    return z, meta


def _json(z: zipfile.ZipFile, name: str) -> dict:
    try:
        data = json.loads(z.read(name))
    except (KeyError, ValueError, RecursionError, zipfile.BadZipFile, NotImplementedError) as exc:
        raise OmniError(f"Pacote inválido: {name} ausente ou corrompido.") from exc
    if not isinstance(data, dict):
        raise OmniError(f"Pacote inválido: {name}.")
    return data


def _review_in(data: dict) -> dict:
    """Refaz comentários e decisões campo a campo; o que vier a mais ou fora de tipo é recusado."""
    try:
        comments = []
        for c in data["comments"]:
            a = c["anchor"]
            comments.append({
                "id": _text(c["id"], 40, "id"), "author": _text(c["author"], 60, "autor"),
                "text": _text(c["text"], 2000, "texto"), "version": int(c["version"]), "time_s": float(c["time_s"]),
                "end_s": None if c["end_s"] is None else float(c["end_s"]),
                "anchor": None if a is None else {"clip": str(a["clip"])[:80], "cid": str(a["cid"])[:40],
                                                  "src_time": float(a["src_time"])},
                "status": "resolvido" if c["status"] == "resolvido" else "aberto",
                "history": [{k: str(h[k])[:60] for k in ("at", "by", "event")} for h in c["history"][:100]]})
        decisions = []
        for d in data["decisions"]:
            if d["decision"] not in DECISIONS:
                raise ValueError("decision")
            decisions.append({"id": _text(d["id"], 40, "id"), "by": _text(d["by"], 60, "autor"),
                              "decision": d["decision"], "version": int(d["version"]),
                              "note": str(d["note"])[:500], "at": str(d["at"])[:30]})
        roles = {_text(k, 60, "nome"): v for k, v in data.get("roles", {}).items() if v in ROLES}
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError) as exc:
        raise OmniError("Pacote inválido: revisão malformada.") from exc
    if len(comments) > 2000 or len(decisions) > 2000:
        raise OmniError("Pacote inválido: revisão grande demais.")
    return {"roles": roles, "comments": comments, "decisions": decisions}


def import_package(path: str, name: str = "") -> dict:
    """Abre um pacote como projeto novo. Nada existente é sobrescrito; extensões nunca são carregadas."""
    z, meta = _open(path)
    with z:
        if meta.get("kind") != "project":
            raise OmniError("Este arquivo é um retorno de revisão: use import_review.")
        pj = _json(z, "project.json")
        name = name or _text(pj.get("name"), 120, "Nome do projeto")
        dst = projects.studio_root() / "Projects" / projects.slug(name)
        if dst.exists():
            raise OmniError(f"Já existe um projeto '{dst.name}'; informe outro name.")
        versions = {}
        for n in z.namelist():
            if n.startswith("versions/"):
                v = _json(z, n)
                versions[n] = {"note": str(v.get("note", ""))[:300], "at": str(v.get("at"))[:30],
                               "timeline": _check_portable(v.get("timeline"))}
        try:
            base = int(meta["base_version"])
            package = _text(meta["id"], 40, "id")
            sources = [{"path": s["path"], "content_id": REF.fullmatch(s["path"])[1]} for s in pj["sources"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise OmniError("Pacote inválido: project.json.") from exc
        if base and f"versions/v{base:03d}.json" not in versions:
            raise OmniError("Pacote inválido: falta a versão atual.")
        review = _review_in(_json(z, "review.json"))
        tmp = Path(tempfile.mkdtemp(dir=dst.parent, prefix=".import-"))
        try:
            for f in (*projects.FOLDERS, "review"):
                (tmp / f).mkdir()
            safe_output(tmp / "x")
            linked = _extract(z, tmp, dst)
            for s in sources:
                s["path"] = linked.get(s["path"], s["path"])
            for n, v in versions.items():
                for obj, key in _slots(v["timeline"]):
                    obj[key] = linked.get(obj[key], obj[key])
                write_atomic(tmp / n, json.dumps(v, ensure_ascii=False, indent=1))
            domain = pj.get("domain") if pj.get("domain") in DOMAINS else ""
            m = {"schema": projects.SCHEMA, "name": name, "id": dst.name, "domain": domain, "status": "ativo",
                 "created": _now(), "timeline_version": base, "sources": sources,
                 "package": {"id": package, "base_version": base}}
            projects._save(tmp, m)
            write_atomic(tmp / "review" / "review.json",
                         json.dumps(review | {"exports": {}}, ensure_ascii=False, indent=1))
            if "brief.json" in z.namelist():
                write_atomic(tmp / "brief.json", json.dumps(_json(z, "brief.json"), ensure_ascii=False))
            tmp.rename(dst)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    projects.log_event(dst.name, "pacote importado", package=package, base_version=base)
    return {"project": dst.name, "base_version": base,
            "unlinked_media": sum(1 for s in sources if REF.fullmatch(s["path"]))}


def _extract(z: zipfile.ZipFile, tmp: Path, final: Path) -> dict:
    """Extrai mídia e prévia com nomes já validados e confere o hash. Devolve referência -> caminho final."""
    linked = {}
    for info in z.infolist():
        if info.filename.startswith("media/"):
            sub = Path("assets") / Path(info.filename).name
        elif info.filename == "preview.mp4":
            sub = Path("previews") / "preview.mp4"
        else:
            continue
        if Path(sub).suffix not in MEDIA_EXT | {".cube"}:
            raise OmniError("Pacote recusado: tipo de mídia não aceito.")
        if shutil.disk_usage(tmp).free < info.file_size + config().min_free_disk_gb * 1024**3:
            raise OmniError("Espaço em disco insuficiente para o pacote.")
        try:
            with z.open(info) as src, (tmp / sub).open("xb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        except (zipfile.BadZipFile, NotImplementedError, EOFError) as exc:
            raise OmniError("Pacote inválido: mídia corrompida.") from exc
        if sub.parts[0] == "assets":
            if content_id(tmp / sub) != sub.stem:
                raise OmniError("Pacote recusado: a mídia não corresponde ao hash declarado.")
            linked[f"media://{sub.name}"] = str(final / sub)
    return linked


def relink_media(project: str, files: list[str]) -> dict:
    """Religa as referências `media://` a arquivos locais com o mesmo conteúdo."""
    found = {}
    for f in files:
        p = safe_path(f, MEDIA_EXT | {".cube"})
        found[content_id(p)] = str(p)
    d = projects.folder(project)
    with file_lock(d / ".lock"):
        m = projects.manifest(project)
        matched = set()

        def link(value: str) -> str:
            r = REF.fullmatch(value)
            if r and r[1] in found and Path(found[r[1]]).suffix.lower() == r[2]:
                matched.add(r[1])
                return found[r[1]]
            return value

        for s in m["sources"]:
            s["path"] = link(s["path"])
        for f in sorted((d / "versions").glob("v*.json")):
            v = projects._read(f)
            for obj, key in _slots(v["timeline"]):
                obj[key] = link(obj[key])
            write_atomic(f, json.dumps(v, ensure_ascii=False, indent=1))
        projects._save(d, m)
    return {"linked": len(matched), "unmatched_files": len(found) - len(matched),
            "unlinked_media": sum(1 for s in m["sources"] if REF.fullmatch(s["path"]))}


def export_review(project: str, author: str) -> dict:
    """No perfil que recebeu o pacote: devolve comentários, decisões e, se houver, a timeline proposta."""
    m = projects.manifest(project)
    origin = m.get("package")
    if not origin:
        raise OmniError("Este projeto não veio de um pacote.")
    author = _text(author, 60, "Nome do revisor")
    with _lock(project):
        data = _load(project)
        _allow(data, author, "comment")
        texts = {"package.json": {"package": PACKAGE, "kind": "review", "id": origin["id"], "author": author,
                                  "base_version": origin["base_version"], "exported": _now()},
                 "review.json": _scrub({k: data[k] for k in ("roles", "comments", "decisions")})}
        if m["timeline_version"] > origin["base_version"]:
            tl = _portable(projects.load_timeline(project), _known(project), {})
            texts[f"versions/v{m['timeline_version']:03d}.json"] = {"timeline": tl}
        out = safe_output(projects.out_file(project, "exports", f"{m['id']}_revisao.zip"))
        _zip(out, texts, {})
    return {"review": str(out), "proposes_changes": len(texts) > 2}


def import_review(project: str, path: str) -> dict:
    """No projeto de origem: junta comentários (nunca apaga) e recusa decisão ou edição feita sobre versão antiga."""
    z, meta = _open(path)
    with z:
        if meta.get("kind") != "review":
            raise OmniError("Este arquivo não é um retorno de revisão.")
        incoming = _review_in(_json(z, "review.json"))
        proposals = [_check_portable(_json(z, n).get("timeline")) for n in z.namelist() if n.startswith("versions/")]
    author = _text(meta.get("author"), 60, "autor")
    d = projects.folder(project)
    with _lock(project):
        data = _load(project)
        base = data["exports"].get(str(meta.get("id")))
        if base is None:
            raise OmniError("Este retorno não é de um pacote exportado por este projeto.")
        # quem não está na tabela do dono entra como reviewer; o papel declarado no arquivo não vale
        role = data["roles"].get(author, "reviewer")
        current = projects.manifest(project)["timeline_version"]
        have = {c["id"]: c for c in data["comments"]}
        new = [c for c in incoming["comments"] if c["id"] not in have and c["author"] == author]
        data["comments"] += new
        seen = {x["id"] for x in data["decisions"]}
        applied, conflicts = 0, []
        for x in incoming["decisions"]:
            if x["id"] in seen or x["by"] != author:
                continue
            if "decide" not in ROLES[role]:
                conflicts.append({"kind": "decisão", "reason": f"o papel {role} não decide"})
            elif x["version"] != current or base != current:
                conflicts.append({"kind": "decisão", "reason": f"feita sobre a v{x['version']}; o projeto está na "
                                                              f"v{current}"})
            else:
                data["decisions"].append(x)
                applied += 1
        version = None
        if proposals:
            tl = proposals[-1]
            if "propose" not in ROLES[role]:
                reason = f"o papel {role} não propõe edições"
            elif base != current:
                reason = f"partiu da v{base}; o projeto está na v{current}"
            else:
                reason = ""
                local = {c: p for p, c in _known(project).items()}
                for v in projects.list_versions(project):
                    for obj, key in _slots(projects.load_timeline(project, v["version"])):
                        if cid := _cid(obj[key], {}):
                            local[cid] = obj[key]
                for obj, key in _slots(tl):
                    if r := REF.fullmatch(obj[key]):
                        if r[1] not in local:
                            raise OmniError("A edição proposta usa mídia que este projeto não tem; nada foi gravado.")
                        obj[key] = local[r[1]]
                version = projects.save_timeline(project, tl, f"proposta de {author}", base_version=current)["version"]
            if reason:  # o trabalho do outro lado fica guardado para comparação
                (d / "review" / "conflicts").mkdir(parents=True, exist_ok=True)
                kept = d / "review" / "conflicts" / f"{uuid.uuid4().hex[:12]}.json"
                write_atomic(kept, json.dumps({"author": author, "base_version": base, "timeline": tl},
                                              ensure_ascii=False, indent=1))
                conflicts.append({"kind": "edição", "reason": reason, "kept": str(kept.relative_to(d))})
        for c in new:  # versão que só existiu do outro lado: fica fora do número local e é recolocada pela fonte
            if c["version"] > base and c["version"] != version:
                c["version"] = 0
        _store(project, data)
    return {"comments_added": len(new), "decisions_applied": applied, "new_version": version, "conflicts": conflicts}
