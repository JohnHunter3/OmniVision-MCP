"""Objetos (YOLOX ONNX), rastreamento, cor, iluminação, composição e qualidade."""

from __future__ import annotations

import base64
import json
import urllib.request
from urllib.parse import urlsplit
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .core import OmniError, cached, config, current_job, gpu_usable, heavy_slot, safe_path
from .media import get_metadata, jpeg_bytes, load_frame
from .models import require
from .video import detect_scenes, sample_times

COCO = ("pessoa bicicleta carro moto avião ônibus trem caminhão barco semáforo hidrante placa_pare "
        "parquímetro banco pássaro gato cachorro cavalo ovelha vaca elefante urso zebra girafa mochila "
        "guarda-chuva bolsa gravata mala frisbee esquis snowboard bola pipa taco_beisebol luva_beisebol "
        "skate prancha_surf raquete garrafa taça copo garfo faca colher tigela banana maçã sanduíche "
        "laranja brócolis cenoura cachorro-quente pizza rosquinha bolo cadeira sofá vaso_planta cama "
        "mesa_jantar vaso_sanitário tv notebook mouse controle_remoto teclado celular micro-ondas forno "
        "torradeira pia geladeira livro relógio vaso tesoura urso_pelúcia secador escova_dentes").split()


@lru_cache(maxsize=1)
def _session(use_cuda: bool):
    import onnxruntime as ort
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = config().threads
    opts.log_severity_level = 3
    providers = ["CPUExecutionProvider"]
    if use_cuda and "CUDAExecutionProvider" in ort.get_available_providers():
        providers.insert(0, "CUDAExecutionProvider")
    return ort.InferenceSession(str(require("yolox-s")), opts, providers=providers)


def detect_in_image(img: np.ndarray, conf: float = 0.35) -> list[dict]:
    session = _session(gpu_usable())
    size = 640
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    canvas = np.full((size, size, 3), 114, np.uint8)
    resized = cv2.resize(img, (int(w * r), int(h * r)))
    canvas[: resized.shape[0], : resized.shape[1]] = resized
    blob = canvas.transpose(2, 0, 1)[None].astype(np.float32)
    out = session.run(None, {session.get_inputs()[0].name: blob})[0][0]
    grids, strides = [], []
    for s in (8, 16, 32):
        g = size // s
        xv, yv = np.meshgrid(np.arange(g), np.arange(g))
        grids.append(np.stack((xv, yv), 2).reshape(-1, 2))
        strides.append(np.full((g * g, 1), s))
    grid, stride = np.concatenate(grids), np.concatenate(strides)
    xy = (out[:, :2] + grid) * stride
    wh = np.exp(out[:, 2:4]) * stride
    scores = out[:, 4:5] * out[:, 5:]
    cls = scores.argmax(1)
    best = scores[np.arange(len(cls)), cls]
    keep = best >= conf
    boxes = np.concatenate((xy - wh / 2, wh), 1)[keep] / r
    best, cls = best[keep], cls[keep]
    idx = cv2.dnn.NMSBoxesBatched(boxes.tolist(), best.tolist(), cls.tolist(), conf, 0.45)
    result = []
    for i in np.array(idx).flatten():
        x, y, bw, bh = boxes[i]
        result.append({"label": COCO[cls[i]], "confidence": round(float(best[i]), 2),
                       "bbox": [round(float(np.clip(v, 0, 1)), 4) for v in (x / w, y / h, bw / w, bh / h)]})
    return sorted(result, key=lambda d: -d["confidence"])


def _times(path: str, max_frames: int, start: float, end: float | None,
           interval: float | None = None) -> list[float]:
    meta = get_metadata(path)
    if meta["type"] == "image":
        return [0.0]
    if interval:
        return sample_times(path, max_frames, start, end, interval)
    scenes = detect_scenes(path, start=start, end=end)["scenes"]
    keys = [s["key_time"] for s in scenes]
    if len(keys) >= max_frames:
        return [keys[int(i)] for i in np.linspace(0, len(keys) - 1, max_frames)]
    extra = sample_times(path, max_frames - len(keys), start, end)
    return sorted(set(keys + extra))


def detect_objects(path: str, max_frames: int = 16, start: float = 0.0, end: float | None = None,
                   confidence: float = 0.35) -> dict:
    p = safe_path(path)

    def compute(_a: Path) -> dict:
        frames = []
        with heavy_slot():
            for t in _times(str(p), max_frames, start, end):
                current_job.get().check()
                img, pts = load_frame(str(p), t, 960)
                frames.append({"time_s": pts, "objects": detect_in_image(img, confidence)})
        summary: dict[str, dict] = {}
        for f in frames:
            counts: dict[str, int] = {}
            for o in f["objects"]:
                counts[o["label"]] = counts.get(o["label"], 0) + 1
            for label, n in counts.items():
                s = summary.setdefault(label, {"frames": 0, "max_simultaneous": 0, "first_s": f["time_s"]})
                s["frames"] += 1
                s["max_simultaneous"] = max(s["max_simultaneous"], n)
        return {"model": "YOLOX-s (80 classes COCO)", "frames": frames, "summary": summary,
                "note": "Só reconhece classes COCO; ausência não prova que o objeto não existe."}

    return cached(p, "objects", {"n": max_frames, "s": start, "e": end, "c": confidence}, compute)[0]


def _iou(a: list[float], b: list[float]) -> float:
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    inter = ix * iy
    return inter / (a[2] * a[3] + b[2] * b[3] - inter + 1e-9)


def _predict(track: dict, pts: float) -> list[float]:
    """Posição esperada em `pts`, supondo a velocidade dos dois últimos pontos."""
    x, y, w, h = track["last_bbox"]
    if len(track["points"]) > 1:
        (t0, x0, y0, w0, h0), (t1, x1, y1, w1, h1) = track["points"][-2:]
        if t1 > t0:
            k = (pts - t1) / (t1 - t0)
            x += k * (x1 + w1 / 2 - x0 - w0 / 2)
            y += k * (y1 + h1 / 2 - y0 - h0 / 2)
    return [x, y, w, h]


def _associate(tracks: list[dict], found: list[dict], pts: float, max_gap: float) -> dict[int, int]:
    """Pares detecção -> trilha, do maior IoU para o menor: primeiro contra a posição
    prevista (cruzamentos), depois contra a última vista (quem parou ou voltou)."""
    match: dict[int, int] = {}
    for where in (lambda tr: _predict(tr, pts), lambda tr: tr["last_bbox"]):
        pairs = [(_iou(where(tr), o["bbox"]), i, j) for i, tr in enumerate(tracks)
                 for j, o in enumerate(found) if tr["label"] == o["label"] and pts - tr["end"] <= max_gap]
        for score, i, j in sorted(pairs, reverse=True):
            if score >= 0.25 and j not in match and i not in match.values():
                match[j] = i
    return match


def track_objects(path: str, start: float = 0.0, end: float | None = None, interval: float = 0.5,
                  max_frames: int = 60) -> dict:
    p = safe_path(path)

    def compute(_a: Path) -> dict:
        tracks: list[dict] = []
        times = _times(str(p), max_frames, start, end, interval)
        with heavy_slot():
            for t in times:
                current_job.get().check()
                img, pts = load_frame(str(p), t, 960)
                found = detect_in_image(img)
                match = _associate(tracks, found, pts, interval * 2.5)
                for j, o in enumerate(found):
                    if (i := match.get(j)) is not None:
                        tracks[i].update(end=pts, last_bbox=o["bbox"])
                        tracks[i]["points"].append([pts, *o["bbox"]])
                    else:
                        tracks.append({"id": len(tracks) + 1, "label": o["label"], "start": pts, "end": pts,
                                       "last_bbox": o["bbox"], "points": [[pts, *o["bbox"]]]})
        for tr in tracks:
            del tr["last_bbox"]
        result = {"tracks": [t for t in tracks if len(t["points"]) > 1 or len(tracks) <= 10],
                  "method": "associação por IoU entre quadros amostrados"}
        if len(times) < max_frames:  # coube tudo
            return result
        stop = get_metadata(str(p)).get("duration_s", 0.0)
        stop = min(end, stop) if end is not None else stop
        if stop - times[-1] > interval * 1.5:  # nunca cortar calado
            result |= {"analyzed_until_s": times[-1], "note": f"Analisado só até {times[-1]:.1f} s de {stop:.1f} s: "
                       "aumente max_frames ou interval, ou peça o trecho com start/end."}
        return result

    return cached(p, "tracks", {"s": start, "e": end, "i": interval, "n": max_frames}, compute)[0]


# ------------------------------------------------------------------- medições de imagem
def _palette(img: np.ndarray, k: int = 5) -> list[dict]:
    data = cv2.resize(img, (96, 96)).reshape(-1, 3).astype(np.float32)
    cv2.setRNGSeed(7)
    _, labels, centers = cv2.kmeans(data, k, None, (cv2.TERM_CRITERIA_EPS + 10, 20, 1.0), 2,
                                    cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    return [{"hex": "#{:02x}{:02x}{:02x}".format(*[int(c) for c in centers[i][::-1]]),
             "share": round(float(counts[i] / counts.sum()), 3)} for i in np.argsort(-counts) if counts[i]]


def measure_image(img: np.ndarray) -> dict:
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    b, g, r = (float(img[:, :, i].mean()) for i in range(3))
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    # ruído: desvio do resíduo nas regiões planas
    residual = gray.astype(np.float32) - cv2.medianBlur(gray, 3)
    grad = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0)) + np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1))
    flat = grad < np.percentile(grad, 40) + 1
    noise = float(residual[flat].std()) if flat.sum() > 100 else 0.0
    mean = float(gray.mean())
    low, high = float((gray < 8).mean()), float((gray > 247).mean())
    return {"brightness": round(mean, 1), "contrast": round(float(gray.std()), 1),
            "saturation": round(float(hsv[:, :, 1].mean()), 1),
            "shadows_clipped_pct": round(low * 100, 2), "highlights_clipped_pct": round(high * 100, 2),
            "sharpness_laplacian": round(lap, 1), "noise_sigma_est": round(noise, 2),
            "color_temperature": "quente" if r > b * 1.08 else "frio" if b > r * 1.08 else "neutro",
            "mean_rgb": [round(r), round(g), round(b)],
            "exposure": "subexposto" if mean < 60 else "superexposto" if mean > 200 else "adequada",
            "focus": "desfocado/liso" if lap < 40 else "moderado" if lap < 150 else "nítido"}


def composition(img: np.ndarray, objects: list[dict] | None = None) -> dict:
    h, w = img.shape[:2]
    gray = cv2.cvtColor(cv2.resize(img, (320, max(2, round(320 * h / w)))), cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 80, 160).astype(np.float64)
    total = edges.sum() + 1e-9
    eh, ew = edges.shape
    cx = float((edges.sum(0) * np.arange(ew)).sum() / total / ew)
    cy = float((edges.sum(1) * np.arange(eh)).sum() / total / eh)
    thirds = [(x, y) for x in (1 / 3, 2 / 3) for y in (1 / 3, 2 / 3)]
    subject = next((o for o in objects or [] if o["label"] == "pessoa"), (objects or [None])[0])
    result = {"visual_center": [round(cx, 3), round(cy, 3)],
              "left_right_balance": round(float(edges[:, : ew // 2].sum() / total), 3),
              "edge_density": round(float((edges > 0).mean()), 4)}
    if subject:
        x, y, bw, bh = subject["bbox"]
        sx, sy, area = x + bw / 2, y + bh / 2, bw * bh
        result["main_subject"] = {"label": subject["label"], "center": [round(sx, 3), round(sy, 3)],
                                  "area": round(area, 3)}
        result["near_thirds"] = min(np.hypot(sx - a, y - b) for a, b in thirds) < 0.12
        result["centered"] = abs(sx - 0.5) < 0.1
        if subject["label"] == "pessoa":
            result["shot_type_estimate"] = ("close/primeiro plano" if bh > 0.75 and area > 0.3 else
                                            "plano médio" if bh > 0.5 else
                                            "plano americano/conjunto" if bh > 0.25 else "plano geral")
    return result


def _per_frame(path: str, op: str, fn, max_frames: int, start: float, end: float | None) -> dict:
    p = safe_path(path)

    def compute(_a: Path) -> dict:
        out = []
        for t in _times(str(p), max_frames, start, end):
            current_job.get().check()
            img, pts = load_frame(str(p), t, 960)
            out.append({"time_s": pts} | fn(img))
        return {"frames": out}

    return cached(p, op, {"n": max_frames, "s": start, "e": end}, compute)[0]


def analyze_colors(path: str, max_frames: int = 8, start: float = 0.0, end: float | None = None) -> dict:
    res = _per_frame(path, "colors", lambda i: {"palette": _palette(i)} | {
        k: v for k, v in measure_image(i).items()
        if k in ("saturation", "color_temperature", "mean_rgb")}, max_frames, start, end)
    return res | {"overall_saturation": round(float(np.mean([f["saturation"] for f in res["frames"]])), 1)}


def analyze_lighting(path: str, max_frames: int = 8, start: float = 0.0, end: float | None = None) -> dict:
    keys = ("brightness", "contrast", "shadows_clipped_pct", "highlights_clipped_pct", "exposure",
            "color_temperature")
    return _per_frame(path, "lighting", lambda i: {k: v for k, v in measure_image(i).items() if k in keys},
                      max_frames, start, end)


def analyze_visual_quality(path: str, max_frames: int = 8, start: float = 0.0,
                           end: float | None = None) -> dict:
    res = _per_frame(path, "quality", measure_image, max_frames, start, end)
    frames = res["frames"]
    avg = {k: round(float(np.mean([f[k] for f in frames])), 2) for k in
           ("brightness", "contrast", "saturation", "sharpness_laplacian", "noise_sigma_est")}
    issues = []
    if avg["sharpness_laplacian"] < 40:
        issues.append("imagem pouco nítida (ou cenas lisas)")
    if avg["brightness"] < 60:
        issues.append("escuro")
    if avg["brightness"] > 200:
        issues.append("claro demais")
    if avg["contrast"] < 25:
        issues.append("baixo contraste")
    if avg["noise_sigma_est"] > 6:
        issues.append("ruído visual perceptível")
    return res | {"average": avg, "issues": issues}


def analyze_composition(path: str, max_frames: int = 8, start: float = 0.0,
                        end: float | None = None) -> dict:
    with heavy_slot():
        return _per_frame(path, "composition", lambda i: composition(i, detect_in_image(i)),
                          max_frames, start, end)


def identify_repeated_elements(path: str) -> dict:
    from .video import hamming
    scenes = detect_scenes(path)["scenes"]
    groups: list[list[dict]] = []
    for s in scenes:
        for g in groups:
            if hamming(g[0]["hash"], s["hash"]) <= 8:
                g.append(s)
                break
        else:
            groups.append([s])
    return {"repeated_shots": [[{"scene": s["index"], "start": s["start"]} for s in g]
                               for g in groups if len(g) > 1]}


def _is_local(url: str) -> bool:
    """Compara o host de verdade: prefixo de texto aceitaria http://127.0.0.1.exemplo.com."""
    u = urlsplit(url)
    return u.scheme == "http" and u.hostname in ("127.0.0.1", "localhost", "::1")


def describe_scene(path: str, time_s: float, question: str = "") -> dict:
    """Descrição por modelo de visão local (Ollama), quando houver um instalado."""
    img, pts = load_frame(path, time_s, 768)
    model = config().ollama_vision_model
    fallback = {"time_s": pts, "available": False,
                "note": "Sem modelo de visão local configurado. Use extract_frames e deixe o modelo "
                        "multimodal do cliente interpretar a imagem."}
    if not model:
        return fallback
    if not _is_local(config().ollama_url):
        raise OmniError("ollama_url precisa ser local.")
    body = json.dumps({"model": model, "stream": False, "keep_alive": 0,
                       "prompt": question or "Descreva objetivamente esta imagem em português.",
                       "images": [base64.b64encode(jpeg_bytes(img, 768)).decode()]}).encode()
    with heavy_slot():
        try:
            req = urllib.request.Request(config().ollama_url + "/api/generate", body,
                                         {"Content-Type": "application/json"})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=300) as resp:
                answer = json.load(resp)["response"]
        except (OSError, KeyError, ValueError) as exc:
            return fallback | {"note": f"Ollama indisponível: {exc}"}
    return {"time_s": pts, "available": True, "model": model, "description": answer.strip(),
            "kind": "interpretação estimada por modelo pequeno"}
