"""Análises editoriais para redes sociais e comparação de vários arquivos."""

from __future__ import annotations

import re

import numpy as np

from . import analyze as az
from . import video, vision
from .core import OmniError, content_id, current_job, safe_path
from .media import audio_samples, get_metadata, load_frame
from .ocr import tags_for

DISCLAIMER = "Avaliação heurística (hipótese editorial); não prevê retenção, alcance ou viralização."
# margens aproximadas cobertas pela interface em 9:16 (fração da altura/largura)
SAFE = {"top": 0.12, "bottom": 0.20, "right": 0.14}


def _data(path: str) -> dict:
    return az.analyze(path, "standard")


def analyze_hook(path: str, seconds: float = 3.0) -> dict:
    d = _data(path)
    ev = [e for e in d["events"] if e["t"] < seconds]
    speech = [e for e in ev if e["type"] == "fala"]
    texts = [e for e in ev if e["type"] == "texto"]
    cuts = [e for e in ev if e["type"] == "corte"]
    silence = [e for e in ev if e["type"] in ("silencio", "tela_preta") and e["t"] < 0.3]
    signals = {"fala_nos_primeiros_segundos": bool(speech), "texto_na_tela": bool(texts),
               "cortes": len(cuts), "comeca_com_silencio_ou_preto": bool(silence),
               "movimento": next((e["text"] for e in ev if e["type"] == "cena"), None)}
    score = 40 + 20 * bool(speech) + 20 * bool(texts) + 10 * min(2, len(cuts)) - 25 * bool(silence)
    return {"window_s": seconds, "signals": signals, "heuristic_score_0_100": int(np.clip(score, 0, 100)),
            "opening_speech": " ".join(e["text"] for e in speech),
            "opening_text": [e["text"] for e in texts], "note": DISCLAIMER}


def analyze_pacing(path: str) -> dict:
    d = _data(path)
    sc = d["results"].get("scenes")
    if not sc:
        raise OmniError("Sem trilha de vídeo para analisar ritmo.")
    lengths = [s["duration"] for s in sc["scenes"]]
    words = sum(len(s["text"].split()) for s in (d["results"].get("transcript") or {}).get("segments", []))
    duration = d["results"]["metadata"].get("duration_s", 0.0)
    dead = [e for e in d["events"] if e["type"] in ("silencio", "imagem_parada") and e["end"] - e["t"] >= 1.5]
    return {"cuts_per_minute": sc["cuts_per_minute"], "average_shot_s": round(float(np.mean(lengths)), 2),
            "longest_shot_s": round(max(lengths), 2), "words_per_minute": round(words * 60 / max(duration, 1)),
            "possible_dead_time": [{"start": e["t"], "end": e["end"], "type": e["type"]} for e in dead[:12]],
            "note": DISCLAIMER}


def analyze_cta(path: str) -> dict:
    d = _data(path)
    found = [{"source": e["type"], "start": e["t"], "end": e["end"], "text": e["text"]}
             for e in d["events"] if e["type"] in ("texto", "fala")
             and "chamada_para_acao" in tags_for(e["text"])]
    duration = d["results"]["metadata"].get("duration_s", 0.0)
    return {"found": found, "has_cta": bool(found),
            "cta_in_final_third": any(f["start"] >= duration * 2 / 3 for f in found),
            "note": "Detecção por palavras-chave em fala e texto; revise o contexto. " + DISCLAIMER}


def analyze_caption_readability(path: str) -> dict:
    d = _data(path)
    v = d["results"]["metadata"].get("video") or {}
    vertical = v.get("height", 0) > v.get("width", 1)
    items = []
    for e in (e for e in d["events"] if e["type"] == "texto"):
        x, y, w, h = e["bbox"]
        shown = e["end"] - e["t"] + 1.0
        problems = []
        if h < (0.022 if vertical else 0.035):
            problems.append("texto pequeno para celular")
        if len(e["text"]) / shown > 20:
            problems.append("pode passar rápido demais")
        if vertical and (y < SAFE["top"] or y + h > 1 - SAFE["bottom"] or x + w > 1 - SAFE["right"]):
            problems.append("em área que a interface do app pode cobrir")
        items.append({"text": e["text"], "start": e["t"], "height_pct": round(h * 100, 1),
                      "problems": problems})
    bad = [i for i in items if i["problems"]]
    return {"texts": len(items), "with_problems": len(bad), "problems": bad[:25],
            "safe_area_assumed": SAFE, "note": "Margens são aproximações para Reels/TikTok/Shorts."}


def analyze_social_format(path: str) -> dict:
    d = _data(path)
    m = d["results"]["metadata"]
    v = m.get("video") or {}
    if not v:
        raise OmniError("Sem trilha de vídeo.")
    ratio = v["width"] / v["height"]
    duration = m.get("duration_s", 0.0)
    lufs = (d["results"].get("audio") or {}).get("loudness_full_file", {}).get("integrated_lufs")
    platforms = {}
    for name, target, max_s in (("instagram_reels", 9 / 16, 180), ("instagram_stories", 9 / 16, 60),
                                ("tiktok", 9 / 16, 600), ("youtube_shorts", 9 / 16, 180),
                                ("youtube", 16 / 9, 43200), ("facebook_feed", 4 / 5, 14400),
                                ("whatsapp_status", 9 / 16, 90)):
        issues = []
        if abs(ratio - target) > 0.03:
            issues.append(f"proporção {v.get('aspect_ratio')} fora do ideal")
        if duration > max_s:
            issues.append(f"duração acima de {max_s}s")
        if min(v["width"], v["height"]) < 720:
            issues.append("resolução abaixo de 720p")
        if v.get("codec") not in ("h264", "hevc", "vp9", "av1"):
            issues.append(f"codec {v.get('codec')} pode exigir conversão")
        platforms[name] = issues or ["ok"]
    return {"loudness_lufs": lufs, "platforms": platforms,
            "note": "Limites das plataformas mudam; confirme antes de publicar."}


def suggest_clips(path: str, target_s: float = 30.0, count: int = 3) -> dict:
    d = _data(path)
    duration = d["results"]["metadata"].get("duration_s", 0.0)
    speech = [e for e in d["events"] if e["type"] == "fala"]
    starts = [e["t"] for e in speech] or [e["t"] for e in d["events"] if e["type"] == "cena"] or [0.0]
    candidates = []
    for s in starts:
        limit = min(duration, s + target_s)
        inside = [e for e in speech if e["t"] >= s - 0.05 and e["end"] <= limit + 0.5]
        end = inside[-1]["end"] if inside else limit
        if end - s < min(5.0, duration):
            continue
        words = sum(len(e["text"].split()) for e in inside)
        cuts = sum(s <= e["t"] <= end for e in d["events"] if e["type"] == "corte")
        hooky = bool(inside and re.search(r"\?|!|\d|você|como|por que|nunca|segredo", inside[0]["text"], re.I))
        score = words / max(end - s, 1) * 10 + cuts / max(end - s, 1) * 15 + 10 * hooky
        candidates.append({"start": round(s, 2), "end": round(end, 2), "score": round(score, 1),
                           "opening": inside[0]["text"] if inside else None})
    chosen: list[dict] = []
    for c in sorted(candidates, key=lambda c: -c["score"]):
        if all(c["end"] <= o["start"] or c["start"] >= o["end"] for o in chosen):
            chosen.append(c)
        if len(chosen) == count:
            break
    return {"clips": sorted(chosen, key=lambda c: c["start"]), "target_s": target_s, "note": DISCLAIMER}


def suggest_thumbnail(path: str, count: int = 3) -> dict:
    p = safe_path(path)
    meta = get_metadata(str(p))
    if meta["type"] != "video":
        raise OmniError("Capa só pode ser sugerida para vídeo.")
    duration = meta.get("duration_s", 0.0)
    scenes = video.detect_scenes(str(p))["scenes"]
    times = sorted({s["key_time"] for s in scenes} | set(video.sample_times(str(p), 8)))[:24]
    scored = []
    for t in times:
        current_job.get().check()
        img, pts = load_frame(str(p), t, 640)
        q = vision.measure_image(img)
        score = min(q["sharpness_laplacian"], 600) / 10 + q["contrast"] / 2 + q["saturation"] / 6 \
            - abs(q["brightness"] - 125) / 3
        try:
            people = [o for o in vision.detect_in_image(img) if o["label"] == "pessoa"]
        except OmniError:
            people = []
        score += 15 * bool(people)
        scored.append({"time_s": pts, "score": round(score, 1), "has_person": bool(people)})
    best: list[dict] = []
    for c in sorted(scored, key=lambda c: -c["score"]):
        if all(abs(c["time_s"] - b["time_s"]) > max(1.0, duration / 20) for b in best):
            best.append(c)
        if len(best) == count:
            break
    return {"candidates": best, "note": "Ranking técnico (nitidez, luz, cor, pessoa); escolha final é visual."}


def analyze_reel(path: str) -> dict:
    d = _data(path)
    return {"analysis_id": d["analysis_id"], "hook": analyze_hook(path), "pacing": analyze_pacing(path),
            "cta": analyze_cta(path), "captions": analyze_caption_readability(path),
            "format": analyze_social_format(path), "note": DISCLAIMER}


# ------------------------------------------------------------------------ vários arquivos
def _envelope(path: str) -> np.ndarray | None:
    try:
        y = audio_samples(safe_path(path), 8000, 1, 0.0, 600.0)
    except OmniError:
        return None
    n = len(y) // 800
    if n < 20:
        return None
    env = np.sqrt((y[: n * 800].reshape(n, 800) ** 2).mean(axis=1))
    env = env - env.mean()
    norm = np.linalg.norm(env)
    return env / norm if norm > 1e-6 else None


def _audio_match(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    """Maior correlação do envelope (10 Hz) e deslocamento em segundos de b dentro de a."""
    if len(b) > len(a):
        score, lag = _audio_match(b, a)
        return score, -lag
    best = (0.0, 0)
    bn = b - b.mean()
    bn /= np.linalg.norm(bn) + 1e-9
    for lag in range(len(a) - len(b) + 1):
        seg = a[lag: lag + len(b)]
        seg = seg - seg.mean()
        score = float(seg @ bn / (np.linalg.norm(seg) + 1e-9))
        if score > best[0]:
            best = (score, lag)
    return best[0], best[1] / 10


def compare_videos(paths: list[str]) -> dict:
    """Compara vídeos, áudios e imagens (duplicatas, trechos comuns, qualidade e assunto)."""
    if not 2 <= len(paths) <= 10:
        raise OmniError("Envie de 2 a 10 arquivos.")
    files = []
    for path in paths:
        current_job.get().check()
        p = safe_path(path)
        d = az.analyze(str(p), "standard" if p.suffix.lower() not in (".srt", ".vtt", ".ass") else "quick")
        res = d["results"]
        meta = res["metadata"]
        v = meta.get("video") or {}
        text = " ".join(e["text"] for e in d["events"] if e["type"] in ("fala", "texto"))
        files.append({"path": str(p), "id": content_id(p), "analysis_id": d["analysis_id"],
                      "type": meta["type"], "duration_s": meta.get("duration_s"),
                      "resolution": f"{v.get('width')}x{v.get('height')}" if v else None,
                      "lufs": (res.get("audio") or {}).get("loudness_full_file", {}).get("integrated_lufs"),
                      "sharpness": (res.get("quality") or {}).get("average", {}).get("sharpness_laplacian"),
                      "_words": {w for w in re.findall(r"\w{4,}", text.lower())},
                      "_scenes": (res.get("scenes") or {}).get("scenes", []),
                      "_env": _envelope(str(p)) if meta["audio_tracks"] else None})
    pairs = []
    for i, a in enumerate(files):
        for b in files[i + 1:]:
            pair: dict = {"a": i, "b": files.index(b), "identical_file": a["id"] == b["id"]}
            shared = [{"a_s": x["start"], "b_s": y["start"]} for x in a["_scenes"] for y in b["_scenes"]
                      if video.hamming(x["hash"], y["hash"]) <= 8]
            if a["_scenes"] and b["_scenes"]:
                pair["similar_shots"] = shared[:10]
            if a["_env"] is not None and b["_env"] is not None:
                score, offset = _audio_match(a["_env"], b["_env"])
                pair["audio_similarity"] = round(score, 2)
                if score > 0.85:
                    pair["audio_offset_b_in_a_s"] = offset
            if a["_words"] and b["_words"]:
                pair["topic_overlap"] = round(len(a["_words"] & b["_words"]) /
                                              len(a["_words"] | b["_words"]), 2)
            if a["lufs"] is not None and b["lufs"] is not None:
                pair["loudness_diff_lu"] = round(a["lufs"] - b["lufs"], 1)
            pairs.append(pair)
    groups: list[list[int]] = [[i] for i in range(len(files))]
    for pr in pairs:
        if pr.get("topic_overlap", 0) >= 0.2 or pr["identical_file"] or pr.get("audio_similarity", 0) > 0.9:
            ga = next(g for g in groups if pr["a"] in g)
            gb = next(g for g in groups if pr["b"] in g)
            if ga is not gb:
                ga += gb
                groups.remove(gb)
    order = []
    seen: set[str] = set()
    for i, f in enumerate(files):
        if f["type"] == "video" and f["id"] not in seen:
            seen.add(f["id"])
            order.append((analyze_hook(f["path"])["heuristic_score_0_100"], i))
    for f in files:
        for k in [k for k in f if k.startswith("_")]:
            del f[k]
    return {"files": files, "pairs": pairs, "topic_groups": groups,
            "suggested_publish_order": [i for _s, i in sorted(order, key=lambda x: -x[0])],
            "note": "Índices referem-se à lista 'files'. " + DISCLAIMER}
