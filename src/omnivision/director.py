"""Diretor criativo: do pedido à timeline editável.

As regras aqui são determinísticas: estruturam, cortam, enquadram e aplicam preferências. O texto criativo
final (frases, argumento) vem do cliente de IA ou do usuário, nos campos `points` e `script`.
"""

from __future__ import annotations

import copy
import re
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import projects
from .core import IMAGE_EXT, OmniError, digest, report, safe_path
from .media import get_metadata, load_frame
from .memory import fold, get_profile, pref
from .timeline import FORMATS, duration, layout, summary, to_timeline_time, validate

GOALS = {"vender": r"vend|venda|oferta|promo|desconto|compr", "captar contatos": r"lead|contato|whats|direct|simul|cadastr",
         "educar": r"ensin|explic|tutorial|dica|aula|aprend|educa", "engajar": r"engaj|viral|coment|compartilh|divert|humor",
         "institucional": r"institucional|marca|empresa|apresenta"}
TONES = {"energético": r"energ|animad|dinamic|rapid|agressiv", "elegante": r"elegan|premium|luxo|sofistic|minimal",
         "emocional": r"emoc|inspira|histor|sentim", "sério": r"seri|profission|corporativ|credibil",
         "divertido": r"divert|engrac|humor|leve"}
SHOT_LENGTH = {"fast": 1.4, "medium": 2.4, "slow": 4.0}
FILLERS = {"hum", "ahn", "ahm", "hã", "ãh", "ããh", "éé", "ééé", "uhm", "hmm", "ãã", "eh"}


# ------------------------------------------------------------------------------- briefing
def create_brief(request: str, project: str = "", domain: str = "", **fields) -> dict:
    """Interpreta um pedido em linguagem natural e completa com as preferências. Campos podem ser informados
    diretamente (format, duration_s, goal, audience, tone, cta, points, music, palette)."""
    if len(request.strip()) < 3:
        raise OmniError("Descreva o pedido.")
    allowed = {"format", "duration_s", "goal", "audience", "tone", "cta", "points", "music", "palette", "title"}
    if extra := set(fields) - allowed:
        raise OmniError(f"Campos desconhecidos no briefing: {', '.join(sorted(extra))}. Use: {', '.join(sorted(allowed))}")
    text, profile = fold(request), get_profile(project, domain)
    fmt = next((k for k in FORMATS if re.search(rf"\b{k[:5]}", text)), "")
    if not fmt:
        fmt = "youtube" if re.search(r"horizontal|16.?9|paisagem", text) else "reels"
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(s\b|seg|min)", text)
    seconds = float(m.group(1).replace(",", ".")) * (60 if m.group(2) == "min" else 1) if m else None
    find = lambda table: next((k for k, rx in table.items() if re.search(rx, text)), "")
    aud = re.search(r"(?:p[uú]blico(?:-alvo)?|para)\s*:?\s+((?:jovens|empres|cliente|famil|mulher|homen|investid|profission|adult|estud)[^.,;\n]*)",
                    request, re.I)
    brief = {"request": request.strip(), "title": "", "format": fmt, "duration_s": seconds or pref(profile, "duration.target_s", 30.0),
             "goal": find(GOALS), "tone": find(TONES), "audience": aud.group(1).strip() if aud else "", "cta": "", "points": [],
             "music": pref(profile, "music.genre", ""), "palette": pref(profile, "color.palette", [])}
    brief |= {k: v for k, v in fields.items() if v not in (None, "")}
    if brief["format"] not in FORMATS:
        raise OmniError(f"format deve ser um de: {', '.join(FORMATS)}")
    brief["duration_s"] = float(np.clip(float(brief["duration_s"]), 3, 3600))
    brief["title"] = brief["title"] or " ".join(request.split()[:7])
    brief["resolution"] = list(FORMATS[brief["format"]])
    missing = [k for k in ("goal", "audience", "cta", "points") if not brief[k]]
    used = {k: v["value"] for k, v in profile["preferences"].items()}
    return {"brief": brief, "missing": missing, "preferences_applied": used,
            "next": "Complete `points` (ideias em ordem) e `cta`, depois chame generate_script."}


SECTIONS = {
    "curto": [("gancho", .12, "Pergunta, número ou contraste que prende em até 3 s"),
              ("contexto", .18, "Por que isso importa para o público"),
              ("desenvolvimento", .52, "Um ponto por bloco, do mais forte ao mais simples"),
              ("chamada", .18, "Uma única ação, clara e verificável")],
    "longo": [("gancho", .05, "Promessa do vídeo em até 10 s"), ("introdução", .10, "Quem fala e o que será visto"),
              ("desenvolvimento", .65, "Pontos em ordem lógica, com exemplo"), ("resumo", .12, "Reforço das ideias"),
              ("chamada", .08, "Próximo passo")]}


def generate_script(brief: dict, points: list[str] | None = None) -> dict:
    """Roteiro por blocos com tempo, objetivo e limite de palavras. Usa os `points`; o que falta fica marcado."""
    points = [str(p).strip() for p in points or brief.get("points") or [] if str(p).strip()]
    total = float(brief.get("duration_s", 30))
    blocks, t = [], 0.0
    for name, share, guide in SECTIONS["curto" if total <= 90 else "longo"]:
        length = total * share
        closing = [brief["cta"]] if brief.get("cta") else points[-1:] if len(points) > 2 else []
        body = points[1:-1] if closing and not brief.get("cta") else points[1:]
        lines = {"gancho": points[:1], "contexto": body[:1] if len(body) > 2 else [], "introdução": [],
                 "desenvolvimento": body[1:] if len(body) > 2 else body, "resumo": [],
                 "chamada": closing}[name]
        for i, line in enumerate(lines or [""]):
            d = length / max(1, len(lines))
            words = round(d * 2.5)
            blocks.append({"section": name, "start": round(t, 1), "end": round(t + d, 1), "text": line, "guide": guide,
                           "max_words": words, "status": "a escrever" if not line else
                           "longo demais" if len(line.split()) > words * 1.15 else "ok"})
            t += d
    return {"title": brief.get("title", ""), "duration_s": total, "blocks": blocks,
            "pending": sum(b["status"] != "ok" for b in blocks), "pace": "150 palavras por minuto"}


FRAMING = ["plano médio", "close", "detalhe", "plano aberto"]
MOVES = ["câmera fixa", "aproximação lenta", "movimento lateral suave", "câmera na mão estabilizada"]


def generate_storyboard(script: dict, style: dict | None = None) -> dict:
    """Quadros com enquadramento, movimento e texto por bloco, alternando para não repetir."""
    target = (style or {}).get("pacing", {}).get("shot_median_s") or 2.8
    shots, k = [], 0
    for b in script["blocks"]:
        n = max(1, round((b["end"] - b["start"]) / max(1.0, target)))
        for i in range(n):
            a = b["start"] + (b["end"] - b["start"]) * i / n
            frame = "close" if b["section"] == "gancho" and not i else FRAMING[k % 4]
            shots.append({"shot": len(shots) + 1, "section": b["section"], "start": round(a, 1),
                          "end": round(b["start"] + (b["end"] - b["start"]) * (i + 1) / n, 1), "framing": frame,
                          "movement": MOVES[(k // 2) % 4], "text": b["text"] if not i else "",
                          "visual": "" if i else b["guide"]})
            k += 1
    return {"title": script["title"], "shots": shots, "note": "`visual` é a intenção; descreva a imagem de cada quadro."}


def production_plan(brief: dict, script: dict | None = None, storyboard: dict | None = None) -> dict:
    """Pré-produção: equipe mínima, câmera, luz, arte, música, edição, recursos, cronograma e checklist."""
    script = script or generate_script(brief)
    storyboard = storyboard or generate_storyboard(script)
    shots, w, h = storyboard["shots"], *brief.get("resolution", (1080, 1920))
    setups: dict[str, list[int]] = {}
    for s in shots:
        setups.setdefault(s["framing"], []).append(s["shot"])
    tone = brief.get("tone") or "sério"
    light = {"elegante": "luz lateral suave com contraste e fundo escuro", "energético": "luz frontal ampla e cor de fundo viva",
             "emocional": "luz quente de janela, contraste baixo", "divertido": "luz difusa clara, cores saturadas"}.get(
        tone, "luz principal a 45°, preenchimento suave e recorte no fundo")
    minutes = len(shots) * 6 + 40
    return {"concept": {"title": brief.get("title"), "goal": brief.get("goal") or "a definir", "tone": tone,
                        "audience": brief.get("audience") or "a definir"},
            "shot_list": [{"setup": f, "shots": n} for f, n in setups.items()],
            "camera": {"resolution": f"{w}x{h}", "fps": 30, "shutter": "1/60", "note": "Gravar em 4K permite reenquadrar sem perda."},
            "lighting": light, "art": {"palette": brief.get("palette") or [], "wardrobe": "cores lisas, sem listras finas"},
            "music": {"genre": brief.get("music") or "a definir", "role": "apoio, 10 dB abaixo da voz"},
            "edit": {"shots": len(shots), "average_shot_s": round(brief["duration_s"] / max(1, len(shots)), 1), "captions": True},
            "resources": ["câmera ou celular", "microfone de lapela", "tripé", "luz principal", "cartão com espaço livre"],
            "schedule_min": {"montagem": 40, "gravação": len(shots) * 6, "edição": round(brief["duration_s"] * 4), "total_set": minutes},
            "checklist": ["Bateria e cartão conferidos", "Som testado com fone", "Balanço de branco travado", "Foco travado no rosto",
                          "3 s de folga antes e depois de cada fala", "Uma tomada extra do gancho e da chamada",
                          "Texto dentro da área segura do aplicativo"]}


# ------------------------------------------------------------------------- corte inteligente
def _words(path: str, language: str | None) -> list[dict]:
    from .captions import words_from
    try:
        return words_from(path, language)
    except OmniError:
        return []


def _audible(path: str, spans: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Encolhe cada trecho até onde há som: os tempos do transcritor incluem silêncio nas pontas."""
    from .media import audio_samples
    if not spans:
        return []
    sr, hop = 16000, 320
    y = audio_samples(Path(path), sr)
    rms = np.sqrt((y[:len(y) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1))
    loud, out = rms > max(np.percentile(rms, 95) * 0.06, 1e-4), []
    for a, b in spans:
        i = np.where(loud[int(a * sr / hop):int(b * sr / hop) + 1])[0]
        if len(i) >= 3:
            base = int(a * sr / hop)
            out.append(((base + i[0]) * hop / sr, (base + i[-1] + 1) * hop / sr))
    return out


def talk_ranges(path: str, max_pause: float = 0.45, pad: float = 0.09, language: str | None = None,
                drop_repeats: bool = True) -> dict:
    """Trechos de fala a manter: sem pausas longas, hesitações nem tomadas repetidas (fica a última)."""
    from .audio import detect_speech
    p = str(safe_path(path))
    total = get_metadata(p)["duration_s"]
    segs = [(s["start"], s["end"]) for s in detect_speech(p)["segments"]]
    words, removed = _words(p, language), []
    # o detector de voz perde palavras curtas isoladas ("Olá!"): o que foi transcrito também conta como fala
    lost = [(w["start"], w["end"]) for w in words if not any(a <= (w["start"] + w["end"]) / 2 <= b for a, b in segs)]
    segs = sorted(segs + _audible(p, lost))
    if drop_repeats and words:
        sentences, cur = [], []
        for w in words:
            cur.append(w)
            if re.search(r"[.!?…]$", w["w"]):
                sentences.append(cur)
                cur = []
        if cur:
            sentences.append(cur)
        text = lambda s: re.sub(r"\W+", " ", fold(" ".join(w["w"] for w in s))).strip()
        for a, b in zip(sentences, sentences[1:]):
            x, y = text(a), text(b)
            if len(x.split()) >= 3 and (SequenceMatcher(None, x, y).ratio() > 0.82 or (len(x.split()) >= 4 and y.startswith(x))):
                removed.append({"start": a[0]["start"], "end": b[0]["start"], "reason": "tomada repetida", "text": " ".join(w["w"] for w in a)})
    for w in words:
        if fold(w["w"]).strip(".,!?… ") in {fold(f) for f in FILLERS}:
            removed.append({"start": w["start"], "end": w["end"], "reason": "hesitação", "text": w["w"]})
    keep: list[list[float]] = []
    for a, b in segs:
        a, b = max(0.0, a - pad), min(total, b + pad)
        if keep and a - keep[-1][1] < max(0.02, max_pause - 2 * pad):
            keep[-1][1] = max(b, keep[-1][1])
        else:
            keep.append([a, b])
    for r in removed:
        out = []
        for a, b in keep:
            if r["end"] <= a or r["start"] >= b:
                out.append([a, b])
                continue
            if r["start"] - a > 0.25:
                out.append([a, r["start"]])
            if b - r["end"] > 0.25:
                out.append([max(a, r["end"] - 0.02), b])
        keep = out
    kept = sum(b - a for a, b in keep)
    return {"ranges": [[round(a, 3), round(b, 3)] for a, b in keep], "duration_s": total, "kept_s": round(kept, 2),
            "removed_s": round(total - kept, 2), "removed": removed, "words": words}


def subject_focus(path: str, start: float, end: float, w: int, h: int) -> dict:
    """Posição do corte que mantém o rosto (ou o assunto principal) dentro do quadro de destino."""
    from .semantics import faces_in, subject_mask
    meta = get_metadata(path)
    v = meta["video"]
    k = max(w / v["width"], h / v["height"])
    rw, rh = w / (v["width"] * k), h / (v["height"] * k)  # parte visível em cada eixo
    if rw > 0.97 and rh > 0.97:
        return {"focus": [0.5, 0.5], "found": "sem corte"}
    times = [0.0] if meta["type"] == "image" else [start + (end - start) * q for q in (0.2, 0.5, 0.8)]
    pts, found = [], "centro"
    for t in times:
        img, _ = load_frame(path, t, 640)
        try:
            if faces := faces_in(img):
                x, y, bw, bh = faces[0]["bbox"]
                pts.append((x + bw / 2, y + bh / 2 + 0.12 * rh, 3))
                found = "rosto"
                continue
        except OmniError:
            pass
        if found != "rosto":
            try:
                m = subject_mask(img)
                if (m > 0.5).mean() > 0.01:
                    ys, xs = np.where(m > 0.5)
                    pts.append((xs.mean() / m.shape[1], ys.mean() / m.shape[0], 1))
                    found = "assunto"
            except OmniError:
                pass
    if not pts:
        return {"focus": [0.5, 0.5], "found": found}
    best = max(p[2] for p in pts)
    cx, cy = np.median([p[:2] for p in pts if p[2] == best], axis=0)
    place = lambda c, r: 0.5 if r > 0.97 else float(np.clip((c - r / 2) / (1 - r), 0, 1))
    return {"focus": [round(place(cx, rw), 3), round(place(cy, rh), 3)], "found": found}


def auto_reframe(timeline: dict, format: str = "reels") -> dict:
    """Muda o formato da timeline e ajusta o corte de cada clipe ao rosto ou assunto."""
    if format not in FORMATS:
        raise OmniError(f"format deve ser um de: {', '.join(FORMATS)}")
    tl = copy.deepcopy(timeline)
    tl["width"], tl["height"] = FORMATS[format]
    tl, seen = validate(tl), {}
    for i, c in enumerate(tl["video"]):
        if c["src"].startswith("color:"):
            continue
        key = (c["src"], round(c["in"]))
        if key not in seen:
            seen[key] = subject_focus(c["src"], c["in"], c["out"], tl["width"], tl["height"])
        c["focus"] = seen[key]["focus"]
        report((i + 1) / len(tl["video"]), "reenquadrando")
    return {"timeline": tl, "clips": [{"id": c["id"], "focus": c["focus"], "found": seen.get((c["src"], round(c["in"])), {}).get("found")}
                                      for c in tl["video"]]}


def _map_words(tl: dict, src: str, words: list[dict]) -> list[dict]:
    """Leva as palavras do tempo da mídia para o tempo da timeline, descartando o que foi cortado."""
    out = []
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        at = to_timeline_time(tl, src, mid)
        if at is not None:
            half = (w["end"] - w["start"]) / 2
            out.append({"w": w["w"], "start": max(0.0, at - half), "end": at + half})
    out.sort(key=lambda w: w["start"])
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], max(a["start"] + 0.04, b["start"]))
    return out


def remove_silence(path: str, max_pause: float = 0.45, captions: bool = False, language: str = "") -> dict:
    """Timeline sem pausas, hesitações e repetições. A mídia original não muda."""
    r = talk_ranges(path, max_pause, language=language or None)
    if not r["ranges"]:
        raise OmniError("Nenhuma fala encontrada; nada foi cortado.")
    v = get_metadata(path).get("video")
    if not v:
        raise OmniError("remove_silence monta uma timeline de vídeo; o arquivo só tem áudio.")
    p = str(safe_path(path))
    tl = validate({"name": Path(p).stem, "width": min(v["width"], 4096), "height": min(v["height"], 4096),
                   "fps": min(60, round(v.get("fps_avg") or 30, 3)), "video": [{"src": p, "in": a, "out": b} for a, b in r["ranges"]]})
    if captions:
        tl["captions"] = {"style": {}, "words": _map_words(tl, p, r["words"])}
        tl = validate(tl)
    return {"timeline": tl, "removed_s": r["removed_s"], "removed": r["removed"][:20], "summary": summary(tl)}


def synchronize_music(timeline: dict, music: str, tolerance: float = 0.35, every: int = 1, gain_db: float = -6) -> dict:
    """Coloca a música e move os cortes para a batida mais próxima (só apara ou estende dentro da mídia).
    every: 1 = toda batida, 2 = a cada duas, 4 = compasso."""
    from .music import analyze_music
    m = analyze_music(music)
    beats = np.array(m["beats_s"][:: max(1, every)])
    if len(beats) < 3:
        raise OmniError("A música não tem pulso rítmico detectável.")
    tl = validate(copy.deepcopy(timeline))
    tl["audio"] = [a for a in tl["audio"] if a["role"] != "music"]
    p = str(safe_path(music))
    tl["audio"].append({"src": p, "at": 0, "role": "music", "gain_db": gain_db, "fade_out": 1.0,
                        "loop": get_metadata(p)["duration_s"] < duration(tl)})
    period = float(np.median(np.diff(beats)))
    while beats[-1] < duration(tl) + 2:
        beats = np.append(beats, beats[-1] + period)
    fps, before, moved = tl["fps"], [], 0
    speech = bool(tl["captions"]["words"])
    for i in range(len(tl["video"]) - 1):
        lay = layout(tl)
        cut = lay[i + 1]["start"] / fps + tl["video"][i + 1].get("transition", {}).get("duration", 0) / 2
        near = float(beats[np.abs(beats - cut).argmin()])
        before.append(abs(near - cut))
        c, delta = tl["video"][i], near - cut
        still = c["src"].startswith("color:") or Path(c["src"]).suffix.lower() in IMAGE_EXT
        top = 3600 if still else get_metadata(c["src"])["duration_s"]
        new = c["out"] + delta * c["speed"]
        # com fala, só estende: aparar cortaria a última sílaba
        if abs(delta) <= tolerance and (delta >= 0 or not speech) and new <= top and new - c["in"] > 0.3:
            c["out"] = round(new, 4)
            moved += abs(delta) > 0.5 / fps
    old = timeline
    tl = validate(tl)
    if speech:
        tl["captions"]["words"] = _shift_words(validate(copy.deepcopy(old)), tl)
    lay = layout(tl)
    after = [float(np.abs(beats - (lay[i + 1]["start"] / fps + tl["video"][i + 1].get("transition", {}).get("duration", 0) / 2)).min())
             for i in range(len(lay) - 1)]
    tl["markers"] = [{"t": round(float(b), 3), "name": "batida"} for b in beats if b < duration(tl)][:400]
    return {"timeline": tl, "bpm": m["tempo"]["bpm"], "cuts_moved": moved,
            "on_beat_before": sum(x < 0.05 for x in before), "on_beat_after": sum(x < 0.05 for x in after), "cuts": len(after)}


def _shift_words(old: dict, new: dict) -> list[dict]:
    a, b, out = layout(old), layout(new), []
    for w in old["captions"]["words"]:
        i = max((k for k, p in enumerate(a) if p["start"] / old["fps"] <= w["start"] + 1e-3), default=0)
        d = (b[i]["start"] - a[i]["start"]) / old["fps"]
        out.append(w | {"start": round(w["start"] + d, 3), "end": round(w["end"] + d, 3)})
    return out


# ------------------------------------------------------------------------------ montagem
def _choose_transition(options: list[str], avoid: list[str], i: int) -> str:
    usable = [o for o in options if o not in avoid] or ["cut"]
    return usable[i % len(usable)]


def _best_shots(path: str, length: float, count: int) -> list[tuple[float, float]]:
    """Janelas mais nítidas e com mais movimento útil, espalhadas pela mídia, sem cruzar cortes."""
    from .video import detect_scenes
    from .vision import measure_image
    d = detect_scenes(path)
    cands = []
    for s in d["scenes"]:
        room, a = s["end"] - s["start"], s["start"] + min(0.1, s["duration"] / 10)
        n = max(1, int(room // max(length, 0.5)))
        for k in range(min(n, 12)):
            t0 = a + k * length
            t1 = min(s["end"] - 0.05, t0 + length)
            if t1 - t0 >= min(length, 0.8) * 0.8:
                cands.append((t0, t1))
    if not cands:  # mídia sem plano contínuo do tamanho pedido: usa janelas corridas em vez de descartar a mídia
        total = get_metadata(path)["duration_s"]
        n = max(1, min(12, int(total // length)))
        cands = [(k * total / n, min(total, k * total / n + length)) for k in range(n)]
    if len(cands) > 40:
        cands = [cands[i] for i in np.linspace(0, len(cands) - 1, 40).astype(int)]
    scored = []
    for a, b in cands:
        q = measure_image(load_frame(path, (a + b) / 2, 480)[0])
        light = 1 - min(1, abs(q["brightness"] - 120) / 120)
        motion = np.mean([v for t, v in d["motion_series"] if a <= t <= b] or [0])
        scored.append((min(q["sharpness_laplacian"], 600) / 600 + light + min(1.0, motion / 3) * 0.5, a, b))
    return [(a, b) for _, a, b in sorted(sorted(scored, reverse=True)[:count], key=lambda x: x[1])]


def _montage(media: list[tuple[str, dict]], shot: float, need: int, zoom: float, mute: bool) -> list[dict]:
    """Distribui os planos entre as mídias e as intercala; o que falta numa é compensado pelas outras."""
    pools: list[list[dict]] = []
    for p, meta in media:
        if meta["type"] == "image":
            pools.append([{"src": p, "duration": max(shot, 2.0), "zoom": [1.0, 1 + max(zoom, 0.05)]}])
        else:
            pools.append([{"src": p, "in": a, "out": b, "mute": mute} for a, b in _best_shots(p, shot, need)])
    take = [0] * len(pools)
    while sum(take) < need and any(t < len(q) for t, q in zip(take, pools)):
        for i, q in enumerate(pools):
            if take[i] < len(q) and sum(take) < need:
                take[i] += 1
    queues = []
    for n, q in zip(take, pools):  # espalha a escolha pela mídia, em ordem de tempo
        queues.append([q[round(i * (len(q) - 1) / max(1, n - 1))] for i in range(n)] if n < len(q) else list(q))
    clips: list[dict] = []
    while any(queues):  # quem tem mais planos sobrando entra primeiro, sem repetir a mídia anterior se der
        order = sorted((q for q in queues if q), key=lambda q: -len(q))
        q = next((q for q in order if not clips or q[0]["src"] != clips[-1]["src"]), order[0])
        clips.append(q.pop(0))
    for i, c in enumerate(clips):
        joined = i and c["src"] == clips[i - 1]["src"] and "in" in c and abs(c["in"] - clips[i - 1]["out"]) < 0.25
        if joined and "zoom" not in clips[i - 1]:  # trecho contínuo: sem reenquadrar, o corte não existiria
            c["zoom"] = [1 + max(zoom, 0.12)] * 2
        elif zoom > 0 and i % 3 == 1 and "zoom" not in c:
            c["zoom"] = [1.0, 1 + zoom]
    return clips


def generate_timeline(sources: list[str], brief: dict | None = None, style: dict | None = None, music: str = "",
                      project: str = "", domain: str = "", options: dict | None = None) -> dict:
    """Primeira montagem completa: melhores trechos, cortes, enquadramento, zoom, transições, legendas, música e
    cor, conforme briefing, estilo e preferências. options: pacing, captions, zoom, transitions, max_pause, seed."""
    if not sources:
        raise OmniError("Informe ao menos uma mídia.")
    profile, st, opt = get_profile(project, domain), style or {}, options or {}
    brief = brief or {"format": "reels", "duration_s": 0}
    w, h = FORMATS[brief.get("format", "reels")]
    target = float(brief.get("duration_s") or 0)
    decisions: list[str] = []

    pacing = opt.get("pacing") or pref(profile, "pacing")
    shot = SHOT_LENGTH[pacing] if pacing else st.get("pacing", {}).get("shot_median_s") or SHOT_LENGTH["medium"]
    decisions.append(f"plano típico de {shot:.1f} s ({'preferência' if pacing else 'estilo' if st.get('pacing') else 'padrão'})")
    avoid = list(pref(profile, "transition.avoid", []))
    trans = opt.get("transitions") or pref(profile, "transition.prefer") or st.get("transitions", {}).get("types") or ["cut", "cut", "dissolve"]
    share = st.get("transitions", {}).get("ratio", 0.25 if len(set(trans)) > 1 else 0.0)
    if opt.get("transitions") or pref(profile, "transition.prefer"):
        share = max(share, 0.3)
    if hit := [t for t in trans if t in avoid]:
        decisions.append(f"transições evitadas por preferência: {', '.join(hit)}")
    zoom = float(opt.get("zoom", pref(profile, "zoom.amount", st.get("zoom", {}).get("amount", 0.08))))

    info = []
    for s in sources:
        p = str(safe_path(s))
        meta = get_metadata(p)
        if meta["type"] not in ("video", "image"):
            raise OmniError(f"{Path(p).name}: use vídeo ou imagem em sources; música vai em `music`.")
        info.append((p, meta))
    talk, broll = [], []
    for i, (p, meta) in enumerate(info):
        report(0.05 + 0.4 * i / len(info), f"analisando {Path(p).name}")
        r = None
        if meta["type"] == "video" and meta["audio_tracks"]:
            try:
                r = talk_ranges(p, float(opt.get("max_pause", 0.45)))
            except OmniError:
                r = None
        if r and r["kept_s"] > max(2.0, meta["duration_s"] * 0.25):
            talk.append((p, r))
        else:
            broll.append((p, meta))

    clips: list[dict] = []
    if talk:
        for p, r in talk:
            for a, b in r["ranges"]:
                clips.append({"src": p, "in": a, "out": b})
        if target and sum(c["out"] - c["in"] for c in clips) > target * 1.08:
            clips = _fit_speech(clips, talk, target)
            decisions.append(f"fala reduzida ao alvo de {target:.0f} s, em fim de frase")
        cut = []  # quebra trechos longos em pontos de palavra para manter o ritmo
        for c in clips:
            words = next(r["words"] for p, r in talk if p == c["src"])
            cut += _split_on_words(c, words, max(2.0, shot * 1.6))
        clips = cut
        for i, c in enumerate(clips):
            if i % 2 and zoom > 0:
                c["zoom"] = [1 + zoom, 1 + zoom]
            elif zoom > 0 and c["out"] - c["in"] > 2.5:
                c["zoom"] = [1.0, 1 + zoom / 2]
        decisions.append(f"{len(talk)} mídia(s) com fala: pausas e repetições removidas, zoom alternado de {zoom:.0%}")
    else:
        goal = target or min(30.0, sum(m.get("duration_s", 3) for _, m in broll))
        need = max(1, round(goal / shot))
        clips = _montage(broll, shot, need, zoom, bool(music))
        if len({c["src"] for c in clips}) < len(broll):
            decisions.append(f"{len(broll) - len({c['src'] for c in clips})} mídia(s) sem espaço na duração pedida")
        decisions.append(f"montagem de {len(clips)} planos escolhidos por nitidez, luz e movimento")
    if not clips:
        raise OmniError("Nenhum trecho aproveitável nas mídias.")
    every = max(1, round(1 / share)) if share > 0 else 0
    kinds = [t for t in trans if t != "cut"]
    for i, c in enumerate(clips):
        if i and every and kinds and i % every == 0 and (not talk or clips[i - 1]["src"] != c["src"]):
            k = _choose_transition(kinds, avoid, i // every)
            if k != "cut":
                c["transition"] = {"type": k, "duration": 0.35}

    lut = {k: v for k, v in {"preset": pref(profile, "color.look") or st.get("color", {}).get("look"),
                             "lut": st.get("color", {}).get("lut")}.items() if v}
    lut_p = lut.get("preset")
    tl: dict = {"name": brief.get("title") or "montagem", "width": w, "height": h, "fps": 30, "video": clips, "look": lut,
                "mix": {"target_lufs": -14, "bass_db": float(pref(profile, "bass.gain_db", 0))},
                "meta": {"style": st.get("name"), "seed": opt.get("seed", 1)}}
    tl = validate(tl)
    report(0.6, "enquadramento")
    tl = auto_reframe(tl, brief.get("format", "reels"))["timeline"]
    if talk and opt.get("captions", True):
        words = [x for p, r in talk for x in _map_words(tl, p, r["words"])]
        cap = dict(st.get("captions") or {})
        for key, name in (("caption.style", "style"), ("caption.density", "density"), ("caption.size", "size"),
                          ("caption.font", "font"), ("caption.color", "color"), ("caption.accent", "accent")):
            if (v := pref(profile, key)) is not None:
                cap[name] = v
        tl["captions"] = {"style": cap, "words": words}
        if not words:
            decisions.append("sem legendas: a transcrição não encontrou palavras")
    if talk and broll:  # imagens de apoio cobrem emendas da fala
        lay = layout(tl)
        spots = [pos["start"] / 30 for pos in lay[1:]][:: max(1, (len(lay) - 1) // max(1, len(broll)))]
        for (p, meta), at in zip(broll, spots):
            d = min(shot, meta.get("duration_s", shot) or shot)
            tl["overlays"].append({"src": p, "at": at, "rect": [0, 0, 1, 1], "fade": 0.12,
                                   **({"duration": d} if meta["type"] == "image" else {"in": 0, "out": d})})
        decisions.append(f"{min(len(broll), len(spots))} imagem(ns) de apoio sobre emendas")
    tl = validate(tl)
    if music:
        gain = -6 + float(pref(profile, "music.gain_db", 0))
        try:
            r = synchronize_music(tl, music, every=1 if shot < 2 else 2, gain_db=gain)
            tl = r["timeline"]
            decisions.append(f"cortes na batida: {r['on_beat_after']}/{r['cuts']} ({r['bpm']} BPM)")
        except OmniError:
            p = str(safe_path(music))
            tl["audio"].append({"src": p, "role": "music", "gain_db": gain, "fade_out": 1.0,
                                "loop": get_metadata(p)["duration_s"] < duration(tl)})
            decisions.append("música sem pulso claro: cortes não foram sincronizados")
    if lut_p:
        decisions.append(f"cor: {lut_p}")
    tl = validate(tl)
    report(1.0, "montagem pronta")
    return {"timeline": tl, "summary": summary(tl), "decisions": decisions,
            "preferences_used": {k: v["value"] for k, v in profile["preferences"].items()}}


def _split_on_words(c: dict, words: list[dict], limit: float) -> list[dict]:
    out, a = [], c["in"]
    inside = [w for w in words if w["start"] >= c["in"] and w["end"] <= c["out"]]
    while c["out"] - a > limit * 1.4:
        cands = [(x["end"] + y["start"]) / 2 for x, y in zip(inside, inside[1:]) if a + limit * 0.6 < x["end"] < a + limit * 1.4]
        if not cands:
            break
        t = min(cands, key=lambda v: abs(v - a - limit))
        if c["out"] - t < 0.8:
            break
        out.append(c | {"in": round(a, 3), "out": round(t, 3)})
        a = t
    return out + [c | {"in": round(a, 3)}]


def _fit_speech(clips: list[dict], talk: list, target: float) -> list[dict]:
    """Mantém a ordem e para no último fim de frase que cabe no alvo."""
    ends = {p: [w["end"] for w in r["words"] if re.search(r"[.!?…]$", w["w"])] for p, r in talk}
    out, used, best = [], 0.0, None
    for c in clips:
        room = target - used
        if c["out"] - c["in"] <= room:
            out.append(c)
            used += c["out"] - c["in"]
            continue
        fits = [e for e in ends[c["src"]] if c["in"] + 0.5 < e <= c["in"] + room]
        if fits:
            best = c | {"out": min(c["out"], fits[-1] + 0.12)}
        break
    return out + ([best] if best else []) or [clips[0] | {"out": clips[0]["in"] + target}]


# ------------------------------------------------------------------------------ variações
VARIATIONS = {"conservadora": {"pacing": "slow", "zoom": 0.03, "transitions": ["cut", "dissolve"], "look": "natural"},
              "equilibrada": {"pacing": "medium", "zoom": 0.08, "transitions": ["cut", "dissolve", "slide"], "look": ""},
              "experimental": {"pacing": "fast", "zoom": 0.16, "transitions": ["whip", "zoom", "push", "flash"], "look": "contrastado"}}


def create_variations(project: str, names: list[str] | None = None, custom: dict | None = None, music: str = "") -> dict:
    """Gera versões alternativas da montagem do projeto (cada uma vira uma versão salva da timeline)."""
    m = projects.manifest(project)
    sources = [s["path"] for s in m["sources"] if get_metadata(s["path"])["type"] in ("video", "image")]
    music = music or next((s["path"] for s in m["sources"] if get_metadata(s["path"])["type"] == "audio"), "")
    d = projects.folder(project)
    brief = projects._read(d / "brief.json") if (d / "brief.json").is_file() else None
    table = VARIATIONS | ({"personalizada": custom} if custom else {})
    names = names or list(table)
    if bad := [n for n in names if n not in table]:
        raise OmniError(f"Variações desconhecidas: {', '.join(bad)}. Opções: {', '.join(table)}")
    out, prints = [], {}
    for n in names:
        o = dict(table[n])
        look = o.pop("look", "")
        r = generate_timeline(sources, brief, None, music, project, m.get("domain", ""), o)
        tl = r["timeline"]
        if look:
            tl["look"] = {"preset": look}
        key = digest([tl["video"], tl["look"]])
        v = projects.save_timeline(project, tl, f"variação {n}")
        out.append({"variation": n, "version": v["version"], **summary(tl), "decisions": r["decisions"],
                    "same_as": prints.get(key)})
        prints.setdefault(key, n)
    return {"project": project, "variations": out}


def repurpose(path: str, count: int = 3, target_s: float = 30, format: str = "reels", style: dict | None = None,
              domain: str = "", language: str = "", name: str = "") -> dict:
    """Vídeo longo → cortes curtos, cada um num projeto editável próprio com legenda, título e enquadramento."""
    from .social import suggest_clips, suggest_thumbnail
    p = str(safe_path(path))
    clips = suggest_clips(p, target_s, count)["clips"]
    if not clips:
        raise OmniError("Nenhum corte viável encontrado.")
    talk, out = talk_ranges(p, language=language or None), []
    base = name or Path(p).stem
    for i, c in enumerate(clips):
        ranges = [[max(a, c["start"] - 0.1), min(b, c["end"] + 0.15)] for a, b in talk["ranges"] if b > c["start"] and a < c["end"]]
        ranges = [r for r in ranges if r[1] - r[0] > 0.25] or [[c["start"], c["end"]]]
        tl = {"name": f"{base} corte {i + 1}", "width": FORMATS[format][0], "height": FORMATS[format][1], "fps": 30,
              "video": [{"src": p, "in": a, "out": b, **({"zoom": [1.08, 1.08]} if k % 2 else {})} for k, (a, b) in enumerate(ranges)]}
        tl = auto_reframe(tl, format)["timeline"]
        tl["captions"] = {"style": (style or {}).get("captions") or {}, "words": _map_words(tl, p, talk["words"])}
        tl = validate(tl)
        if style:
            from .styles import apply_style
            tl = apply_style(tl, style)["timeline"]
        pid = projects.create_numbered(f"{base} corte {i + 1} {digest([p, c, format])[:4]}", domain, [p])["project"]
        v = projects.save_timeline(pid, tl, f"corte {c['start']}–{c['end']} s")
        first = " ".join(w["w"] for w in tl["captions"]["words"])[:300]
        out.append({"project": pid, "version": v["version"], "from": c["start"], "to": c["end"], "score": c["score"],
                    "duration_s": summary(tl)["duration_s"], "title_ideas": _titles(first), "transcript": first})
        report((i + 1) / len(clips), f"corte {i + 1}")
    thumb = suggest_thumbnail(p, 3)["candidates"]
    return {"cuts": out, "thumbnail_frames": thumb, "note": "Títulos vêm da própria fala; reescreva se quiser. Nada é publicado."}


def _titles(text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if len(s.split()) >= 3]
    parts.sort(key=lambda s: (-bool(re.search(r"\?|\d", s)), len(s)))
    return [s[:70] for s in parts[:3]]
