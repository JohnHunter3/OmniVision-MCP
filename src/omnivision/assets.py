"""Acervo local: índice incremental de pastas escolhidas pelo usuário, com busca por texto e por imagem.

Só indexa pastas informadas. Guarda caminho, metadados, palavras-chave e um vetor visual; nunca copia arquivos.
A busca por conteúdo reaproveita as análises já feitas (fala, texto na tela, objetos) e aponta arquivo, tempo e modalidade.
"""

from __future__ import annotations

import contextlib
import datetime
import json
import os
import time
from pathlib import Path

import numpy as np

from .core import (AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, OmniError, config, content_id, digest, heavy_slot, local_path,
                   log, report)
from .media import get_metadata, load_frame
from .memory import fold
from .store import db, dumps

KINDS: dict[str, set[str]] = {
    "video": VIDEO_EXT, "audio": AUDIO_EXT, "image": IMAGE_EXT, "model3d": {".blend", ".glb", ".gltf", ".obj", ".fbx", ".stl", ".usd", ".usdz"},
    "font": {".ttf", ".otf", ".woff2"}, "lut": {".cube", ".3dl"}, "midi": {".mid", ".midi"}, "instrument": {".sf2", ".sfz"},
    "project": {".kdenlive", ".mlt", ".rpp", ".otio", ".xcf", ".kra", ".psd", ".svg"}, "document": {".md", ".txt", ".pdf"}}
SKIP = {"node_modules", "__pycache__", ".git", ".venv", "venv", "cache", ".cache"}
HUES = [("vermelho", 0), ("laranja", 15), ("amarelo", 28), ("verde", 60), ("ciano", 90), ("azul", 112), ("roxo", 138), ("rosa", 160), ("vermelho", 180)]


def _kind(p: Path) -> str:
    return next((k for k, ext in KINDS.items() if p.suffix.lower() in ext), "")


def _roots() -> list[Path]:
    return [d.resolve() for d in config().allowed_dirs]


def _same(row, st) -> bool:
    """Arquivo inalterado desde a indexação (índices antigos guardavam o mtime em segundos)."""
    return row["size"] == st.st_size and row["mtime"] in (st.st_mtime_ns, int(st.st_mtime))


def _look(img: np.ndarray) -> list[str]:
    """Palavras simples de cor e luz, úteis para buscas como "iluminação azul"."""
    import cv2
    hsv = cv2.cvtColor(cv2.resize(img, (96, 96), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2HSV).reshape(-1, 3).astype(int)
    tags, v = [], hsv[:, 2].mean()
    tags.append("escuro" if v < 70 else "claro" if v > 175 else "")
    strong = hsv[(hsv[:, 1] > 80) & (hsv[:, 2] > 50)]
    if len(strong) > 0.12 * len(hsv):
        names = [min(HUES, key=lambda h: abs(h[1] - x))[0] for x in strong[:, 0]]
        tags += [n for n in set(names) if names.count(n) > 0.25 * len(names)]
    elif hsv[:, 1].mean() < 12:
        tags.append("preto e branco")
    return [t for t in tags if t]


def _describe(p: Path, kind: str) -> tuple[dict, list[str], np.ndarray | None]:
    info: dict = {}
    tags, vec = [kind], None
    if kind in ("video", "audio", "image"):
        m = get_metadata(str(p))
        info = {"duration_s": m.get("duration_s")}
        if v := m.get("video"):
            info |= {"width": v["width"], "height": v["height"]}
            tags.append("vertical" if v["height"] > v["width"] else "horizontal" if v["width"] > v["height"] else "quadrado")
        if kind in ("video", "image"):
            from .semantics import embed_images
            times = [0.0] if kind == "image" else [m["duration_s"] * q for q in (0.15, 0.5, 0.85)]
            frames = [load_frame(str(p), t, 384)[0] for t in times]
            for f in frames:
                tags += _look(f)
            try:
                with heavy_slot():
                    vec = embed_images(frames).mean(axis=0)
                vec /= np.linalg.norm(vec)
            except OmniError:
                vec = None  # modelo ausente: a busca por texto continua funcionando
    elif kind == "document" and p.suffix.lower() != ".pdf":
        info = {"excerpt": p.read_text(encoding="utf-8", errors="replace")[:2000]}
    elif kind == "font":
        from PIL import ImageFont
        try:
            info = {"family": " ".join(ImageFont.truetype(str(p), 20).getname())}
        except OSError:
            info = {"family": None}
    return info, list(dict.fromkeys(tags)), vec


def index_folder(folder: str, tags: list[str] | None = None, max_files: int = 2000) -> dict:
    """Indexa uma pasta (com subpastas). Arquivos inalterados são pulados; os apagados saem do índice."""
    root = local_path(folder).resolve()
    if not root.is_dir():
        raise OmniError(f"Pasta não encontrada: {folder}")
    if not any(root.is_relative_to(d) for d in _roots()) or any(root.is_relative_to(d.resolve()) for d in config().denied_dirs):
        raise OmniError(f"Pasta fora dos diretórios autorizados: {root}")
    if root in (Path.home().resolve(), Path(root.anchor)):
        raise OmniError("Escolha uma pasta específica, não a pasta pessoal inteira.")
    denied = [d.resolve() for d in config().denied_dirs]
    found: list[Path] = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith(".") and (Path(base) / d).resolve() not in denied)
        found += [p for f in sorted(files) if not f.startswith(".") and _kind(Path(f))
                  and (p := Path(base) / f).resolve().is_relative_to(root) and p.is_file()]  # atalho para fora não entra
        if len(found) > max_files:
            break
    truncated, found = len(found) > max_files, found[:max_files]
    with db() as con:
        known = {r["path"]: r for r in con.execute("SELECT path, size, mtime FROM assets WHERE substr(path,1,?)=?",
                                                   (len(str(root)) + 1, str(root) + os.sep))}
    new = same = failed = 0
    for i, p in enumerate(found):
        report(i / len(found), p.name)
        st, key = p.stat(), str(p)
        if key in known and _same(known[key], st):
            same += 1
            continue
        kind = _kind(p)
        try:
            info, auto, vec = _describe(p, kind)
        except (OmniError, OSError, ValueError) as exc:
            log().warning("acervo: %s: %s", p.name, exc)
            failed += 1
            continue
        words = auto + list(tags or [])
        with db() as con:
            con.execute("DELETE FROM assets_fts WHERE path=?", (key,))
            con.execute("INSERT OR REPLACE INTO assets VALUES(?,?,?,?,?,?,?,?,?)",
                        (key, content_id(p), kind, st.st_size, st.st_mtime_ns, dumps(info), dumps(words),
                         vec.astype(np.float16).tobytes() if vec is not None else None, time.time()))
            con.execute("INSERT INTO assets_fts VALUES(?,?,?,?)",
                        (key, p.stem.replace("_", " ").replace("-", " "), " ".join(words),
                         f"{p.parent.name} {info.get('excerpt', '')} {info.get('family') or ''}"))
        new += 1
    gone = [k for k in known if not Path(k).is_file() or not Path(k).resolve().is_relative_to(root)]
    with _db() as con:
        for k in gone:
            con.execute("DELETE FROM assets WHERE path=?", (k,))
            con.execute("DELETE FROM assets_fts WHERE path=?", (k,))
        _prune(con)
    return {"folder": str(root), "indexed": new, "unchanged": same, "removed": len(gone), "failed": failed, "truncated": truncated}


def search_assets(query: str = "", kind: str = "", limit: int = 10) -> dict:
    """Busca por nome, etiqueta, texto e significado visual ("vídeo com iluminação azul")."""
    if kind and kind not in KINDS:
        raise OmniError(f"kind deve ser um de: {', '.join(KINDS)}")
    stop = {"aquele", "aquela", "encontre", "ache", "video", "videos", "foto", "fotos", "imagem", "com", "que", "uma", "das", "dos", "para", "iluminacao"}
    words = [w for w in "".join(c if c.isalnum() else " " for c in fold(query)).split() if len(w) > 2]
    guess = kind or ("video" if {"video", "videos"} & set(words) else "image" if {"foto", "fotos", "imagem"} & set(words) else "")
    terms = [w for w in words if w not in stop]
    with db() as con:
        rows = con.execute("SELECT * FROM assets" + (" WHERE kind=?" if guess else ""), (guess,) if guess else ()).fetchall()
        text = {}
        if terms:
            match = " OR ".join(f'"{t}"*' for t in terms)
            text = {r["path"]: -r["rank"] for r in con.execute(
                "SELECT path, bm25(assets_fts, 0, 4, 3, 1) AS rank FROM assets_fts WHERE assets_fts MATCH ?", (match,))}
    sims: dict[str, float] = {}
    if query and any(r["vector"] for r in rows):
        try:
            from .semantics import embed_text, translate
            q, base = embed_text(translate(query)), embed_text("a photo")
            for r in rows:
                if r["vector"]:
                    v = np.frombuffer(r["vector"], np.float16).astype(np.float32)
                    sims[r["path"]] = float(v @ q - v @ base)
        except OmniError:
            pass
    top = max(text.values(), default=1) or 1
    spread = max((abs(s) for s in sims.values()), default=1) or 1
    scored = []
    for r in rows:
        a, b = text.get(r["path"], 0) / top, sims.get(r["path"], 0) / spread
        score = a * 0.6 + max(0, b) * 0.4 if query else r["mtime"] / (1e9 if r["mtime"] > 1e12 else 1)
        if not query or score > 0.05:
            scored.append((score, r))
    scored.sort(key=lambda x: -x[0])
    items = []
    for s, r in scored[:max(1, min(limit, 50))]:
        info = json.loads(r["info"])
        info.pop("excerpt", None)
        items.append({"path": r["path"], "kind": r["kind"], "score": round(s, 3) if query else None, "tags": json.loads(r["tags"]),
                      "exists": Path(r["path"]).is_file(), **info})
    return {"query": query, "total": len(scored), "items": items}


def find_duplicates() -> dict:
    """Arquivos idênticos (mesmo conteúdo) no acervo. Só informa; nada é apagado."""
    with db() as con:
        rows = con.execute("SELECT sha, path, size FROM assets WHERE sha IN (SELECT sha FROM assets GROUP BY sha HAVING COUNT(*)>1)"
                           " ORDER BY sha, path").fetchall()
    groups: dict[str, list] = {}
    for r in rows:
        groups.setdefault(r["sha"], []).append(r)
    out = [{"size_mb": round(g[0]["size"] / 1e6, 2), "paths": [r["path"] for r in g]} for g in groups.values()]
    return {"groups": out, "wasted_mb": round(sum(g["size_mb"] * (len(g["paths"]) - 1) for g in out), 1)}


def tag_asset(path: str, tags: list[str]) -> dict:
    key = str(local_path(path).resolve())
    with db() as con:
        r = con.execute("SELECT tags FROM assets WHERE path=?", (key,)).fetchone()
        if not r:
            raise OmniError("Arquivo fora do acervo; indexe a pasta primeiro.")
        words = list(dict.fromkeys(json.loads(r["tags"]) + [str(t)[:60] for t in tags]))
        con.execute("UPDATE assets SET tags=? WHERE path=?", (dumps(words), key))
        con.execute("UPDATE assets_fts SET tags=? WHERE path=?", (" ".join(words), key))
    return {"path": key, "tags": words}


def forget_folder(folder: str) -> dict:
    """Tira uma pasta do índice (os arquivos continuam no lugar)."""
    root = str(local_path(folder).resolve())
    with _db() as con:
        n = con.execute("DELETE FROM assets WHERE substr(path,1,?)=?", (len(root) + 1, root + os.sep)).rowcount
        con.execute("DELETE FROM assets_fts WHERE substr(path,1,?)=?", (len(root) + 1, root + os.sep))
        con.execute("DELETE FROM rights WHERE scope=? OR substr(scope,1,?)=?", (root, len(root) + 1, root + os.sep))
        _prune(con)
    return {"folder": root, "removed_from_index": n}


def library_status() -> dict:
    with db() as con:
        counts = dict(con.execute("SELECT kind, COUNT(*) FROM assets GROUP BY kind").fetchall())
        size = con.execute("SELECT COALESCE(SUM(size),0) FROM assets").fetchone()[0]
    return {"files": sum(counts.values()), "by_kind": counts, "size_gb": round(size / 1e9, 2)}


# ------------------------------------------------------------------------------------ busca por conteúdo

# Tabelas próprias e derivadas: podem ser apagadas (DROP TABLE) sem afetar o acervo; são recriadas no próximo uso.
TABLES = (
    "CREATE VIRTUAL TABLE IF NOT EXISTS segments USING fts5(sha UNINDEXED, modality UNINDEXED, start UNINDEXED,"
    " stop UNINDEXED, text, tokenize='unicode61 remove_diacritics 2')",
    "CREATE TABLE IF NOT EXISTS segment_state(sha TEXT PRIMARY KEY, signature TEXT)",
    "CREATE TABLE IF NOT EXISTS rights(scope TEXT PRIMARY KEY, uses TEXT, license TEXT, note TEXT, expires TEXT)")
MODALITIES = ("fala", "texto", "objeto", "tag", "nome", "documento")
USES = ("pessoal", "edicao", "publicacao", "comercial")
EXTRACT = {"fala": ("video", "audio"), "texto": ("video", "image"), "objeto": ("video", "image")}
STOP = set("a o e de da do das dos em no na nos nas um uma uns umas os as ao aos com sem por para pra que se "
           "aquele aquela esse essa este esta onde quando sobre encontre ache mostre procure video videos foto fotos "
           "imagem imagens audio arquivo trecho momento cena tela aparece aparecem aparecendo fala falando falam "
           "dizendo diz escrito ".split())


@contextlib.contextmanager
def _db():
    with db() as con:
        for statement in TABLES:
            con.execute(statement)
        yield con


def _prune(con) -> None:
    """Sem arquivo no acervo, o texto extraído dele sai do índice."""
    for table in ("segments", "segment_state"):
        con.execute(f"DELETE FROM {table} WHERE sha NOT IN (SELECT sha FROM assets)")


def _segments(data: dict, name: str) -> list[tuple[str, float, float, str]]:
    """Trechos de um resultado em cache (transcrição, OCR, objetos ou análise completa)."""
    op = name.split("-", 1)[0]
    if op == "analysis":
        transcript, ocr_, objects = data.get("transcript"), data.get("ocr"), data.get("objects")
        captions = data.get("captions") or []
    else:
        transcript, ocr_, objects = (data if op == k else None for k in ("transcript", "ocr", "objects"))
        captions = []
    out = [("fala", x["start"], x["end"], x["text"]) for x in ((transcript or {}).get("segments") or []) + captions]
    out += [("texto", x["start"], x["end"], x["text"]) for x in (ocr_ or {}).get("texts") or []]
    for f in (objects or {}).get("frames") or []:
        out += [("objeto", f["time_s"], f["time_s"], label.replace("_", " "))
                for label in dict.fromkeys(o["label"] for o in f["objects"])]
    return out


def _sync(shas: set[str]) -> int:
    """Copia para o banco o que as análises em cache já sabem. Só relê o que mudou; devolve quantos conteúdos mudaram."""
    with _db() as con:
        state = dict(con.execute("SELECT sha, signature FROM segment_state").fetchall())
    changed = 0
    for sha in shas:
        folder = config().cache_dir / "content" / sha
        files = sorted(f for op in ("analysis", "transcript", "ocr", "objects") for f in folder.glob(f"{op}-*.json"))
        if not files:  # cache descartado: o que já foi indexado continua valendo para este conteúdo
            continue
        try:
            signature = digest([(f.name, f.stat().st_mtime_ns) for f in files])
            if state.get(sha) == signature:
                continue
            found = dict.fromkeys(s for f in files for s in _segments(json.loads(f.read_text(encoding="utf-8")), f.name))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            log().warning("acervo: análise ilegível de %s: %s", sha, exc)
            continue
        with _db() as con:
            for modality in {s[0] for s in found}:
                con.execute("DELETE FROM segments WHERE sha=? AND modality=?", (sha, modality))
            con.executemany("INSERT INTO segments VALUES(?,?,?,?,?)", [(sha, *s) for s in found])
            con.execute("INSERT OR REPLACE INTO segment_state VALUES(?,?)", (sha, signature))
        changed += 1
    return changed


def _state(row) -> str:
    """ok, ausente, alterado ou bloqueado, conferido no disco a cada busca."""
    p = Path(row["path"])
    try:
        real, st = p.resolve(strict=True), p.stat()
    except OSError:
        return "ausente"
    if not any(real.is_relative_to(d.resolve()) for d in _roots()) or any(
            real.is_relative_to(d.resolve()) for d in config().denied_dirs):
        return "bloqueado"
    return "ok" if _same(row, st) else "alterado"


def index_content(folder: str = "", extract: list[str] | None = None, max_files: int = 50, language: str | None = None) -> dict:
    """Atualiza o índice de trechos. extract=["fala","texto","objeto"] roda essas análises locais (demorado)."""
    wanted = list(extract or [])
    if bad := [m for m in wanted if m not in EXTRACT]:
        raise OmniError(f"extract aceita: {', '.join(EXTRACT)} (recebido: {', '.join(map(str, bad))})")
    root = str(local_path(folder).resolve()) + os.sep if folder else ""
    with _db() as con:
        rows = [r for r in con.execute("SELECT * FROM assets ORDER BY path") if r["path"].startswith(root)]
    unique = {r["sha"]: r for r in rows if _state(r) == "ok"}
    todo = [r for r in unique.values() if any(r["kind"] in EXTRACT[m] for m in wanted)]
    errors: list[str] = []
    for i, r in enumerate(todo[:max_files]):
        report(i / len(todo), Path(r["path"]).name)
        from . import ocr, transcribe, vision
        run = {"fala": transcribe.transcribe, "texto": ocr.extract_text_timeline, "objeto": vision.detect_objects}
        for m in wanted:
            if r["kind"] in EXTRACT[m]:
                try:
                    run[m](r["path"], **({"language": language} if m == "fala" else {}))
                except OmniError as exc:  # sem trilha de áudio ou sem modelo: os outros arquivos seguem
                    errors.append(f"{Path(r['path']).name} ({m}): {str(exc)[:120]}")
    updated = _sync(set(unique))
    with _db() as con:
        _prune(con)
        total = con.execute("SELECT COUNT(*) FROM segments").fetchone()[0]
    return {"files": len(unique), "updated": updated, "segments": total, "errors": errors[:5],
            "failed": len(errors), "truncated": len(todo) > max_files}


def declare_rights(path: str, uses: list[str], license: str = "", note: str = "", expires: str = "") -> dict:
    """Declara os usos permitidos de um arquivo ou pasta (lista vazia = nenhum). É declaração sua, não verificada."""
    if not isinstance(uses, list) or any(u not in USES for u in uses):
        raise OmniError(f"uses deve ser uma lista com: {', '.join(USES)}")
    if expires:
        try:
            datetime.date.fromisoformat(expires)
        except ValueError as exc:
            raise OmniError("expires deve ser uma data AAAA-MM-DD.") from exc
    target = local_path(path).resolve()
    if not target.exists() or not any(target.is_relative_to(d) for d in _roots()):
        raise OmniError(f"Caminho inexistente ou fora dos diretórios autorizados: {path}")
    with _db() as con:
        con.execute("INSERT OR REPLACE INTO rights VALUES(?,?,?,?,?)",
                    (str(target), dumps(uses), license[:200], note[:200], expires))
    return {"scope": str(target), "uses": uses, "license": license[:200], "expires": expires or None}


def _rights(path: str, table: dict) -> dict | None:
    """A declaração mais específica (arquivo, depois a pasta mais próxima) vence."""
    for scope in (path, *map(str, Path(path).parents)):
        if r := table.get(scope):
            expired = bool(r["expires"]) and r["expires"] < datetime.date.today().isoformat()
            out = {"uses": json.loads(r["uses"]), "license": r["license"], "expires": r["expires"], "expired": expired}
            return {k: v for k, v in out.items() if v or k == "uses"}
    return None


def _terms(text: str) -> list[str]:
    words = "".join(c if c.isalnum() else " " for c in fold(text)).split()
    return list(dict.fromkeys(w[:-1] if len(w) > 3 and w.endswith("s") else w
                              for w in words if len(w) > 1 and w not in STOP))


def _hits(terms: list[str], text: str) -> set[str]:
    words = "".join(c if c.isalnum() else " " for c in fold(text)).split()
    return {t for t in terms for w in words if (w.startswith(t) if len(t) > 3 else w in (t, t + "s"))}


def search_content(query: str, kind: str = "", modalities: list[str] | None = None, folder: str = "", use: str = "",
                   page: int = 1, page_size: int = 5) -> dict:
    """Busca o momento dentro dos arquivos (fala, texto na tela, objetos, tags), com evidência e paginação."""
    terms = _terms(query)
    if not terms:
        raise OmniError("Informe ao menos uma palavra de conteúdo na busca.")
    if kind and kind not in KINDS:
        raise OmniError(f"kind deve ser um de: {', '.join(KINDS)}")
    if use and use not in USES:
        raise OmniError(f"use deve ser um de: {', '.join(USES)}")
    mods = set(modalities or MODALITIES)
    if mods - set(MODALITIES):
        raise OmniError(f"modalities aceita: {', '.join(MODALITIES)}")
    root = str(local_path(folder).resolve()) + os.sep if folder else ""
    with _db() as con:
        rows = [r for r in con.execute("SELECT * FROM assets ORDER BY path")
                if r["path"].startswith(root) and (not kind or r["kind"] == kind)]
    _sync({r["sha"] for r in rows})
    by_sha: dict[str, list] = {}
    for r in rows:
        by_sha.setdefault(r["sha"], []).append(r)
    # (termos, modalidade, início, fim, texto) por conteúdo
    hits: dict[str, list] = {}

    def add(sha: str, modality: str, start, stop, text: str) -> None:
        if modality in mods and (found := _hits(terms, text)):
            hits.setdefault(sha, []).append((found, modality, start, stop, text))

    with _db() as con:
        match = " OR ".join(f'"{t}"' + ("*" if len(t) > 3 else f' OR "{t}s"') for t in terms)
        for s in con.execute("SELECT * FROM segments WHERE segments MATCH ?", (match,)):
            if s["sha"] in by_sha:
                add(s["sha"], s["modality"], s["start"], s["stop"], s["text"])
        rights = {r["scope"]: r for r in con.execute("SELECT * FROM rights")}
    for r in rows:
        info = json.loads(r["info"])
        add(r["sha"], "nome", None, None, Path(r["path"]).stem.replace("_", " "))
        for tag in json.loads(r["tags"]):
            add(r["sha"], "tag", None, None, tag)
        add(r["sha"], "documento", None, None, info.get("excerpt", ""))

    ranked, unavailable = [], []
    for sha, found in hits.items():
        matched = set().union(*(h[0] for h in found))
        if 2 * len(matched) < len(terms):
            continue
        states = {r["path"]: _state(r) for r in by_sha[sha]}
        ok = [p for p, state in states.items() if state == "ok"]
        if not ok:
            unavailable += [{"path": p, "reason": state} for p, state in states.items()]
            continue
        allowed = [p for p in ok if not use or ((g := _rights(p, rights)) and use in g["uses"] and not g.get("expired"))]
        if not allowed:
            continue
        # quantos termos diferentes acontecem juntos (até 5 s um do outro)
        timed = [h for h in found if h[2] is not None]
        near = max((len(set().union(*(o[0] for o in timed if o[2] <= h[3] + 5 and o[3] >= h[2] - 5))) for h in timed), default=0)
        ranked.append((-len(matched), -near, -sum(len(h[0]) for h in found), allowed[0], sha, matched, found, states))
    ranked.sort(key=lambda x: x[:4])

    size = max(1, min(int(page_size), 20))
    page = max(1, int(page))
    items = []
    for _, _, _, path, sha, matched, found, states in ranked[(page - 1) * size:page * size]:
        evidence, seen = [], set()
        for h in sorted(found, key=lambda h: (-len(h[0]), h[2] is None, h[2] or 0)):
            if len(evidence) < 3 and (h[1], h[4]) not in seen:
                seen.add((h[1], h[4]))
                text = h[4] if len(h[4]) <= 80 else h[4][:79] + "…"
                when = {"time_s": round(h[2], 2), "end_s": round(h[3], 2)} if h[2] is not None else {}
                evidence.append({"modality": h[1], "text": text} | when)
        item = {"path": path, "kind": by_sha[sha][0]["kind"], "match": "completo" if len(matched) == len(terms) else "parcial",
                "evidence": evidence, "rights": _rights(path, rights) or "não declarado"}
        if missing := [t for t in terms if t not in matched]:
            item["missing"] = missing
        if others := [p for p, state in states.items() if state == "ok" and p != path]:
            item["copies"] = others[:3]
        if lost := [p for p, state in states.items() if state != "ok"]:
            item["unavailable_copies"] = lost[:3]
        items.append(item)
    out = {"total": len(ranked), "page": page, "pages": -(-len(ranked) // size), "items": items}
    if unavailable:
        out["unavailable"] = unavailable[:5]
        out["hint"] = "Há correspondências em fontes ausentes ou alteradas; reconecte a fonte ou reindexe a pasta."
    return out
