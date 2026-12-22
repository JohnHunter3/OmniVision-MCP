"""Análise tipográfica: estilo, tamanho, cor, contraste, posição, animação e ritmo dos textos na tela."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .captions import check_spelling
from .core import OmniError, cached, safe_path
from .media import get_metadata, iter_frames, load_frame
from .ocr import extract_text_timeline

SAFE = {"top": .12, "bottom": .20, "right": .14, "left": .05}  # aproximação para Reels/TikTok/Shorts


def _luminance(bgr) -> float:
    c = np.asarray(bgr, np.float64)[::-1] / 255
    c = np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)
    return float(c @ [0.2126, 0.7152, 0.0722])


def contrast_ratio(a, b) -> float:
    x, y = sorted((_luminance(a), _luminance(b)), reverse=True)
    return round((x + 0.05) / (y + 0.05), 2)


def hex_of(bgr) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(np.clip(v, 0, 255)) for v in np.asarray(bgr)[::-1]))


def ink(img: np.ndarray, bbox: list[float]) -> dict | None:
    """Cor do texto e do fundo, contraste e espessura do traço dentro da caixa."""
    h, w = img.shape[:2]
    x, y, bw, bh = bbox
    pad = bh * 0.12
    crop = img[max(0, int((y - pad) * h)):int((y + bh + pad) * h) + 1, max(0, int((x - pad) * w)):int((x + bw + pad) * w) + 1]
    if crop.shape[0] < 6 or crop.shape[1] < 6:
        return None
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    _, m = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    border = np.concatenate([m[0], m[-1], m[:, 0], m[:, -1]])
    text = (m == 0) if (border > 0).mean() > 0.5 else (m > 0)  # o fundo é o que domina a borda
    share = float(text.mean())
    if not 0.02 < share < 0.75:
        return None
    dist = cv2.distanceTransform(text.astype(np.uint8), cv2.DIST_L2, 3)
    core = dist > max(0.8, dist.max() * 0.35)
    outside = cv2.dilate(text.astype(np.uint8), np.ones((5, 5), np.uint8)) == 0
    if not core.any() or not outside.any():
        return None
    fg, bg = np.median(crop[core], axis=0), np.median(crop[outside], axis=0)
    ridge = dist[(dist >= cv2.dilate(dist, np.ones((3, 3), np.uint8))) & (dist > 0.5)]
    stroke = float(np.median(ridge) * 2) if len(ridge) else 0.0
    return {"color": hex_of(fg), "background": hex_of(bg), "contrast": contrast_ratio(fg, bg),
            "stroke_ratio": round(stroke / (bh * h), 3), "flat_background": bool(crop[outside].std(axis=0).mean() < 12)}


def _animation(p: Path, item: dict, duration: float) -> dict:
    """Como o texto entra: corte, fade, escala ou deslocamento (compara recortes nos primeiros quadros)."""
    a = max(0.0, item["start"] - 1.0)
    rows = []
    x, y, w, h = item["bbox"]
    mx, my = 0.08, max(0.03, h)
    for t, f in iter_frames(p, 480, a, min(duration, item["start"] + 0.9), fps=15):
        fh, fw = f.shape[:2]
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)[max(0, int((y - my) * fh)):int((y + h + my) * fh),
                                               max(0, int((x - mx) * fw)):int((x + w + mx) * fw)]
        rows.append((t, cv2.Canny(g, 60, 160).astype(np.float32)))
    if len(rows) < 6:
        return {"in": "indeterminada"}
    ref = rows[-1][1]
    full = float((ref > 0).sum())
    if full < 30:
        return {"in": "indeterminada"}
    thick = cv2.dilate(ref, np.ones((3, 3)))
    match = np.array([float(((e > 0) & (thick > 0)).sum()) / full for _, e in rows])
    amount = np.array([float((e > 0).sum()) / full for _, e in rows])
    on = np.where(match > 0.8)[0]
    if not len(on) or on[0] == 0:
        return {"in": "já presente"}
    first = on[0]
    start = first
    while start > 0 and (match[start - 1] < match[start] - 0.02 or amount[start - 1] > 0.15 and match[start - 1] > 0.1):
        start -= 1
    span = rows[first][0] - rows[start][0]
    if span < 0.1:
        return {"in": "corte", "at": round(rows[first][0], 2)}
    mid = (start + first) // 2
    moved = amount[mid] > 0.55 and match[mid] < 0.6
    return {"in": "movimento_ou_escala" if moved else "fade", "at": round(rows[start][0], 2), "duration": round(span, 2)}


def analyze_typography(path: str, max_items: int = 24) -> dict:
    """Hierarquia, cores, contraste, peso, posição, animação e ritmo de leitura dos textos na tela."""
    p = safe_path(path)
    meta = get_metadata(str(p))
    if meta["type"] not in ("video", "image"):
        raise OmniError("A análise tipográfica precisa de vídeo ou imagem.")
    v = meta["video"]
    vertical = v["height"] > v["width"]

    def compute(_a: Path) -> dict:
        texts = [t for t in extract_text_timeline(str(p), interval=0.5)["texts"] if t["confidence"] > 0.6 and t["text"].strip()]
        texts.sort(key=lambda t: (t["start"], t["bbox"][1]))
        items = []
        for t in texts[:max_items]:
            img, _ = load_frame(str(p), t["source_frame_s"], 1080)
            style = ink(img, t["bbox"]) or {}
            x, y, w, h = t["bbox"]
            letters = [c for c in t["text"] if c.isalpha()]
            shown = max(0.5, t["end"] - t["start"] + 0.5)
            problems = []
            if style.get("contrast", 9) < 3:
                problems.append("contraste baixo")
            if h < (0.018 if vertical else 0.03):
                problems.append("pequeno para celular")
            if x < 0.01 or y < 0.01 or x + w > 0.99 or y + h > 0.99:
                problems.append("encosta na borda ou está cortado")
            if vertical and (y < SAFE["top"] or y + h > 1 - SAFE["bottom"] or x + w > 1 - SAFE["right"] / 2):
                problems.append("em área que a interface do app pode cobrir")
            if meta["type"] == "video" and len(t["text"]) / shown > 21:
                problems.append("rápido demais para ler")
            items.append({"text": t["text"], "start": t["start"], "end": t["end"], "bbox": t["bbox"],
                          "height_pct": round(h * 100, 1), "case": "maiúsculas" if letters and all(c.isupper() for c in letters)
                          else "misto", "weight": None if "stroke_ratio" not in style else
                          "pesado" if style["stroke_ratio"] > 0.15 else "médio" if style["stroke_ratio"] > 0.09 else "leve",
                          **style, "problems": problems})
        if meta["type"] == "video":
            for it in sorted(items, key=lambda i: -i["height_pct"])[:8]:
                it["animation"] = _animation(p, it, meta["duration_s"])
        overlaps = []
        for i, a in enumerate(items):
            for b in items[i + 1:]:
                if min(a["end"], b["end"]) >= max(a["start"], b["start"]) and _overlap(a["bbox"], b["bbox"]) > 0.15 and not _stacked(a["bbox"], b["bbox"]):
                    overlaps.append([a["text"], b["text"]])
        sizes = sorted((i["height_pct"] for i in items), reverse=True)
        colors: dict[str, int] = {}
        for i in items:
            if "color" in i:
                key = "#" + "".join(f"{min(255, round(int(i['color'][k:k + 2], 16) / 32) * 32):02X}" for k in (1, 3, 5))
                colors[key] = colors.get(key, 0) + 1
        centers = [i["bbox"][0] + i["bbox"][2] / 2 for i in items]
        words = [{"w": w, "start": 0, "end": 0} for i in items for w in i["text"].split()]
        anim: dict[str, int] = {}
        for i in items:
            if k := i.get("animation", {}).get("in"):
                anim[k] = anim.get(k, 0) + 1
        return {"items": items, "summary": {
            "texts": len(texts), "size_levels_pct": sizes[:1] + sizes[len(sizes) // 2:len(sizes) // 2 + 1] + sizes[-1:] if sizes else [],
            "main_colors": [k for k, _ in sorted(colors.items(), key=lambda x: -x[1])[:4]],
            "alignment": "centralizado" if centers and np.mean(np.abs(np.array(centers) - .5) < .06) > .6 else "variado",
            "uppercase_ratio": round(float(np.mean([i["case"] == "maiúsculas" for i in items])), 2) if items else 0,
            "vertical_position": round(float(np.median([i["bbox"][1] + i["bbox"][3] / 2 for i in items])), 2) if items else None,
            "chars_per_text": round(float(np.mean([len(i["text"]) for i in items])), 1) if items else 0,
            "entrances": anim, "with_problems": sum(bool(i["problems"]) for i in items)},
            "overlapping": overlaps[:10], "spelling": check_spelling(words) if words else None,
            "note": "A família da fonte não é identificada. Erros de grafia podem ser do OCR; confira no quadro."}

    return cached(p, "typography", {"n": max_items}, compute)[0]


def _stacked(a: list[float], b: list[float]) -> bool:
    """Linhas seguidas do mesmo bloco: as caixas do OCR têm folga e se tocam, mas as letras não."""
    hi, lo = max(a[3], b[3]), max(1e-9, min(a[3], b[3]))
    shared = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    aligned = abs(a[0] - b[0]) < 0.03 or abs(a[0] + a[2] / 2 - b[0] - b[2] / 2) < 0.03 or abs(a[0] + a[2] - b[0] - b[2]) < 0.03
    return aligned and hi / lo < 1.6 and shared < 0.45 * lo


def _overlap(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iy / max(1e-9, min(a[2] * a[3], b[2] * b[3]))
