"""Acervo local: índice incremental de pastas escolhidas pelo usuário, com busca por texto e por imagem.

Só indexa pastas informadas. Guarda caminho, metadados, palavras-chave e um vetor visual; nunca copia arquivos.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import numpy as np

from .core import AUDIO_EXT, IMAGE_EXT, VIDEO_EXT, OmniError, config, content_id, heavy_slot, log, report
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
        info = {"excerpt": p.read_text(errors="replace")[:2000]}
    elif kind == "font":
        from PIL import ImageFont
        try:
            info = {"family": " ".join(ImageFont.truetype(str(p), 20).getname())}
        except OSError:
            info = {"family": None}
    return info, list(dict.fromkeys(tags)), vec


def index_folder(folder: str, tags: list[str] | None = None, max_files: int = 2000) -> dict:
    """Indexa uma pasta (com subpastas). Arquivos inalterados são pulados; os apagados saem do índice."""
    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise OmniError(f"Pasta não encontrada: {folder}")
    if not any(root.is_relative_to(d) for d in _roots()) or any(root.is_relative_to(d.resolve()) for d in config().denied_dirs):
        raise OmniError(f"Pasta fora dos diretórios autorizados: {root}")
    if root in (Path.home().resolve(), Path("/")):
        raise OmniError("Escolha uma pasta específica, não a pasta pessoal inteira.")
    denied = [d.resolve() for d in config().denied_dirs]
    found: list[Path] = []
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith(".") and (Path(base) / d).resolve() not in denied)
        found += [Path(base) / f for f in sorted(files) if not f.startswith(".") and _kind(Path(f))]
        if len(found) > max_files:
            break
    truncated, found = len(found) > max_files, found[:max_files]
    with db() as con:
        known = {r["path"]: r for r in con.execute("SELECT path, size, mtime FROM assets WHERE substr(path,1,?)=?",
                                                   (len(str(root)) + 1, str(root) + "/"))}
    new = same = failed = 0
    for i, p in enumerate(found):
        report(i / len(found), p.name)
        st, key = p.stat(), str(p)
        if key in known and known[key]["size"] == st.st_size and known[key]["mtime"] == int(st.st_mtime):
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
                        (key, content_id(p), kind, st.st_size, int(st.st_mtime), dumps(info), dumps(words),
                         vec.astype(np.float16).tobytes() if vec is not None else None, time.time()))
            con.execute("INSERT INTO assets_fts VALUES(?,?,?,?)",
                        (key, p.stem.replace("_", " ").replace("-", " "), " ".join(words),
                         f"{p.parent.name} {info.get('excerpt', '')} {info.get('family') or ''}"))
        new += 1
    gone = [k for k in known if not Path(k).is_file()]
    with db() as con:
        for k in gone:
            con.execute("DELETE FROM assets WHERE path=?", (k,))
            con.execute("DELETE FROM assets_fts WHERE path=?", (k,))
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
        score = a * 0.6 + max(0, b) * 0.4 if query else r["mtime"]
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
    key = str(Path(path).expanduser().resolve())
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
    root = str(Path(folder).expanduser().resolve())
    with db() as con:
        n = con.execute("DELETE FROM assets WHERE substr(path,1,?)=?", (len(root) + 1, root + "/")).rowcount
        con.execute("DELETE FROM assets_fts WHERE substr(path,1,?)=?", (len(root) + 1, root + "/"))
    return {"folder": root, "removed_from_index": n}


def library_status() -> dict:
    with db() as con:
        counts = dict(con.execute("SELECT kind, COUNT(*) FROM assets GROUP BY kind").fetchall())
        size = con.execute("SELECT COALESCE(SUM(size),0) FROM assets").fetchone()[0]
    return {"files": sum(counts.values()), "by_kind": counts, "size_gb": round(size / 1e9, 2)}
