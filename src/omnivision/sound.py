"""Desenho de som: detecção de efeitos no áudio, síntese local de efeitos e plano de aplicação.

Os efeitos são sintetizados aqui (sem amostras de terceiros), portanto livres para uso comercial.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from .core import OmniError, cached, config, digest, safe_output, safe_path, uses_librosa
from .media import audio_samples, get_metadata

SR = 48000
KINDS = ("whoosh", "riser", "impact", "bass_drop", "glitch", "click", "pop", "tick", "swell", "ambience", "notify")
NOTE = ("Classificação por envelope e espectro sobre a mixagem pronta: com música densa por cima, efeitos podem "
        "passar despercebidos ou ser confundidos com a bateria.")


# ------------------------------------------------------------------------------- detecção
def detect_sound_design(path: str) -> dict:
    """Whooshes, risers, impactos, quedas de grave, glitches, cliques e silêncios intencionais."""
    p = safe_path(path)
    if not get_metadata(str(p))["audio_tracks"]:
        raise OmniError("O arquivo não tem áudio.")

    @uses_librosa
    def compute(_a: Path) -> dict:
        import librosa
        sr, hop = 22050, 256
        y = audio_samples(p, sr)
        if len(y) < sr // 2:
            return {"events": [], "counts": {}, "note": "Áudio curto demais."}
        S = np.abs(librosa.stft(y, n_fft=1024, hop_length=hop)) + 1e-9
        f, t = librosa.fft_frequencies(sr=sr, n_fft=1024), librosa.frames_to_time(np.arange(S.shape[1]), sr=sr, hop_length=hop)
        P = S**2
        total = P.sum(axis=0)
        db = 10 * np.log10(total / total.max())
        low, high = P[f < 140].sum(axis=0), P[f > 3000].sum(axis=0)
        centroid = (f[:, None] * P).sum(axis=0) / total
        # planura em torno do centro de energia: whoosh é ruído de faixa estreita que se move
        near = (f[:, None] > centroid / 1.6) & (f[:, None] < centroid * 1.6)
        cells = np.maximum(near.sum(axis=0), 1)
        flat = np.exp((np.log(P) * near).sum(axis=0) / cells) / np.maximum((P * near).sum(axis=0) / cells, 1e-18)
        dt = hop / sr
        events: list[dict] = []
        add = lambda kind, a, b, conf, **ev: events.append(
            {"type": kind, "start": round(float(a), 2), "end": round(float(b), 2), "confidence": round(float(np.clip(conf, 0, .95)), 2), **ev})

        # impactos e cliques: ataques bruscos
        rise = np.zeros_like(db)
        k = max(1, round(0.03 / dt))
        rise[k:] = db[k:] - db[:-k]
        attacks = [i for i in range(2, len(rise) - 2) if rise[i] > 12 and rise[i] == rise[max(0, i - 8):i + 9].max()]
        for i in attacks:
            j = i
            peak = db[i:i + round(0.06 / dt) + 1].max()
            while j < len(db) - 1 and db[j] > peak - 18:
                j += 1
            length = (j - i) * dt
            window = slice(i, i + max(2, round(0.08 / dt)))
            share_low = float(low[window].sum() / total[window].sum())
            share_high = float(high[window].sum() / total[window].sum())
            if share_low > 0.45 and length > 0.18 and peak > -18:
                add("impact", t[i], t[min(j, len(t) - 1)], 0.4 + share_low * 0.5, low_share=round(share_low, 2))
            elif length < 0.06 and share_high > 0.35:
                add("click", t[i], t[min(j, len(t) - 1)], 0.35 + share_high * 0.4)
        # glitch: rajada de cliques
        clicks = [e for e in events if e["type"] == "click"]
        i = 0
        while i < len(clicks):
            j = i
            while j + 1 < len(clicks) and clicks[j + 1]["start"] - clicks[j]["start"] < 0.12:
                j += 1
            if j - i >= 3:
                add("glitch", clicks[i]["start"], clicks[j]["end"], 0.5)
                events = [e for e in events if e not in clicks[i:j + 1]]
            i = j + 1

        # whoosh e riser: ruído que cresce
        w = max(3, round(0.05 / dt)) | 1
        smooth = np.convolve(np.pad(db, w // 2, mode="edge"), np.ones(w) / w, "valid")
        i = 0
        while i < len(smooth) - 1:
            if smooth[i + 1] <= smooth[i]:
                i += 1
                continue
            j, miss = i, 0
            while j < len(smooth) - 1 and miss < round(0.12 / dt):
                miss = 0 if smooth[j + 1] > smooth[j] else miss + 1
                j += 1
            j -= miss
            if j > i:  # a subida começa onde o nível sai do fundo, não na oscilação do ruído antes dela
                i += int(np.flatnonzero(smooth[i:j + 1] <= smooth[i:j + 1].min() + 3)[-1])
            gain, dur = smooth[j] - smooth[i], (j - i) * dt
            e = j
            while e < len(smooth) - 1 and smooth[e] > smooth[j] - 10 and e - j < round(1.0 / dt):
                e += 1
            fall = (e - j) * dt
            third = max(1, (j - i) // 3)
            bright = np.median(centroid[j - third:j + 1]) / max(np.median(centroid[i + third:i + 2 * third + 1]), 1)
            noise = float(np.median(flat[i:j + 1]))
            if gain > 12 and dur >= 1.0 and bright > 1.15 and smooth[j] > -30:
                add("riser", t[i], t[j], 0.4 + min(gain, 30) / 80 + (0.1 if bright > 1.3 else 0), gain_db=round(float(gain), 1))
            elif gain > 9 and 0.14 <= dur < 1.0 and fall < 0.9 and smooth[j] > -30 and noise > 0.3:
                add("whoosh", t[i], t[min(e, len(t) - 1)], 0.35 + noise / 2, gain_db=round(float(gain), 1))
            i = max(j, i) + 1

        # queda de grave: pico grave que desce de tom
        lows = np.where(f < 200)[0]
        fpk = f[lows][P[lows].argmax(axis=0)]
        strong = (low / total > 0.6) & (db > -25)
        i = 0
        while i < len(strong):
            if not strong[i]:
                i += 1
                continue
            j = i
            while j < len(strong) - 1 and strong[j + 1]:
                j += 1
            if (j - i) * dt > 0.35:
                n = max(1, (j - i) // 5)
                a, b = np.median(fpk[i:i + n]), np.median(fpk[j - n:j + 1])
                # o impacto também desce de tom, mas some logo; a queda de grave sustenta o volume
                held = db[i + (j - i) // 2] > db[i:j + 1].max() - 8
                if a > 1.5 * b and a > 60 and held:
                    add("bass_drop", t[i], t[j], 0.7, from_hz=round(float(a)), to_hz=round(float(b)))
            i = j + 1

        # silêncio intencional: pausa curta entre trechos fortes
        quiet = db < -45
        i = 0
        while i < len(quiet):
            if quiet[i]:
                j = i
                while j < len(quiet) - 1 and quiet[j + 1]:
                    j += 1
                span, around = (j - i) * dt, round(0.4 / dt)
                if 0.12 <= span <= 2.5 and i > around and j < len(db) - around and \
                        min(db[i - around:i].max(), db[j + 1:j + around].max()) > -18:
                    add("silence", t[i], t[j], 0.6)
                i = j
            i += 1
        drops = [e for e in events if e["type"] == "bass_drop"]
        events = [e for e in events if e["type"] != "impact" or not any(
            abs(e["start"] - d["start"]) < 0.15 for d in drops)]
        events.sort(key=lambda e: e["start"])
        # golpes graves em grade regular são o bumbo da música, não efeito de edição
        hits = [e for e in events if e["type"] == "impact"]
        gaps = np.diff([e["start"] for e in hits])
        if len(hits) >= 5 and (base := float(np.percentile(gaps, 20))) >= 0.2:
            steps = gaps / base
            if (np.abs(steps - steps.round()) < 0.12).mean() >= 0.7:
                for e in hits:
                    e["type"] = "beat"
        counts: dict[str, int] = {}
        for e in events:
            counts[e["type"]] = counts.get(e["type"], 0) + 1
        return {"events": events[:300], "counts": counts, "note": NOTE}

    return cached(p, "sounddesign", {}, compute)[0]


def analyze_sound_design(path: str) -> dict:
    """Efeitos detectados, relação com os cortes do vídeo, ambiência e volume geral."""
    from .audio import classify_audio, loudness
    r = dict(detect_sound_design(path))
    meta = get_metadata(path)
    if meta["type"] == "video":
        from .video import detect_scenes
        cuts = [c["time"] for c in detect_scenes(path)["cuts"]]
        for e in r["events"]:
            peak = e["end"] if e["type"] == "riser" else e["start"]
            near = min((abs(c - x) for c in cuts for x in (peak, (e["start"] + e["end"]) / 2)), default=9)
            if near < 0.25:
                e["on_cut"] = True
        hit = sum(any(e.get("on_cut") and abs(e["start"] - c) < 1 for e in r["events"]) for c in cuts)
        r["cuts_with_sound"] = f"{hit}/{len(cuts)}"
    r["loudness"] = loudness(path)
    try:
        r["labels"] = classify_audio(path)["top_labels"][:8]
    except OmniError as exc:
        r["labels"] = {"available": False, "reason": str(exc)}
    return r


# --------------------------------------------------------------------------------- síntese
def _filter(y: np.ndarray, lo: float, hi: float) -> np.ndarray:
    from scipy.signal import butter, sosfilt
    return sosfilt(butter(2, [max(20, lo), min(hi, SR / 2 - 200)], "band", fs=SR, output="sos"), y)


def _sweep(n: int, f0: float, f1: float, curve: float = 1.0) -> np.ndarray:
    x = np.linspace(0, 1, n) ** curve
    return np.sin(2 * np.pi * np.cumsum(f0 * (f1 / f0) ** x) / SR)


def _moving_noise(rng, n: int, path: np.ndarray, q: float = 1.2) -> np.ndarray:
    """Ruído com filtro que se move, por blocos com sobreposição."""
    size, out, win = 4096, np.zeros(n + 8192), np.hanning(4096)
    freqs = np.fft.rfftfreq(size, 1 / SR)
    for i in range(0, n, size // 2):
        c = path[min(i, n - 1)]
        shape = np.exp(-(np.log2(np.maximum(freqs, 1) / c) ** 2) * q)
        out[i:i + size] += np.fft.irfft(np.fft.rfft(rng.normal(size=size)) * shape) * win
    return out[:n]


def _space(rng, y: np.ndarray, seconds: float, wet: float) -> np.ndarray:
    """Reverberação estéreo sintética."""
    from scipy.signal import fftconvolve
    n = int(seconds * SR)
    ir = rng.normal(size=(n, 2)) * np.exp(-6 * np.linspace(0, 1, n))[:, None]
    ir /= np.sqrt((ir**2).sum(axis=0))
    dry = np.pad(y, (0, n - 1))
    wetted = np.stack([fftconvolve(y, ir[:, c]) for c in (0, 1)], axis=1)
    return dry[:, None] * (1 - wet) + wetted * wet


def synth(kind: str, duration: float = 0.0, seed: int = 1, intensity: float = 0.5) -> np.ndarray:
    rng = np.random.default_rng(seed)
    base = {"whoosh": .55, "riser": 2.0, "impact": 1.4, "bass_drop": 1.3, "glitch": .35, "click": .05, "pop": .12,
            "tick": .04, "swell": 1.5, "ambience": 8.0, "notify": .5}
    if kind not in base:
        raise OmniError(f"Efeito deve ser um de: {', '.join(KINDS)}")
    d = float(np.clip(duration or base[kind], 0.02, 60))
    n = int(d * SR)
    x = np.linspace(0, 1, n)
    vary = lambda a, b: a + (b - a) * rng.random()
    if kind == "whoosh":
        env = np.sin(np.pi * x ** vary(.7, 1.1)) ** 2
        y = _space(rng, _moving_noise(rng, n, 400 + 5200 * env * vary(.7, 1.2)) * env, .35, .2)
        pan = np.linspace(-.7, .7, len(y)) * (1 if rng.random() > .5 else -1)
        y *= np.stack([np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)], axis=1)
    elif kind in ("riser", "swell"):
        env = x ** (2.2 if kind == "riser" else 1.6)
        y = _moving_noise(rng, n, 300 * (24 ** x)) * env
        if kind == "riser":
            y += .25 * _sweep(n, 110, 880, 1.3) * env * y.std() * 3
        y = _space(rng, y, .4, .25)[:n]
        tail = int(.03 * SR)
        y[-tail:] *= np.linspace(1, 0, tail)[:, None]
    elif kind == "impact":
        y = _sweep(n, vary(95, 130), 38, .35) * np.exp(-5 * x)
        k = int(.02 * SR)
        y[:k] += _filter(rng.normal(size=k), 800, 6000) * np.exp(-6 * np.linspace(0, 1, k)) * .8 * (.5 + intensity)
        y = _space(rng, y, .9, .18)
    elif kind == "bass_drop":
        y = np.tanh(_sweep(n, 160, 34, .7) * (1.2 + intensity)) * np.minimum(1, 40 * x) * (1 - x) ** .8
        y = np.stack([y, y], axis=1)
    elif kind == "glitch":
        y, i = np.zeros(n), 0
        while i < n:
            m = int(vary(.008, .035) * SR)
            f = 2 ** vary(8, 12.5)
            grain = np.sign(np.sin(2 * np.pi * f * np.arange(m) / SR)) if rng.random() > .4 else rng.normal(size=m) * .6
            y[i:i + m] = (grain * (rng.random() > .25) * np.linspace(1, .2, m))[:n - i]
            i += int(m * vary(1.0, 1.9))
        y = _filter(y, 200, 9000)
        y = np.stack([y, np.roll(y, 90)], axis=1)
    elif kind in ("click", "tick"):
        y = _filter(rng.normal(size=n), 1800 if kind == "click" else 4000, 11000) * np.exp(-40 * x)
        y = np.stack([y, y], axis=1)
    elif kind == "pop":
        y = _sweep(n, 260, vary(700, 1000), .6) * np.exp(-9 * x) * np.minimum(1, x * 60)
        y = _space(rng, y, .12, .12)
    elif kind == "notify":
        half = n // 3
        a, b = vary(640, 760), 1.335
        y = np.zeros(n)
        for at, f in ((0, a), (half, a * b)):
            m = n - at
            y[at:] += np.sin(2 * np.pi * f * np.arange(m) / SR) * np.exp(-7 * np.linspace(0, 1, m)) * np.minimum(1, np.arange(m) / 120)
        y = _space(rng, y, .4, .2)
    else:  # ambiência: ruído suave com variação lenta e laço sem emenda
        extra = SR
        m = n + extra
        slow = np.interp(np.arange(m), np.linspace(0, m, 12), 260 + 500 * rng.random(12))
        L, R = (_moving_noise(rng, m, slow, .6) for _ in range(2))
        y = np.stack([L, R], axis=1)
        fade = np.linspace(0, 1, extra)[:, None]
        y[:extra] = y[:extra] * np.sqrt(fade) + y[n:n + extra] * np.sqrt(1 - fade)
        y = y[:n]
    y = np.asarray(y, np.float64)
    return (y / (np.abs(y).max() + 1e-9) * 10 ** (-3 / 20)).astype(np.float32)


def make_sfx(kind: str, duration: float = 0.0, seed: int = 1, intensity: float = 0.5) -> dict:
    """Gera um efeito original em WAV (whoosh, riser, impact, bass_drop, glitch, click, pop, ...)."""
    import soundfile as sf
    y = synth(kind, duration, seed, intensity)
    out = safe_output(config().data_dir / "sfx" / f"{kind}_{digest([duration, seed, intensity])}.wav")
    if not out.exists():
        sf.write(out, y, SR, "PCM_24")
    return {"path": str(out), "kind": kind, "duration_s": round(len(y) / SR, 3), "license": "síntese própria"}


# ---------------------------------------------------------------------------------- plano
ON_TRANSITION = {"whip": "whoosh", "slide": "whoosh", "push": "whoosh", "cover": "whoosh", "zoom": "whoosh",
                 "wipe": "whoosh", "circle": "whoosh", "mask": "whoosh", "blinds": "whoosh", "glitch": "glitch",
                 "flash": "impact"}


def plan_sound_design(timeline: dict, density: str = "medium", seed: int = 7) -> dict:
    """Coloca efeitos onde a edição pede (transições, títulos, zoom) e devolve a timeline com eles.
    density: low|medium|high. Não cobre fala: efeitos ficam mais baixos sob a voz."""
    from .timeline import layout, validate
    if density not in ("low", "medium", "high"):
        raise OmniError("density deve ser low, medium ou high.")
    tl = validate(timeline)
    fps, wanted = tl["fps"], []
    lay = layout(tl)
    for i, (c, pos) in enumerate(zip(tl["video"], lay)):
        at = pos["start"] / fps
        if kind := ON_TRANSITION.get(c.get("transition", {}).get("type", "")):
            d = c["transition"]["duration"]
            wanted.append((2, at if kind == "whoosh" else at + d / 2, kind, max(.35, d * 1.3) if kind == "whoosh" else 0, "transição"))
        z = c.get("zoom")
        if i and z and z[0] > 1.15 and "transition" not in c:
            wanted.append((1, at, "impact", .7, "punch zoom"))
    for t in tl["titles"]:
        wanted.append((1, t["at"], "pop", 0, "título"))
    limit = {"low": .1, "medium": .25, "high": .5}[density] * max(4, (lay[-1]["start"] + lay[-1]["frames"]) / fps)
    voice = [(w["start"], w["end"]) for w in tl["captions"]["words"]]
    placed: list[dict] = []
    for _, at, kind, d, why in sorted(wanted, key=lambda w: -w[0]):
        if len(placed) >= max(1, round(limit)) or any(abs(at - p["at"]) < .35 for p in placed):
            continue
        s = make_sfx(kind, d, seed + len(placed))
        spoken = any(a < at + s["duration_s"] and b > at for a, b in voice)
        placed.append({"src": s["path"], "at": round(max(0, at), 3), "role": "sfx", "duck": False,
                       "gain_db": {"impact": -9, "whoosh": -13, "glitch": -15, "pop": -14}[kind] - (4 if spoken else 0),
                       "id": f"sfx{len(placed) + 1}", "why": f"{kind} em {why}"})
    why = [{"at": p["at"], "why": p.pop("why")} for p in placed]
    tl["audio"] = [a for a in tl["audio"] if not a["id"].startswith("sfx")] + placed
    return {"timeline": validate(tl), "effects": sorted(why, key=lambda w: w["at"])}
