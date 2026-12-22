"""Cenas, transições, movimento, quadros representativos e mosaicos."""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .core import OmniError, cached, safe_path, write_atomic
from .media import fmt_time, get_metadata, iter_frames, jpeg_bytes, load_frame


def _phash(gray: np.ndarray) -> int:
    d = cv2.dct(np.float32(cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)))[:8, :8]
    bits = (d > np.median(d[1:])).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def hamming(a: str | int, b: str | int) -> int:
    a = int(a, 16) if isinstance(a, str) else a
    b = int(b, 16) if isinstance(b, str) else b
    return (a ^ b).bit_count()


def _spans(mask: np.ndarray, times: np.ndarray, min_len: float, end_time: float) -> list[dict]:
    spans, i, n = [], 0, len(mask)
    while i < n:
        if not mask[i]:
            i += 1
            continue
        j = i
        while j + 1 < n and mask[j + 1]:
            j += 1
        stop = times[j + 1] if j + 1 < n else end_time
        if stop - times[i] >= min_len:
            spans.append({"start": round(float(times[i]), 3), "end": round(float(stop), 3)})
        i = j + 1
    return spans


def _analyze(path: Path, threshold: float, start: float, end: float | None) -> dict:
    """Uma única decodificação gera todos os sinais temporais de vídeo."""
    meta = get_metadata(str(path))
    total = meta.get("duration_s", 0.0)
    span = (end if end is not None else total) - start
    fps = 10.0 if span > 900 else None  # vídeos longos: amostragem temporal
    times, diffs, hdiffs, luma, std, motion, sharp, hashes = [], [], [], [], [], [], [], []
    prev = prev_hist = None
    for t, frame in iter_frames(path, 192, start, end, fps):
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        hist = cv2.calcHist([hsv], [0, 1, 2], None, [16, 4, 8], [0, 180, 0, 256, 0, 256])
        cv2.normalize(hist, hist, 1.0, 0, cv2.NORM_L1)
        small = cv2.resize(frame, (64, 36), interpolation=cv2.INTER_AREA).astype(np.int16)
        times.append(t)
        luma.append(float(gray.mean()))
        std.append(float(gray.std()))
        sharp.append(float(cv2.Laplacian(gray, cv2.CV_64F).var()))
        hashes.append(_phash(gray))
        if prev is None:
            diffs.append(0.0)
            hdiffs.append(0.0)
            motion.append(0.0)
        else:
            diffs.append(float(np.abs(small - prev[0]).mean()))
            hdiffs.append(float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)))
            motion.append(float(cv2.absdiff(gray, prev[1]).mean()))
        prev, prev_hist = (small, gray), hist
    if not times:
        raise OmniError("Nenhum quadro decodificado no intervalo.")

    times_a = np.array(times)
    d, hd, lum = np.array(diffs), np.array(hdiffs), np.array(luma)
    n = len(times_a)
    frame_dt = float(np.median(np.diff(times_a))) if n > 1 else 0.04
    end_time = float(min(times_a[-1] + frame_dt, total or times_a[-1] + frame_dt))
    score = d * 0.7 + hd * 60  # diferença de pixels + mudança de distribuição de cor

    cuts: list[dict] = []
    last = times_a[0]
    for i in range(1, n):
        lo, hi = max(1, i - 8), min(n, i + 9)
        neigh = np.concatenate([score[lo:i], score[i + 1:hi]])
        local = float(np.median(neigh)) if neigh.size else 0.0
        if (d[i] >= 10 and score[i] >= threshold and score[i] >= local * 2.5 + 6 and score[i] == score[max(1, i - 2):i + 3].max()
                and times_a[i] - last >= 0.12):
            cuts.append({"time": round(float(times_a[i]), 3), "type": "corte",
                         "score": round(float(score[i]), 1),
                         "confidence": round(float(min(1.0, score[i] / (threshold * 2.5))), 2)})
            last = times_a[i]

    black = _spans((lum < 24) & (np.array(std) < 14), times_a, 0.1, end_time)
    frozen = _spans(np.array(motion) < 0.12, times_a, 1.0, end_time)

    # Fades: rampa de luminância partindo de/chegando ao preto.
    fades = []
    for b in black:
        for kind, edge, step in (("fade_out", b["start"], -1), ("fade_in", b["end"], 1)):
            i = int(np.searchsorted(times_a, edge - 1e-6))
            i = min(i, n - 1)
            j, length = i, 0
            while 0 <= j + step < n and abs(times_a[j + step] - edge) <= 3.0:
                delta = lum[j + step] - lum[j]
                if delta < 0.4:
                    break
                j += step
                length += 1
            if length >= 4 and abs(lum[j] - lum[i]) > 25:
                a, z = sorted((float(times_a[i]), float(times_a[j])))
                fades.append({"type": kind, "start": round(a, 3), "end": round(z, 3), "confidence": 0.8})

    # Dissoluções: mistura gradual sem pico; o quadro central ≈ média das pontas.
    dissolves = []
    win = max(6, int(round(0.6 / max(frame_dt, 1e-3))))
    i = 1
    while i + win < n:
        seg = d[i:i + win]
        near_cut = any(times_a[i] - 0.2 <= c["time"] <= times_a[i + win] + 0.2 for c in cuts)
        if (not near_cut and (seg > 0.6).mean() > 0.85 and seg.max() < seg.mean() * 2.0
                and lum[i:i + win].min() > 24 and hamming(hashes[i], hashes[i + win]) >= 18):
            dissolves.append({"type": "dissolucao_provavel", "start": round(float(times_a[i]), 3),
                              "end": round(float(times_a[i + win]), 3), "confidence": 0.5})
            i += win
        else:
            i += 1

    bounds = [float(times_a[0])] + [c["time"] for c in cuts] + \
             [round((x["start"] + x["end"]) / 2, 3) for x in dissolves] + [end_time]
    bounds = sorted(set(round(b, 3) for b in bounds))
    scenes = []
    for k, (a, b) in enumerate(zip(bounds, bounds[1:]), 1):
        idx = np.where((times_a >= a - 1e-6) & (times_a < b - 1e-6))[0]
        if not idx.size:
            continue
        inner = idx[1:] if idx.size > 1 else idx
        m = float(np.mean(np.array(motion)[inner]))
        # representativo: nítido, não preto, afastado das bordas
        core = idx[int(len(idx) * 0.15): max(int(len(idx) * 0.15) + 1, int(np.ceil(len(idx) * 0.85)))]
        quality = [sharp[i] * (0.2 if lum[i] < 24 else 1.0) for i in core]
        rep = int(core[int(np.argmax(quality))])
        scenes.append({"index": k, "start": round(a, 3), "end": round(b, 3),
                       "duration": round(b - a, 3), "motion": round(m, 2),
                       "motion_level": "parado" if m < 0.5 else "baixo" if m < 3 else
                                       "médio" if m < 9 else "alto",
                       "brightness": round(float(lum[idx].mean()), 1),
                       "key_time": round(float(times_a[rep]), 3), "hash": f"{hashes[rep]:016x}"})

    step = max(1, n // 1200)
    return {"frames_analyzed": n, "sampled_fps": fps, "frame_interval_s": round(frame_dt, 4),
            "duration_analyzed_s": round(end_time - float(times_a[0]), 3), "cuts": cuts,
            "transitions": sorted(fades + dissolves, key=lambda x: x["start"]),
            "black": black, "frozen": frozen, "scenes": scenes,
            "cuts_per_minute": round(len(cuts) * 60 / max(0.1, end_time - float(times_a[0])), 1),
            "motion_series": [[round(float(times_a[i]), 3), round(float(max(motion[i:i + step])), 2)]
                              for i in range(0, n, step)]}


def detect_scenes(path: str, threshold: float = 22.0, start: float = 0.0,
                  end: float | None = None) -> dict:
    p = safe_path(path)
    params = {"th": threshold, "start": start, "end": end}
    result, hit = cached(p, "scenes", params, lambda _a: _analyze(p, threshold, start, end))
    return result | {"cached": hit}


def select_keyframes(scenes: list[dict], max_frames: int, duration: float) -> list[float]:
    """Amostragem adaptativa: cenas paradas/repetidas gastam menos quadros."""
    picks: list[tuple[float, float]] = []  # (prioridade, tempo)
    seen: list[str] = []
    for s in scenes:
        dup = any(hamming(s["hash"], h) <= 6 for h in seen)
        seen.append(s["hash"])
        picks.append((0.1 if dup else 10 + s["duration"], s["key_time"]))
        if not dup and s["motion"] > 1.5:
            step = 2.0 if s["motion"] > 6 else 5.0
            t = s["start"] + step
            while t < s["end"] - step / 2:
                picks.append((s["motion"] / 2, round(t, 3)))
                t += step
    if len(picks) > max_frames:
        ranked = sorted(picks, reverse=True)[:max_frames]
        if max_frames >= 4:  # garante cobertura temporal
            slots = max_frames // 2
            ranked = ranked[:max_frames - slots]
            first, last = scenes[0]["start"], scenes[-1]["end"]
            for k in range(slots):
                target = first + (last - first) * (k + 0.5) / slots
                rest = [x for x in picks if x not in ranked]
                if rest:
                    ranked.append(min(rest, key=lambda x: abs(x[1] - target)))
        picks = ranked
    elif len(scenes) == 1 and max_frames >= 3 and scenes[0]["duration"] > 3:
        a, length = scenes[0]["start"], scenes[0]["duration"]
        extra = {round(a + length * f, 3) for f in (0.1, 0.9)}
        picks += [(1.0, t) for t in extra if all(abs(t - x[1]) > 1 for x in picks)]
    return sorted({t for _, t in picks})[:max_frames]


def sample_times(path: str, count: int, start: float = 0.0, end: float | None = None,
                 interval: float | None = None) -> list[float]:
    duration = get_metadata(str(safe_path(path))).get("duration_s", 0.0)
    end = min(end if end is not None else duration, duration)
    if end <= start:
        return [start]
    if interval:
        return [round(float(t), 3) for t in np.arange(start, end, max(interval, 0.01))][:count]
    return [round(start + (end - start) * (k + 0.5) / count, 3) for k in range(count)]


def contact_sheet(path: str, times: list[float], columns: int = 4, tile_width: int = 320) -> dict:
    p = safe_path(path)
    if not times:
        raise OmniError("Nenhum timestamp para o mosaico.")
    times = times[:48]
    columns = max(1, min(columns, len(times), 8))
    tile_width = int(np.clip(tile_width, 120, 640))

    def compute(art: Path) -> dict:
        tiles, real = [], []
        for t in times:
            img, pts = load_frame(str(p), t, tile_width)
            h = round(img.shape[0] * tile_width / img.shape[1])
            img = cv2.resize(img, (tile_width, h), interpolation=cv2.INTER_AREA)
            label = fmt_time(pts)[3:]
            scale = tile_width / 520
            (tw, th), _ = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, scale, 1)
            cv2.rectangle(img, (0, 0), (tw + 10, th + 10), (0, 0, 0), -1)
            cv2.putText(img, label, (5, th + 5), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 255, 255), 1,
                        cv2.LINE_AA)
            tiles.append(img)
            real.append(pts)
        blank = np.zeros_like(tiles[0])
        while len(tiles) % columns:
            tiles.append(blank)
        rows = [np.hstack(tiles[i:i + columns]) for i in range(0, len(tiles), columns)]
        out = art / "sheet.jpg"
        write_atomic(out, jpeg_bytes(np.vstack(rows), 1920, 80))
        return {"path": str(out), "times_s": real, "columns": columns}

    return cached(p, "sheet", {"t": times, "c": columns, "w": tile_width}, compute)[0]


def camera_motion(path: str, start: float = 0.0, end: float | None = None) -> dict:
    """Estima pan/tilt/zoom/rotação pela transformação afim entre quadros."""
    p = safe_path(path)

    def compute(_art: Path) -> dict:
        samples, prev, prev_t = [], None, 0.0
        duration = get_metadata(str(p)).get("duration_s", 0.0)
        fps = 6.0 if (end or duration) - start <= 600 else 2.0
        for t, frame in iter_frames(p, 320, start, end, fps):
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            if prev is not None:
                label, info = "indeterminado", {}
                if np.abs(gray.astype(np.int16) - prev).mean() < 0.3:
                    label = "estática"
                else:
                    pts = cv2.goodFeaturesToTrack(prev, 120, 0.01, 8)
                    if pts is not None and len(pts) >= 8:
                        nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, gray, pts, None)
                        good = st.flatten() == 1
                        if good.sum() >= 8:
                            m, inl = cv2.estimateAffinePartial2D(pts[good], nxt[good])
                            if m is not None and inl.mean() > 0.55:
                                dx, dy = float(m[0, 2]), float(m[1, 2])
                                zoom = float(np.hypot(m[0, 0], m[1, 0]))
                                rot = float(np.degrees(np.arctan2(m[1, 0], m[0, 0])))
                                c = np.array([gray.shape[1] / 2, gray.shape[0] / 2, 1.0])
                                dx, dy = (m @ c - c[:2]).tolist()
                                info = {"dx": round(dx, 2), "dy": round(dy, 2),
                                        "zoom": round(zoom, 4), "rot": round(rot, 2)}
                                if abs(zoom - 1) > 0.006:
                                    label = "zoom_in" if zoom > 1 else "zoom_out"
                                elif abs(rot) > 0.6:
                                    label = "rotação"
                                elif max(abs(dx), abs(dy)) > 1.0:
                                    # conteúdo indo para a esquerda = câmera para a direita
                                    label = ("pan_direita" if dx < 0 else "pan_esquerda") \
                                        if abs(dx) >= abs(dy) else ("tilt_baixo" if dy < 0 else "tilt_cima")
                                else:
                                    label = "estática"
                            elif m is not None:
                                label = "movimento_de_objetos_ou_tremor"
                samples.append((prev_t, t, label, info))
            prev, prev_t = gray, t
        segments: list[dict] = []
        for a, b, label, info in samples:
            if segments and segments[-1]["motion"] == label:
                segments[-1]["end"] = round(b, 3)
                segments[-1]["n"] += 1
            else:
                segments.append({"start": round(a, 3), "end": round(b, 3), "motion": label, "n": 1})
        jitter = [np.hypot(i["dx"], i["dy"]) for *_, i in samples if i]
        shake = float(np.std(np.diff(jitter))) if len(jitter) > 3 else 0.0
        return {"segments": [{k: v for k, v in s.items() if k != "n"} for s in segments
                             if s["n"] > 1 or s["motion"] == "estática"],
                "shake_index": round(shake, 2),
                "stability": "estável" if shake < 1.0 else "com tremor" if shake < 3 else "instável",
                "note": "Estimativa por fluxo óptico; cortes e objetos grandes podem confundir."}

    return cached(p, "camera", {"s": start, "e": end}, compute)[0]


def compare_frames(path_a: str, time_a: float, path_b: str, time_b: float) -> dict:
    a, ta = load_frame(path_a, time_a, 640)
    b, tb = load_frame(path_b, time_b, 640)
    b2 = cv2.resize(b, (a.shape[1], a.shape[0]), interpolation=cv2.INTER_AREA)
    ga, gb = (cv2.cvtColor(x, cv2.COLOR_BGR2GRAY).astype(np.float64) for x in (a, b2))
    mse = float(((ga - gb) ** 2).mean())
    blur = lambda x: cv2.GaussianBlur(x, (11, 11), 1.5)
    mu_a, mu_b = blur(ga), blur(gb)
    va, vb, cov = blur(ga * ga) - mu_a**2, blur(gb * gb) - mu_b**2, blur(ga * gb) - mu_a * mu_b
    c1, c2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    ssim = float((((2 * mu_a * mu_b + c1) * (2 * cov + c2)) /
                  ((mu_a**2 + mu_b**2 + c1) * (va + vb + c2))).mean())
    dist = hamming(_phash(np.uint8(ga)), _phash(np.uint8(gb)))
    return {"time_a_s": ta, "time_b_s": tb, "ssim": round(ssim, 4),
            "psnr_db": None if mse == 0 else round(10 * np.log10(255**2 / mse), 2),
            "phash_distance": int(dist),
            "verdict": "praticamente idênticos" if ssim > 0.97 else
                       "muito semelhantes" if ssim > 0.85 or dist <= 8 else "diferentes"}
