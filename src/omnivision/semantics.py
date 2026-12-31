"""Compreensão semântica local: busca por significado, ambientes, pessoas, recorte e mudanças.

CLIP compara imagem e texto; YuNet acha rostos (sem identificar ninguém); MoveNet estima a pose.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from . import host
from .audio import export_dir
from .core import OmniError, cached, config, heavy_slot, safe_output, safe_path
from .media import get_metadata, iter_frames, load_frame
from .memory import fold
from .models import path_of, require

ENVIRONMENTS = {
    "escritório": "an office", "sala de estar": "a living room", "cozinha": "a kitchen", "quarto": "a bedroom",
    "rua ou cidade": "a city street", "natureza": "nature landscape with trees", "praia": "a beach",
    "carro (interior)": "inside a car", "concessionária ou garagem": "a car dealership", "loja": "a retail store",
    "restaurante ou bar": "a restaurant or bar", "academia": "a gym", "palco ou show": "a concert stage",
    "estúdio com fundo liso": "a studio with a plain background", "canteiro de obras": "a construction site",
    "casa (fachada)": "the exterior of a house", "tela gráfica ou animação": "a graphic design with text on a plain background",
    "cena 3D ou jogo": "a 3d rendered video game scene", "captura de tela": "a screenshot of a computer or phone"}
ACTIONS = {
    "falando para a câmera": "a person talking to the camera", "caminhando": "a person walking",
    "dirigindo": "a person driving a car", "digitando ou usando computador": "a person using a computer",
    "usando celular": "a person using a smartphone", "cozinhando": "a person cooking",
    "tocando instrumento ou cantando": "a person playing music or singing", "dançando": "a person dancing",
    "praticando esporte": "a person doing sports", "apertando as mãos": "two people shaking hands",
    "mostrando um produto": "a person holding a product", "escrevendo ou assinando": "a person signing a document",
    "sem pessoas": "an empty scene without people"}
PRODUCTS = {
    "carro": "a car", "moto": "a motorcycle", "imóvel": "a house for sale", "celular": "a smartphone",
    "comida": "food on a plate", "bebida": "a drink bottle", "roupa": "clothing fashion", "calçado": "shoes",
    "cosmético": "a cosmetic product", "eletrônico": "an electronic device", "móvel": "furniture",
    "dinheiro": "money bills", "documento": "a paper document", "nenhum produto evidente": "a scene without any product"}
SHOTS = {"detalhe": "an extreme close-up shot of an object", "close": "a close-up portrait of a face",
         "plano médio": "a medium shot of a person from the waist up", "plano aberto": "a wide shot of a place"}
# termos comuns do português; a consulta em inglês é a mais precisa para o CLIP
GLOSSARY = {
    "pessoa": "person", "homem": "man", "mulher": "woman", "crianca": "child", "carro": "car", "moto": "motorcycle",
    "casa": "house", "rua": "street", "cidade": "city", "praia": "beach", "mar": "sea", "ceu": "sky", "sol": "sun",
    "noite": "night", "dia": "daylight", "chuva": "rain", "floresta": "forest", "montanha": "mountain", "agua": "water",
    "azul": "blue", "vermelho": "red", "vermelha": "red", "verde": "green", "amarelo": "yellow", "amarela": "yellow",
    "roxo": "purple", "rosa": "pink", "laranja": "orange", "preto": "black", "preta": "black", "branco": "white",
    "branca": "white", "escuro": "dark", "escura": "dark", "claro": "bright", "clara": "bright", "iluminacao": "lighting",
    "luz": "light", "neon": "neon", "falando": "talking", "andando": "walking", "correndo": "running",
    "sentado": "sitting", "sentada": "sitting", "sorrindo": "smiling", "maos": "hands", "mao": "hand", "rosto": "face",
    "dinheiro": "money", "contrato": "contract", "documento": "document", "assinando": "signing", "celular": "smartphone",
    "computador": "computer", "mesa": "table", "escritorio": "office", "cozinha": "kitchen", "quarto": "bedroom",
    "comida": "food", "cachorro": "dog", "gato": "cat", "texto": "text", "logotipo": "logo", "logo": "logo",
    "grafico": "chart", "chave": "key", "chaves": "keys", "familia": "family", "aviao": "airplane", "viagem": "travel",
    "musica": "music", "guitarra": "guitar", "piano": "piano", "palco": "stage", "castelo": "castle", "jogo": "video game",
    "personagem": "character", "explosao": "explosion", "fogo": "fire", "fumaca": "smoke", "produto": "product"}


def translate(query: str) -> str:
    words = re.findall(r"\w+", fold(query))
    known = [GLOSSARY[w] for w in words if w in GLOSSARY]
    return "a photo of " + " ".join(known) if known else query


# -------------------------------------------------------------------------------------- CLIP
@lru_cache(maxsize=4)
def _session(name: str):
    import onnxruntime as ort
    o = ort.SessionOptions()
    o.intra_op_num_threads, o.log_severity_level = config().threads, 3
    return ort.InferenceSession(str(require(name)), o, providers=["CPUExecutionProvider"])


def unload() -> None:
    """Libera os modelos carregados neste processo."""
    _session.cache_clear()


def embed_images(imgs: list[np.ndarray]) -> np.ndarray:
    s, out = _session("clip-vision"), []
    mean, std = np.array([.48145466, .4578275, .40821073]), np.array([.26862954, .26130258, .27577711])
    for i in range(0, len(imgs), 8):
        batch = []
        for img in imgs[i:i + 8]:
            h, w = img.shape[:2]
            # quadro inteiro com bordas: o corte central perderia metade de um vídeo vertical
            k = 224 / max(h, w)
            small = cv2.resize(img, (max(1, round(w * k)), max(1, round(h * k))), interpolation=cv2.INTER_AREA)
            canvas = np.full((224, 224, 3), np.uint8(small.mean(axis=(0, 1))), np.uint8)
            y, x = (224 - small.shape[0]) // 2, (224 - small.shape[1]) // 2
            canvas[y:y + small.shape[0], x:x + small.shape[1]] = small
            batch.append(((canvas[..., ::-1] / 255.0 - mean) / std).transpose(2, 0, 1))
        out.append(s.run(["image_embeds"], {"pixel_values": np.array(batch, np.float32)})[0])
    v = np.concatenate(out)
    return v / np.linalg.norm(v, axis=1, keepdims=True)


@lru_cache(maxsize=1)
def _tokenizer():
    from tokenizers import Tokenizer
    return Tokenizer.from_file(str(require("clip-tokenizer")))


@lru_cache(maxsize=256)
def _embed_text(text: str) -> bytes:
    ids = _tokenizer().encode(text).ids
    ids = np.array([ids if len(ids) <= 77 else ids[:76] + ids[-1:]], np.int64)  # limite do CLIP
    v = _session("clip-text").run(["text_embeds"], {"input_ids": ids})[0][0]
    return (v / np.linalg.norm(v)).astype(np.float32).tobytes()


def embed_text(text: str) -> np.ndarray:
    return np.frombuffer(_embed_text(text), np.float32)


def _index(p: Path, interval: float) -> tuple[np.ndarray, np.ndarray]:
    """Vetores CLIP de um quadro a cada `interval` segundos (máx. 400), em cache."""
    meta = get_metadata(str(p))
    if meta["type"] == "image":
        img = load_frame(str(p), 0, 512)[0]
        return np.array([0.0]), embed_images([img])
    if meta["type"] != "video":
        raise OmniError("Busca visual precisa de vídeo ou imagem.")
    every = max(interval, meta["duration_s"] / 400)
    require("clip-vision")

    def compute(art: Path) -> dict:
        times, imgs, vecs = [], [], []
        with heavy_slot():
            for t, f in iter_frames(p, 336, every=every):
                times.append(t)
                imgs.append(f.copy())
                if len(imgs) == 16:
                    vecs.append(embed_images(imgs))
                    imgs = []
            if imgs:
                vecs.append(embed_images(imgs))
        np.save(art / "vectors.npy", np.concatenate(vecs).astype(np.float16))
        return {"times": [round(t, 3) for t in times], "file": str(art / "vectors.npy")}

    r, _ = cached(p, "clip", {"every": round(every, 3)}, compute)
    return np.array(r["times"]), np.load(r["file"]).astype(np.float32)


def semantic_search(path: str, query: str, count: int = 5, interval: float = 1.0) -> dict:
    """Acha momentos por significado ("pessoa sorrindo", "red car at night"). Inglês é mais preciso."""
    p = safe_path(path)
    times, vecs = _index(p, interval)
    text = translate(query)
    sims = vecs @ embed_text(text)
    # referência neutra: mede o quanto a consulta combina mais do que um texto genérico
    base = vecs @ embed_text("a photo")
    order, hits = np.argsort(-sims), []
    for i in order:
        if all(abs(times[i] - h["t"]) >= max(2.0, interval * 2) for h in hits):
            margin = float(sims[i] - base[i])
            hits.append({"t": round(float(times[i]), 2), "similarity": round(float(sims[i]), 3),
                         "match": "forte" if margin > 0.05 else "provável" if margin > 0.015 else "fraco"})
        if len(hits) == count:
            break
    return {"query": query, "searched_as": text, "hits": hits, "frames_indexed": len(times),
            "note": "Similaridade relativa; confirme com extract_frames."}


def _labels(vec: np.ndarray, table: dict[str, str], top: int = 2) -> list[dict]:
    sims = np.array([float(vec @ embed_text("a photo of " + v)) for v in table.values()]) * 100
    prob = np.exp(sims - sims.max())
    prob /= prob.sum()
    names = list(table)
    return [{"label": names[i], "p": round(float(prob[i]), 2)} for i in np.argsort(-prob)[:top] if prob[i] > 0.12]


def describe_content(path: str, max_scenes: int = 12) -> dict:
    """Ambiente, ação, produto e enquadramento prováveis por cena, e semelhança entre as cenas."""
    p = safe_path(path)
    meta = get_metadata(str(p))
    for n in ("clip-vision", "clip-text", "clip-tokenizer"):
        require(n)

    def compute(_a: Path) -> dict:
        if meta["type"] == "image":
            scenes = [{"start": 0.0, "end": 0.0, "key_time": 0.0}]
        else:
            from .video import detect_scenes
            scenes = detect_scenes(str(p))["scenes"]
            if len(scenes) > max_scenes:
                scenes = sorted(sorted(scenes, key=lambda s: -s["duration"])[:max_scenes], key=lambda s: s["start"])
        with heavy_slot():
            vecs = embed_images([load_frame(str(p), s["key_time"], 512)[0] for s in scenes])
            rows = [{"start": s["start"], "end": s["end"], "environment": _labels(v, ENVIRONMENTS),
                     "action": _labels(v, ACTIONS), "product": _labels(v, PRODUCTS), "framing": _labels(v, SHOTS, 1)}
                    for s, v in zip(scenes, vecs)]
        sim = vecs @ vecs.T
        groups: list[list[int]] = []
        for i in range(len(scenes)):
            for g in groups:
                if sim[i, g].mean() > 0.88:
                    g.append(i)
                    break
            else:
                groups.append([i])
        steps = [round(float(sim[i, i + 1]), 2) for i in range(len(scenes) - 1)]
        return {"scenes": rows, "same_setting_groups": [[i + 1 for i in g] for g in groups if len(g) > 1],
                "continuity": steps, "note": "Rótulos por similaridade (CLIP) entre opções fixas: são hipóteses. "
                "Olhe os quadros para confirmar; não há identificação de marcas nem de pessoas."}

    return cached(p, "content", {"n": max_scenes}, compute)[0]


# ----------------------------------------------------------------------------------- pessoas
EXPRESSIONS = ("raiva", "nojo", "medo", "alegria", "neutra", "tristeza", "surpresa")
JOINTS = ("nariz", "olho_e", "olho_d", "orelha_e", "orelha_d", "ombro_e", "ombro_d", "cotovelo_e", "cotovelo_d",
          "punho_e", "punho_d", "quadril_e", "quadril_d", "joelho_e", "joelho_d", "tornozelo_e", "tornozelo_d")


def faces_in(img: np.ndarray, threshold: float = 0.7) -> list[dict]:
    h, w = img.shape[:2]
    det = cv2.FaceDetectorYN.create("onnx", np.fromfile(require("face-yunet"), np.uint8), np.empty(0, np.uint8),
                                    (w, h), threshold)  # pelos bytes: no Windows o OpenCV não abre caminho com acento
    _, found = det.detect(img)
    out = []
    for f in found if found is not None else []:
        x, y, bw, bh = f[:4]
        pts = f[4:14].reshape(5, 2)  # olho dir., olho esq., nariz, boca dir., boca esq.
        eyes, mouth = pts[:2].mean(axis=0), pts[3:].mean(axis=0)
        span = float(np.linalg.norm(pts[1] - pts[0])) + 1e-6
        yaw = float((pts[2][0] - eyes[0]) / span)
        pitch = float((pts[2][1] - eyes[1]) / (mouth[1] - eyes[1] + 1e-6))
        look = "para a câmera" if abs(yaw) < 0.18 and 0.35 < pitch < 0.75 else \
            "para a direita do quadro" if yaw >= 0.18 else "para a esquerda do quadro" if yaw <= -0.18 else \
            "para baixo" if pitch >= 0.75 else "para cima"
        out.append({"bbox": [round(float(v), 4) for v in (x / w, y / h, bw / w, bh / h)], "confidence": round(float(f[14]), 2),
                    "head_direction": look, "points": pts})
    return sorted(out, key=lambda f: -f["bbox"][2] * f["bbox"][3])


def _expression(img: np.ndarray, pts: np.ndarray) -> dict | None:
    if not path_of("face-expression"):
        return None
    ref = np.float32([[38.2946, 51.6963], [73.5318, 51.5014], [56.0252, 71.7366], [41.5493, 92.3655], [70.7299, 92.2041]])
    m, _ = cv2.estimateAffinePartial2D(np.float32(pts), ref, method=cv2.LMEDS)
    if m is None:
        return None
    face = cv2.cvtColor(cv2.warpAffine(img, m, (112, 112)), cv2.COLOR_BGR2RGB).astype(np.float32) / 255
    blob = ((face - 0.5) / 0.5).transpose(2, 0, 1)[None].astype(np.float32)
    logits = _session("face-expression").run(None, {"data": blob})[0][0]
    prob = np.exp(logits - logits.max())
    prob /= prob.sum()
    i = int(prob.argmax())
    return {"label": EXPRESSIONS[i], "p": round(float(prob[i]), 2)} if prob[i] > 0.45 else None


def pose_in(img: np.ndarray) -> dict | None:
    """Pose da pessoa principal e gestos simples deduzidos dos pontos."""
    h, w = img.shape[:2]
    k = 192 / max(h, w)
    canvas = np.zeros((192, 192, 3), np.uint8)
    small = cv2.resize(img, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
    canvas[:small.shape[0], :small.shape[1]] = small[..., ::-1]
    s = _session("pose-movenet")
    kp = s.run(None, {s.get_inputs()[0].name: canvas[None].astype(np.int32)})[0][0, 0]
    pts = {n: (float(x * 192 / k / w), float(y * 192 / k / h), float(c)) for n, (y, x, c) in zip(JOINTS, kp)}
    seen = {n: p for n, p in pts.items() if p[2] > 0.35}
    if not {"ombro_e", "ombro_d"} <= set(seen) or len(seen) < 6:
        return None
    gestures = []
    shoulder = (seen["ombro_e"][1] + seen["ombro_d"][1]) / 2
    width = abs(seen["ombro_e"][0] - seen["ombro_d"][0]) * w / h + 1e-6
    for side in ("e", "d"):
        wrist = seen.get(f"punho_{side}")
        if wrist and wrist[1] < shoulder - 0.02:
            gestures.append(f"mão {'esquerda' if side == 'e' else 'direita'} erguida")
    if {"punho_e", "punho_d"} <= set(seen):
        gap = abs(seen["punho_e"][0] - seen["punho_d"][0]) * w / h
        if gap > 2.2 * width:
            gestures.append("braços abertos")
        elif gap < 0.35 * width and seen["punho_e"][1] > shoulder:
            gestures.append("mãos juntas")
    lower = [n for n in ("joelho_e", "joelho_d", "tornozelo_e", "tornozelo_d") if n in seen]
    return {"points": {n: [round(v, 3) for v in p] for n, p in seen.items()}, "gestures": gestures,
            "framing": "corpo inteiro" if len(lower) >= 3 else "da cintura para cima"}


def analyze_people(path: str, max_frames: int = 12, start: float = 0.0, end: float | None = None) -> dict:
    """Rostos, direção da cabeça, expressão aparente, pose e gestos. Não identifica pessoas."""
    from .video import sample_times
    p = safe_path(path)
    for n in ("face-yunet", "pose-movenet"):
        require(n)

    def compute(_a: Path) -> dict:
        image = get_metadata(str(p))["type"] == "image"
        rows, tally = [], {"head_direction": {}, "expression": {}, "gestures": {}}
        with heavy_slot():
            for t in [0.0] if image else sample_times(str(p), max_frames, start, end):
                img, ts = load_frame(str(p), t, 960)
                faces = []
                for f in faces_in(img)[:6]:
                    pts = f.pop("points")
                    if f["bbox"][2] * img.shape[1] > 40:
                        f["expression"] = _expression(img, pts)
                    faces.append(f)
                pose = pose_in(img) if faces or _has_person(img) else None
                rows.append({"t": round(ts, 2), "faces": faces, "pose": pose and {k: pose[k] for k in ("gestures", "framing")}})
                for f in faces[:1]:
                    tally["head_direction"][f["head_direction"]] = tally["head_direction"].get(f["head_direction"], 0) + 1
                    if f.get("expression"):
                        n = f["expression"]["label"]
                        tally["expression"][n] = tally["expression"].get(n, 0) + 1
                for g in (pose or {}).get("gestures", []):
                    tally["gestures"][g] = tally["gestures"].get(g, 0) + 1
        return {"frames": rows, "summary": tally | {"frames_with_face": sum(bool(r["faces"]) for r in rows),
                                                    "frames": len(rows)},
                "note": "Expressão é aparência visual, não emoção sentida. Direção da cabeça não é o olhar exato."}

    return cached(p, "people", {"n": max_frames, "s": start, "e": end}, compute)[0]


def _has_person(img: np.ndarray) -> bool:
    if not path_of("yolox-s"):
        return False
    from .vision import detect_in_image
    return any(d["label"] == "pessoa" for d in detect_in_image(img, 0.45))


# ----------------------------------------------------------------------------- segmentação etc.
def subject_mask(img: np.ndarray) -> np.ndarray:
    """Máscara 0..1 do assunto principal (U²-Net-p)."""
    x = cv2.resize(img, (320, 320), interpolation=cv2.INTER_AREA)[..., ::-1].astype(np.float32)
    x = (x / max(x.max(), 1e-6) - np.array([.485, .456, .406])) / np.array([.229, .224, .225])
    s = _session("segment-u2netp")
    m = s.run(None, {s.get_inputs()[0].name: x.transpose(2, 0, 1)[None].astype(np.float32)})[0][0, 0]
    m = (m - m.min()) / (m.max() - m.min() + 1e-6)
    return cv2.resize(m, (img.shape[1], img.shape[0]), interpolation=cv2.INTER_LINEAR)


def segment_subject(path: str, time_s: float = 0.0, max_width: int = 1920) -> dict:
    """Recorta o assunto principal de um quadro: PNG transparente e caixa do assunto."""
    p = safe_path(path)
    img, ts = load_frame(str(p), time_s, max_width)
    with heavy_slot():
        m = subject_mask(img)
    ys, xs = np.where(m > 0.5)
    if not len(xs):
        raise OmniError("Nenhum assunto destacado nesse quadro.")
    out = safe_output(export_dir(p) / f"recorte_{ts:.2f}s.png")
    host.write_image(out, np.dstack([img, np.uint8(m * 255)]))
    h, w = m.shape
    box = [xs.min() / w, ys.min() / h, (xs.max() - xs.min()) / w, (ys.max() - ys.min()) / h]
    return {"path": str(out), "time_s": ts, "bbox": [round(float(v), 3) for v in box], "area": round(float((m > 0.5).mean()), 3)}


def detect_changes(path: str, time_a: float, time_b: float, path_b: str = "") -> dict:
    """Regiões que mudaram entre dois quadros (compensa pequenos movimentos de câmera)."""
    a, ta = load_frame(path, time_a, 640)
    b, tb = load_frame(path_b or path, time_b, 640)
    b = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
    ga, gb = (cv2.cvtColor(x, cv2.COLOR_BGR2GRAY) for x in (a, b))
    aligned = False
    try:
        m = np.eye(2, 3, dtype=np.float32)
        score, m = cv2.findTransformECC(ga, gb, m, cv2.MOTION_AFFINE, (3, 40, 1e-4))
        if score > 0.8:
            b = cv2.warpAffine(b, m, (a.shape[1], a.shape[0]), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP,
                               borderMode=cv2.BORDER_REPLICATE)
            aligned = True
    except cv2.error:
        pass
    diff = cv2.GaussianBlur(cv2.absdiff(a, b).max(axis=2), (7, 7), 0)
    mask = cv2.morphologyEx(np.uint8(diff > 28) * 255, cv2.MORPH_CLOSE, np.ones((15, 15), np.uint8))
    n, _, st, _ = cv2.connectedComponentsWithStats(mask)
    h, w = mask.shape
    regions = [{"bbox": [round(float(v), 3) for v in (x / w, y / h, bw / w, bh / h)], "area": round(float(ar / (w * h)), 4)}
               for x, y, bw, bh, ar in st[1:n] if ar > w * h * 0.001]
    return {"time_a_s": ta, "time_b_s": tb, "changed_area": round(float((mask > 0).mean()), 3), "camera_aligned": aligned,
            "regions": sorted(regions, key=lambda r: -r["area"])[:12]}


def spatial_relations(path: str, time_s: float = 0.0) -> dict:
    """Posição e relações entre objetos detectados num quadro."""
    from .vision import detect_in_image
    img, ts = load_frame(path, time_s, 1280)
    with heavy_slot():
        objs = detect_in_image(img)[:10]
    where = lambda c: ("à esquerda" if c[0] < .38 else "à direita" if c[0] > .62 else "no centro") + \
        (", no alto" if c[1] < .33 else ", embaixo" if c[1] > .67 else "")
    center = lambda b: (b[0] + b[2] / 2, b[1] + b[3] / 2)
    rel = []
    for i, a in enumerate(objs):
        a["position"] = where(center(a["bbox"]))
        for b in objs[i + 1:]:
            (ax, ay), (bx, by) = center(a["bbox"]), center(b["bbox"])
            ix = max(0, min(a["bbox"][0] + a["bbox"][2], b["bbox"][0] + b["bbox"][2]) - max(a["bbox"][0], b["bbox"][0]))
            iy = max(0, min(a["bbox"][1] + a["bbox"][3], b["bbox"][1] + b["bbox"][3]) - max(a["bbox"][1], b["bbox"][1]))
            small = min(a["bbox"][2] * a["bbox"][3], b["bbox"][2] * b["bbox"][3])
            inside = ix * iy > 0.85 * small and max(a["bbox"][2] * a["bbox"][3], b["bbox"][2] * b["bbox"][3]) > 1.5 * small
            if inside and a["bbox"][2] * a["bbox"][3] > small:  # o menor vem primeiro: "colher na área de mesa"
                a_, b_ = b, a
            else:
                a_, b_ = a, b
            word = "na área de" if inside else "sobreposto a" if ix * iy > 0.4 * small else \
                ("à esquerda de" if ax < bx else "à direita de") if abs(ax - bx) > abs(ay - by) else \
                ("acima de" if ay < by else "abaixo de")
            rel.append(f"{a_['label']} {word} {b_['label']}")
    return {"time_s": ts, "objects": objs, "relations": list(dict.fromkeys(rel))[:20]}
