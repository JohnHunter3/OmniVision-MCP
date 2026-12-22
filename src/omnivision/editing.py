"""Engenharia reversa de edição a partir do vídeo renderizado.

Tudo aqui é estimativa sobre os pixels: os parâmetros originais do projeto não podem ser recuperados.
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from . import analyze as az
from . import video
from .core import OmniError, cached, safe_path
from .media import get_metadata, iter_frames

NOTE = ("Estimado a partir da imagem final. Não recupera os parâmetros do projeto original; "
        "confira com inspect_moment os itens de confiança baixa.")


def _scan(p: Path, duration: float) -> tuple[np.ndarray, np.ndarray]:
    """Vídeo inteiro em miniatura cinza (≈16 KB por quadro), até 10 min."""
    if duration > 600:
        raise OmniError("Análise de estilo limitada a 10 min por chamada; use start/end com um trecho menor.")
    fps = 15.0 if duration > 240 else None
    times, frames = [], []
    for t, f in iter_frames(p, 96, fps=fps):
        times.append(t)
        frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
    return np.array(times), np.array(frames, np.uint8)


def _blend(a: np.ndarray, b: np.ndarray, m: np.ndarray) -> tuple[float, float]:
    """Melhor alfa para m ≈ a + alfa·(b−a) e o resíduo relativo."""
    d = b - a
    e = float((d * d).sum()) + 1e-6
    alpha = float(((m - a) * d).sum()) / e
    return alpha, float(np.sqrt((((m - a) - alpha * d) ** 2).sum() / e))


def _same_shot(a: np.ndarray, b: np.ndarray) -> bool:
    """As pontas são o mesmo plano deslocado ou ampliado? Então é câmera, não transição."""
    try:
        score, _ = cv2.findTransformECC(a, b, np.eye(2, 3, dtype=np.float32), cv2.MOTION_AFFINE,
                                        (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 60, 1e-4), None, 5)
        return score > 0.8
    except cv2.error:
        return False


def consolidate(cuts: list[dict], gradual: list[dict], fades: list[dict], dt: float) -> tuple[list, list, list]:
    """Une os vários sinais de uma mesma transição: passagem pelo preto e whip/desfoque."""
    dips, used = [], set()
    for i, f in enumerate(fades):
        if f["type"] == "fade_out" and i + 1 < len(fades) and fades[i + 1]["type"] == "fade_in" \
                and fades[i + 1]["start"] - f["end"] < 1.0:
            dips.append({"type": "passagem_pelo_preto", "start": f["start"], "end": fades[i + 1]["end"], "confidence": 0.85})
            used |= {i, i + 1}
    fades = dips + [f for i, f in enumerate(fades) if i not in used]
    for f in fades:  # o que acontece dentro de um fade é o próprio fade
        inside = lambda a, b, f=f: a <= f["end"] + 2 * dt and b >= f["start"] - 2 * dt
        cuts = [c for c in cuts if not inside(c["time"], c["time"])]
        gradual = [g for g in gradual if not inside(g["start"], g["end"])]
    out, i = [], 0
    while i < len(cuts):
        c, nxt = cuts[i], cuts[i + 1] if i + 1 < len(cuts) else None
        if nxt and nxt["time"] - c["time"] < 0.6 and any(
                c["time"] - dt <= g["start"] and g["end"] <= nxt["time"] + dt for g in gradual):
            gradual = [g for g in gradual if not (c["time"] - dt <= g["start"] and g["end"] <= nxt["time"] + dt)]
            gradual.append({"type": "whip_ou_desfoque", "start": c["time"], "end": nxt["time"], "confidence": 0.55,
                            "duration": round(nxt["time"] - c["time"], 3)})
            i += 2
            continue
        out.append(c)
        i += 1
    return out, sorted(gradual, key=lambda g: g["start"]), sorted(fades, key=lambda f: f["start"])


def gradual_transitions(times: np.ndarray, frames: np.ndarray, cuts: list[float]) -> list[dict]:
    """Dissoluções e wipes: o quadro do meio é mistura (ou mosaico) das duas pontas."""
    n = len(times)
    if n < 8:
        return []
    dt = float(np.median(np.diff(times)))
    small = np.stack([cv2.resize(f, (48, 48), interpolation=cv2.INTER_AREA) for f in frames]).astype(np.float32)
    found = []
    for seconds in (0.25, 0.4, 0.6, 0.9, 1.3):
        length = max(5, round(seconds / dt))
        for i in range(0, n - length, 2):
            a, b = small[i], small[i + length]
            if np.abs(a - b).mean() < 10 or a.mean() < 12 or b.mean() < 12:
                continue
            if any(times[i] - dt <= c <= times[i + length] + dt for c in cuts):
                continue
            mids = [small[i + round(length * q)] for q in (0.2, 0.35, 0.5, 0.65, 0.8)]
            fits = [_blend(a, b, m) for m in mids]
            alphas = [f[0] for f in fits]
            if not all(y - x > 0.05 for x, y in zip(alphas, alphas[1:])) or alphas[0] < 0.03 or alphas[-1] > 0.97:
                continue
            residual = float(np.mean([f[1] for f in fits]))
            straight = float(np.abs(np.array(alphas) - np.linspace(alphas[0], alphas[-1], 5)).mean())
            near_a = [np.abs(m - a) < 9 for m in mids]
            near_b = [np.abs(m - b) < 9 for m in mids]
            changed = np.abs(a - b) > 25
            pure = float(np.mean([(x | y)[changed].mean() for x, y in zip(near_a, near_b)])) if changed.any() else 0
            if pure > 0.85 and residual > 0.2:
                found.append(_wipe(near_b, changed, times, i, length, pure))
            elif residual < 0.30 and straight < 0.10 and not _same_shot(frames[i], frames[i + length]):
                found.append({"type": "dissolucao", "start": float(times[i]), "end": float(times[i + length]),
                              "confidence": round(min(0.95, 1 - residual * 1.5), 2), "_fit": residual + straight})
    out: list[dict] = []
    for f in sorted(found, key=lambda x: x["_fit"]):
        # a melhor janela vence; sobreposições são a mesma transição vista com outro comprimento
        if all(f["end"] <= o["start"] + dt or f["start"] >= o["end"] - dt for o in out):
            out.append(f)
    # une janelas encostadas do mesmo tipo (transição mais longa que a janela)
    merged: list[dict] = []
    for f in sorted(out, key=lambda x: x["start"]):
        if merged and f["type"] == merged[-1]["type"] and f["start"] - merged[-1]["end"] <= 2 * dt:
            merged[-1]["end"] = f["end"]
        else:
            merged.append(f)
    return [{**{k: v for k, v in f.items() if k != "_fit"}, "start": round(f["start"], 3), "end": round(f["end"], 3),
             "duration": round(f["end"] - f["start"], 3)} for f in merged]


def _wipe(near_b, changed, times, i, length, pure) -> dict:
    ys, xs = np.mgrid[0:48, 0:48]
    path = [(xs[m & changed].mean(), ys[m & changed].mean()) for m in near_b if (m & changed).sum() > 10]
    direction = "indeterminada"
    if len(path) >= 2:
        dx, dy = path[-1][0] - path[0][0], path[-1][1] - path[0][1]
        if max(abs(dx), abs(dy)) > 3:
            direction = (("direita" if dx > 0 else "esquerda") if abs(dx) > abs(dy) else ("baixo" if dy > 0 else "cima"))
    return {"type": "wipe_ou_mascara", "direction": direction, "start": float(times[i]),
            "end": float(times[i + length]), "confidence": round(min(0.9, pure), 2), "_fit": (1 - pure) + 0.1}


def _features(gray: np.ndarray):
    orb = cv2.ORB_create(600)
    return orb.detectAndCompute(gray, None)


def _classify_cut(p: Path, t: float, dt: float) -> dict:
    """Compara os quadros dos dois lados do corte: mesmo plano, reenquadramento ou plano novo."""
    before, after = [], []
    for ts, f in iter_frames(p, 360, max(0.0, t - 0.30), t + 0.30):
        (before if ts < t - dt * 0.5 else after).append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY))
    if not before or not after:
        return {"type": "corte_seco", "confidence": 0.5}
    a, b = before[-1], after[0]
    sharp = lambda x: float(cv2.Laplacian(x, cv2.CV_64F).var())
    flow = lambda s: max((float(np.abs(cv2.phaseCorrelate(np.float32(x), np.float32(y))[0]).max())
                          for x, y in zip(s, s[1:])), default=0.0)
    speed = max(flow(before[-4:]), flow(after[:4]))
    clear = max(sharp(before[0]), sharp(after[-1]), 1.0)
    if speed > a.shape[1] * 0.06 and min(sharp(a), sharp(b)) < clear * 0.35:
        return {"type": "whip_pan", "confidence": 0.6, "evidence": {"deslocamento_px_quadro": round(speed, 1)}}
    ka, da = _features(a)
    kb, db = _features(b)
    if da is not None and db is not None and len(ka) >= 12 and len(kb) >= 12:
        pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2)
        good = [m[0] for m in pairs if len(m) == 2 and m[0].distance < 0.75 * m[1].distance]
        if len(good) >= 10:
            m, inl = cv2.estimateAffinePartial2D(np.float32([ka[g.queryIdx].pt for g in good]),
                                                 np.float32([kb[g.trainIdx].pt for g in good]))
            count = int(inl.sum()) if inl is not None else 0
            zoom = float(np.hypot(m[0, 0], m[1, 0])) if m is not None else 0.0
            # fora dessa faixa o ajuste degenerou (textura repetida que colapsa num ponto), não é reenquadramento
            if 0.4 < zoom < 2.5 and count >= 10 and count / len(good) > 0.5:
                ev = {"escala": round(zoom, 3), "pontos_em_comum": count}
                conf = round(min(0.95, 0.5 + count / 100), 2)
                if abs(zoom - 1) > 0.05:
                    return {"type": "punch_zoom", "direction": "in" if zoom > 1 else "out", "confidence": conf, "evidence": ev}
                return {"type": "jump_cut", "confidence": conf, "evidence": ev}
    edges = lambda x: cv2.GaussianBlur(cv2.Canny(cv2.resize(x, (96, 96)), 60, 160).astype(np.float32), (9, 9), 0)
    ea, eb = edges(a).ravel(), edges(b).ravel()
    if ea.std() > 1 and eb.std() > 1:
        r = float(np.corrcoef(ea, eb)[0, 1])
        if r > 0.6:
            return {"type": "match_cut", "confidence": round(r * 0.7, 2), "evidence": {"semelhanca_de_formas": round(r, 2)}}
    return {"type": "corte_seco", "confidence": 0.85}


def _shot_motion(p: Path, scene: dict) -> dict:
    """Escala, deslocamento e tremor acumulados dentro de um plano."""
    fps, prev, rows = 12.0, None, []
    for t, f in iter_frames(p, 320, scene["start"] + 0.02, min(scene["end"] - 0.02, scene["start"] + 20), fps):
        g = cv2.cvtColor(f, cv2.COLOR_BGR2GRAY)
        if prev is not None:
            pts = cv2.goodFeaturesToTrack(prev, 150, 0.01, 7)
            if pts is not None and len(pts) >= 8:
                nxt, st, _ = cv2.calcOpticalFlowPyrLK(prev, g, pts, None)
                ok = st.flatten() == 1
                if ok.sum() >= 8:
                    m, inl = cv2.estimateAffinePartial2D(pts[ok], nxt[ok], ransacReprojThreshold=1.5)
                    if m is not None and inl.mean() > 0.5:
                        c = np.array([g.shape[1] / 2, g.shape[0] / 2, 1.0])
                        d = m @ c - c[:2]
                        rows.append((t, float(np.hypot(m[0, 0], m[1, 0])), d[0] / g.shape[1], d[1] / g.shape[0]))
        prev = g
    if len(rows) < 3:
        return {}
    r = np.array(rows)
    scale = float(np.prod(r[:, 1]))
    speed = np.hypot(r[:, 2], r[:, 3]) + np.abs(r[:, 1] - 1)
    out: dict = {"zoom_total": round(scale, 3), "pan_total": [round(float(r[:, 2].sum()), 3), round(float(r[:, 3].sum()), 3)]}
    grow = np.log(r[:, 1])
    if abs(scale - 1) > 0.03 and np.mean(np.sign(grow[np.abs(grow) > 2e-4]) == np.sign(scale - 1)) > 0.75:
        out["zoom"] = "zoom_in" if scale > 1 else "zoom_out"
    jitter = np.diff(r[:, 2:4], axis=0)
    drift = np.abs(r[:, 2:4].mean(axis=0)).max()
    if jitter.std() > 0.004 and jitter.std() > drift * 1.5:
        out["shake"] = round(float(jitter.std() * 100), 2)
    if len(speed) >= 8 and speed.mean() > 0.004:
        k = max(2, len(speed) // 4)
        a, b = float(speed[:k].mean()), float(speed[-k:].mean())
        if max(a, b) > 3 * max(min(a, b), 1e-4):
            out["speed_ramp"] = "acelera" if b > a else "desacelera"
    return out


def _panels(times: np.ndarray, frames: np.ndarray, scenes: list[dict]) -> list[dict]:
    """Tela dividida e picture-in-picture: bordas retas fixas com movimento independente ao redor."""
    out = []
    for s in scenes:
        idx = np.where((times >= s["start"]) & (times < s["end"]))[0]
        if len(idx) < 8:
            continue
        seq = frames[idx[:: max(1, len(idx) // 24)]].astype(np.float32)
        moving = np.abs(np.diff(seq, axis=0)).mean(axis=0)
        for axis, name in ((1, "vertical"), (0, "horizontal")):
            grad = np.abs(np.diff(seq, axis=2 if axis == 1 else 1))
            steady = np.percentile(grad, 20, axis=0)  # borda presente em quase todos os quadros
            line = (steady > 10).mean(axis=0 if axis == 1 else 1)
            mid = len(line)
            lo, hi = int(mid * 0.25), int(mid * 0.75)
            k = lo + int(np.argmax(line[lo:hi]))
            if line[k] > 0.6:
                a, b = (moving[:, :k], moving[:, k + 1:]) if axis == 1 else (moving[:k], moving[k + 1:])
                if a.mean() > 0.5 and b.mean() > 0.5:
                    out.append({"type": "tela_dividida", "orientation": name, "position": round(k / mid, 2),
                                "start": s["start"], "end": s["end"], "confidence": round(float(line[k]) * 0.7, 2)})
    return out


def analyze_editing_style(path: str) -> dict:
    """Cortes (seco, jump, punch zoom, whip, match), dissoluções, wipes, zoom, ritmo e sincronia."""
    p = safe_path(path)
    meta = get_metadata(str(p))
    if meta["type"] != "video":
        raise OmniError("A análise de estilo precisa de um vídeo.")

    def compute(_a: Path) -> dict:
        d = video.detect_scenes(str(p))
        times, frames = _scan(p, meta["duration_s"])
        dt = float(np.median(np.diff(times))) if len(times) > 1 else 0.04
        cut_times = [c["time"] for c in d["cuts"]]
        gradual = gradual_transitions(times, frames, cut_times)
        # um corte detectado no meio de uma transição gradual é a própria transição
        cuts = [{"time": t, **_classify_cut(p, t, dt)} for t in cut_times[:200]]
        fades = [t for t in d["transitions"] if t["type"].startswith("fade")]
        cuts, gradual, fades = consolidate(cuts, gradual, fades, dt)
        bounds = sorted({round(v, 3) for v in [0.0, meta["duration_s"], *[c["time"] for c in cuts],
                                               *[(g["start"] + g["end"]) / 2 for g in gradual + [
                                                   f for f in fades if f["type"] == "passagem_pelo_preto"]]]})
        shots = []
        for a, b in zip(bounds, bounds[1:]):
            if b - a >= 0.15:
                s = {"start": a, "end": b, "duration": round(b - a, 3)}
                shots.append(s | (_shot_motion(p, s) if b - a > 0.5 and len(shots) < 80 else {}))
        lengths = np.array([s["duration"] for s in shots]) if shots else np.array([meta["duration_s"]])
        kinds: dict[str, int] = {}
        for x in [*cuts, *gradual, *fades]:
            kinds[x["type"]] = kinds.get(x["type"], 0) + 1
        zooms = [s["zoom_total"] for s in shots if s.get("zoom") == "zoom_in"]
        series = d["motion_series"]
        third = max(1, len(series) // 3)
        res = {
            "pacing": {"shots": len(shots), "cuts_per_minute": round((len(bounds) - 2) * 60 / max(1, meta["duration_s"]), 1),
                       "shot_median_s": round(float(np.median(lengths)), 2), "shot_mean_s": round(float(lengths.mean()), 2),
                       "shot_min_s": round(float(lengths.min()), 2), "shot_max_s": round(float(lengths.max()), 2),
                       "motion_by_third": [round(float(np.mean([v for _, v in series[i:i + third]] or [0])), 2)
                                           for i in (0, third, 2 * third)]},
            "techniques": kinds, "cuts": cuts, "gradual": gradual, "fades": fades,
            "zoom": {"shots_with_zoom": len(zooms), "ratio": round(len(zooms) / max(1, len(shots)), 2),
                     "typical_amount": round(float(np.median(zooms)) - 1, 3) if zooms else 0.0},
            "handheld_shots": sum("shake" in s for s in shots), "speed_ramps": [
                {"start": s["start"], "end": s["end"], "type": s["speed_ramp"], "confidence": 0.35}
                for s in shots if "speed_ramp" in s],
            "freeze_frames": [f for f in d["frozen"] if f["end"] - f["start"] < 5],
            "panels": _panels(times, frames, shots), "shots": shots, "note": NOTE}
        return res

    res, _ = cached(p, "editing", {}, compute)
    if meta["audio_tracks"]:
        try:
            from .audio import loudness
            from .music import analyze_music
            if (loudness(str(p)).get("integrated_lufs") or -99) < -55:
                raise OmniError("áudio em silêncio")
            beats = analyze_music(str(p)).get("beats_s", [])
            res["music_sync"] = az.cuts_on_beats([{"time": c["time"]} for c in res["cuts"]], beats)
        except OmniError as exc:
            res["music_sync"] = {"available": False, "reason": str(exc)}
    return res


def editing_summary(path: str) -> dict:
    """Versão compacta para o cliente: sem a lista completa de planos."""
    r = analyze_editing_style(path)
    r["cuts"] = [{k: c[k] for k in ("time", "type", "confidence")} for c in r["cuts"][:40]]
    r["shots"] = [s for s in r["shots"] if len(s) > 5 or s.get("zoom")][:20]
    return r
