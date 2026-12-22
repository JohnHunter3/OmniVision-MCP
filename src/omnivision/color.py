"""Colorimetria: medição por plano, correspondência entre imagens e LUTs .cube."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .core import OmniError, cached, content_id, safe_output, safe_path, write_atomic
from .media import get_metadata, load_frame
from .vision import _palette

SIZE = 33


def _frames(path: str, count: int = 12, width: int = 480) -> list[tuple[float, np.ndarray]]:
    """Quadros representativos (um por plano, no máximo `count`)."""
    from .video import detect_scenes, select_keyframes
    meta = get_metadata(path)
    if meta["type"] == "image":
        return [(0.0, load_frame(path, 0, width)[0])]
    if meta["type"] != "video":
        raise OmniError("A análise de cor precisa de vídeo ou imagem.")
    times = select_keyframes(detect_scenes(path)["scenes"], count, meta["duration_s"])
    return [(t, load_frame(path, t, width)[0]) for t in times]


def _lab(img: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(img.astype(np.float32) / 255, cv2.COLOR_BGR2LAB).reshape(-1, 3)


def _cct(img: np.ndarray) -> int | None:
    """Temperatura aproximada (McCamy) a partir dos pixels quase neutros."""
    lab = _lab(img)
    ok = (np.hypot(lab[:, 1], lab[:, 2]) < 14) & (lab[:, 0] > 25) & (lab[:, 0] < 95)
    if ok.mean() < 0.02:
        return None
    rgb = img.reshape(-1, 3)[ok][:, ::-1].astype(np.float64) / 255
    lin = np.where(rgb <= 0.04045, rgb / 12.92, ((rgb + 0.055) / 1.055) ** 2.4).mean(axis=0)
    x, y, z = np.array([[.4124, .3576, .1805], [.2126, .7152, .0722], [.0193, .1192, .9505]]) @ lin
    total = x + y + z
    n = (x / total - 0.3320) / (0.1858 - y / total)
    return int(np.clip(round((449 * n**3 + 3525 * n**2 + 6823.3 * n + 5520.33) / 50) * 50, 1500, 20000))


def measure(img: np.ndarray) -> dict:
    lab = _lab(img)
    L, chroma = lab[:, 0], np.hypot(lab[:, 1], lab[:, 2])
    p = np.percentile(L, [1, 5, 50, 95, 99])
    zones = {"sombras": L < 33, "meios_tons": (L >= 33) & (L < 67), "realces": L >= 67}
    clip = img.reshape(-1, 3)
    return {"luminance_mean": round(float(L.mean()), 1), "contrast": round(float(p[3] - p[1]), 1),
            "black_point": round(float(p[0]), 1), "white_point": round(float(p[4]), 1),
            "saturation": round(float(chroma.mean()), 1), "temperature_k": _cct(img),
            "tones": {k: {"share": round(float(m.mean()), 2),
                          "tint_ab": [round(float(lab[m, i].mean()), 1) for i in (1, 2)] if m.any() else [0, 0]}
                      for k, m in zones.items()},
            "clipped_white": round(float((clip.min(axis=1) >= 254).mean()), 4),
            "clipped_black": round(float((clip.max(axis=1) <= 1).mean()), 4)}


def _look_name(m: dict) -> str:
    if m["saturation"] < 3:
        return "pb"
    sh, hi = m["tones"]["sombras"]["tint_ab"], m["tones"]["realces"]["tint_ab"]
    if sh[1] < -4 and hi[1] > 3:
        return "cinema"
    t = m["temperature_k"]
    if t and t < 5200:
        return "quente"
    if t and t > 8000:
        return "frio"
    return "contrastado" if m["contrast"] > 78 else "natural"


def analyze_color_grade(path: str, max_frames: int = 12) -> dict:
    """Luminância, contraste, saturação, temperatura, zonas tonais, clipping e consistência entre planos."""
    p = safe_path(path)

    def compute(_a: Path) -> dict:
        shots = _frames(str(p), max_frames)
        rows = [{"t": round(t, 2), **measure(img)} for t, img in shots]
        strip = np.vstack([cv2.resize(img, (160, 90), interpolation=cv2.INTER_AREA) for _, img in shots])
        keys = ("luminance_mean", "contrast", "black_point", "white_point", "saturation")
        mean = {k: round(float(np.median([r[k] for r in rows])), 1) for k in keys}
        temps = [r["temperature_k"] for r in rows if r["temperature_k"]]
        mean["temperature_k"] = int(np.median(temps)) if temps else None
        mean["tones"] = measure(strip)["tones"]
        hist = [cv2.calcHist([strip], [c], None, [16], [0, 256]).flatten() for c in (2, 1, 0)]
        v = get_metadata(str(p)).get("video") or {}
        outliers = [r["t"] for r in rows if abs(r["luminance_mean"] - mean["luminance_mean"]) > 18
                    or (r["temperature_k"] and mean["temperature_k"]
                        and abs(r["temperature_k"] - mean["temperature_k"]) > 1800)]
        issues = []
        if any(r["clipped_white"] > 0.02 for r in rows):
            issues.append("realces estourados em parte dos planos")
        if any(r["clipped_black"] > 0.15 for r in rows):
            issues.append("sombras sem detalhe em parte dos planos")
        if mean["contrast"] < 35:
            issues.append("contraste baixo")
        return {"overall": mean | {"look": _look_name(mean)}, "palette": _palette(strip, 6),
                "histogram_rgb_16": {k: [round(float(x / h.sum()), 3) for x in h] for k, h in zip("rgb", hist)},
                "consistency": {"luminance_std": round(float(np.std([r["luminance_mean"] for r in rows])), 1),
                                "outlier_times": outliers}, "issues": issues, "shots": rows,
                "source": {k: v.get(k) for k in ("color_space", "color_primaries", "color_transfer", "color_range",
                                                 "dynamic_range", "bit_depth")},
                "note": "Temperatura é aproximada (pixels quase neutros); cenas coloridas por escolha artística "
                        "podem parecer desvio."}

    return cached(p, "grade", {"n": max_frames}, compute)[0]


# --------------------------------------------------------------------------------------- LUT
def _grid() -> np.ndarray:
    """Todos os pontos da LUT em BGR 0..1, com o vermelho variando mais rápido (ordem do .cube)."""
    v = np.linspace(0, 1, SIZE, dtype=np.float32)
    b, g, r = np.meshgrid(v, v, v, indexing="ij")
    return np.stack([b, g, r], axis=-1).reshape(-1, 1, 3)


def _write_cube(out: Path, bgr: np.ndarray, title: str) -> None:
    rgb = np.clip(bgr.reshape(-1, 3)[:, ::-1], 0, 1)
    body = "\n".join(f"{r:.6f} {g:.6f} {b:.6f}" for r, g, b in rgb)
    write_atomic(out, f'TITLE "{title}"\nLUT_3D_SIZE {SIZE}\nDOMAIN_MIN 0 0 0\nDOMAIN_MAX 1 1 1\n{body}\n')


def _transfer(src: np.ndarray, ref: np.ndarray, strength: float) -> np.ndarray:
    """LUT: curva tonal por quantis e deslocamento de cor por faixa de luminância, com limites."""
    grid = _grid()
    lab = cv2.cvtColor(grid, cv2.COLOR_BGR2LAB).reshape(-1, 3)
    q = np.linspace(0, 100, 21)
    a, b = np.percentile(src[:, 0], q), np.percentile(ref[:, 0], q)
    a = np.maximum.accumulate(a + np.arange(21) * 1e-3)
    knots, goal = np.concatenate([[0], a, [100]]), np.concatenate([[0], b, [100]])
    order = np.argsort(knots, kind="stable")
    curve = np.interp(np.arange(101), knots[order], goal[order])
    curve = cv2.GaussianBlur(curve.reshape(1, -1).astype(np.float32), (0, 0), 5, borderType=cv2.BORDER_REPLICATE).ravel()
    # limita a inclinação: evita esmagar detalhes ou criar faixas
    slope = np.clip(np.diff(curve), 0.35, 2.2)
    curve = np.clip(curve[0] + np.concatenate([[0], np.cumsum(slope)]), 0, 100)
    L = np.interp(lab[:, 0], np.arange(101), curve)
    out = lab.copy()
    out[:, 0] = lab[:, 0] + (L - lab[:, 0]) * strength
    sat = np.clip((np.hypot(ref[:, 1], ref[:, 2]).mean() + 1) / (np.hypot(src[:, 1], src[:, 2]).mean() + 1), 0.5, 1.7)
    centers, weights = (16, 50, 84), []
    for c in centers:
        weights.append(np.exp(-((lab[:, 0] - c) ** 2) / (2 * 20**2)))
    w = np.array(weights) / np.sum(weights, axis=0)
    for ch in (1, 2):
        shift = np.zeros(len(lab))
        for k, c in enumerate(centers):
            s, r = src[np.abs(src[:, 0] - c) < 25, ch], ref[np.abs(ref[:, 0] - c) < 25, ch]
            if len(s) > 50 and len(r) > 50:
                shift += w[k] * float(np.clip(r.mean() - s.mean() * sat, -22, 22))
        fade = np.clip(np.minimum(lab[:, 0], 100 - lab[:, 0]) / 12, 0, 1)  # preto e branco continuam neutros
        out[:, ch] = lab[:, ch] + ((lab[:, ch] * sat + shift * fade) - lab[:, ch]) * strength
    return cv2.cvtColor(out.astype(np.float32).reshape(-1, 1, 3), cv2.COLOR_LAB2BGR)


def apply_lut(img: np.ndarray, cube: np.ndarray) -> np.ndarray:
    """Aplicação trilinear (para medir o efeito sem renderizar vídeo)."""
    from scipy.ndimage import map_coordinates
    lut = np.clip(cube.reshape(SIZE, SIZE, SIZE, 3), 0, 1)
    coords = (img.reshape(-1, 3).astype(np.float32) / 255 * (SIZE - 1)).T  # b, g, r = eixos 0, 1, 2
    out = np.stack([map_coordinates(lut[..., c], coords, order=1) for c in range(3)], axis=-1)
    return np.uint8(np.round(out.reshape(img.shape) * 255))


def _sample(path: str) -> np.ndarray:
    return np.concatenate([_lab(cv2.resize(i, (200, 200), interpolation=cv2.INTER_AREA)) for _, i in _frames(path, 8)])


def match_color(path: str, reference: str, strength: float = 0.8) -> dict:
    """Cria uma LUT .cube que aproxima as cores de `path` às da referência. Use em look.lut."""
    p, r = safe_path(path), safe_path(reference)
    strength = float(np.clip(strength, 0, 1))
    src, ref = _sample(str(p)), _sample(str(r))
    cube = _transfer(src, ref, strength)
    from .audio import export_dir
    out = safe_output(export_dir(p) / f"cor_{content_id(r)[:8]}_{round(strength * 100)}.cube")
    _write_cube(out, cube, f"OmniVision {r.stem[:40]}".replace('"', ""))
    after = np.concatenate([_lab(apply_lut(cv2.resize(i, (200, 200), interpolation=cv2.INTER_AREA), cube))
                            for _, i in _frames(str(p), 8)])
    dist = lambda a, b: float(np.mean([np.abs(np.percentile(a[:, c], np.arange(5, 100, 10))
                                              - np.percentile(b[:, c], np.arange(5, 100, 10))).mean() for c in range(3)]))
    return {"lut": str(out), "strength": strength, "distance_before": round(dist(src, ref), 2),
            "distance_after": round(dist(after, ref), 2),
            "note": "Transferência aproximada; confira tons de pele numa prévia."}


def auto_correct(path: str, strength: float = 0.8) -> dict:
    """LUT de correção básica: equilíbrio de branco, pontos de preto/branco e exposição, sem estourar."""
    p = safe_path(path)
    strength = float(np.clip(strength, 0, 1))
    frames = [i for _, i in _frames(str(p), 8)]
    src = np.concatenate([_lab(cv2.resize(i, (200, 200), interpolation=cv2.INTER_AREA)) for i in frames])
    lo, mid, hi = np.percentile(src[:, 0], [1, 50, 99])
    neutral = np.hypot(src[:, 1], src[:, 2]) < 18
    cast = src[neutral][:, 1:].mean(axis=0) if neutral.mean() > 0.05 else np.zeros(2)
    lab = cv2.cvtColor(_grid(), cv2.COLOR_BGR2LAB).reshape(-1, 3)
    scale = float(np.clip(94 / max(hi - lo, 20), 0.9, 1.35))
    base = np.clip((lab[:, 0] - lo) * scale + 2, 0, 100)
    now = np.clip((mid - lo) * scale + 2, 5, 95) / 100
    gamma = float(np.clip(np.log(0.48) / np.log(now), 0.75, 1.3))
    new = lab.copy()
    new[:, 0] = lab[:, 0] + (100 * (base / 100) ** gamma - lab[:, 0]) * strength
    fade = np.clip(np.minimum(lab[:, 0], 100 - lab[:, 0]) / 12, 0, 1)[:, None]
    new[:, 1:] = lab[:, 1:] - np.clip(cast, -14, 14) * strength * fade
    cube = cv2.cvtColor(new.astype(np.float32).reshape(-1, 1, 3), cv2.COLOR_LAB2BGR)
    from .audio import export_dir
    out = safe_output(export_dir(p) / f"correcao_{round(strength * 100)}.cube")
    _write_cube(out, cube, "OmniVision correcao")
    b, a = [measure(np.vstack([cv2.resize(x, (200, 200)) for x in s])) for s in
            (frames, [apply_lut(i, cube) for i in frames])]
    keep = ("luminance_mean", "contrast", "temperature_k", "clipped_white", "clipped_black")
    return {"lut": str(out), "before": {k: b[k] for k in keep}, "after": {k: a[k] for k in keep}}


def convert_dynamic_range(path: str, to: str = "sdr") -> dict:
    """Converte HDR→SDR com mapeamento de tons, ou SDR→HDR (hdr10 ou hlg) sem inventar brilho que não foi gravado."""
    from .audio import export_dir
    from .core import ffmpeg_input, heavy_slot, run, tool
    p = safe_path(path)
    if to not in ("sdr", "hdr10", "hlg"):
        raise OmniError("to deve ser sdr, hdr10 ou hlg.")
    v = get_metadata(str(p)).get("video")
    if not v:
        raise OmniError("Arquivo sem vídeo.")
    is_hdr = v.get("dynamic_range") == "HDR"
    if is_hdr == (to != "sdr"):
        raise OmniError(f"O vídeo já é {'HDR' if is_hdr else 'SDR'}.")
    out = safe_output(export_dir(p) / f"{p.stem}_{to}.mp4")
    if to == "sdr":
        vf = "zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,zscale=t=bt709:m=bt709:r=tv,format=yuv420p"
        codec = ["-c:v", "libx264", "-preset", "medium", "-crf", "17", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
    else:
        trc = "smpte2084" if to == "hdr10" else "arib-std-b67"
        # o branco do SDR vai para 203 nits (BT.2408); acima disso não há informação na origem
        vf = f"setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv,zscale=t=linear:npl=203,format=gbrpf32le,zscale=p=bt2020:t={trc}:m=bt2020nc:r=tv:npl=203,format=yuv420p10le"
        extra = ":hdr10=1:max-cll=203,120:master-display=G(13250,34500)B(7500,3000)R(34000,16000)WP(15635,16450)L(10000000,50)" if to == "hdr10" else ""
        codec = ["-c:v", "libx265", "-preset", "medium", "-crf", "18", "-tag:v", "hvc1", "-color_primaries", "bt2020", "-color_trc", trc, "-colorspace", "bt2020nc",
                 "-x265-params", f"log-level=error:colorprim=bt2020:transfer={trc}:colormatrix=bt2020nc{extra}"]
    with heavy_slot():
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(p), "-vf", vf, *codec, "-c:a", "copy", str(out)])
    after = get_metadata(str(out))["video"]
    return {"path": str(out), "before": {k: v.get(k) for k in ("dynamic_range", "pix_fmt")}, "after": {k: after.get(k) for k in ("dynamic_range", "pix_fmt")},
            "note": "" if to == "sdr" else "O arquivo é HDR, mas o brilho máximo continua o do original (203 nits): serve para compatibilidade, não cria detalhe novo."}
