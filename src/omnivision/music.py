"""BPM, tom, acordes, compasso, estrutura, mixagem e exportação para REAPER/MIDI."""

from __future__ import annotations

import csv
import struct
from pathlib import Path

import numpy as np

from . import audio
from .core import OmniError, cached, safe_path, uses_librosa
from .media import audio_samples, get_metadata

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
OCTAVE_SPLIT = 0.8  # ajustado só no conjunto dev de benchmarks/perception_music.py
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])
CHORDS = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "m7": (0, 3, 7, 10),
          "maj7": (0, 4, 7, 11), "dim": (0, 3, 6)}
SR, HOP = 22050, 512


def _key(chroma_mean: np.ndarray) -> dict:
    scores = []
    for root in range(12):
        for mode, profile in (("maior", MAJOR), ("menor", MINOR)):
            r = float(np.corrcoef(np.roll(profile, root), chroma_mean)[0, 1])
            scores.append((r, f"{NOTES[root]} {mode}", mode))
    scores.sort(reverse=True)
    best, second = scores[0], scores[1]
    conf = float(np.clip((best[0] - second[0]) * 5 + max(0.0, best[0] - 0.5), 0.05, 0.95))
    a, b = NOTES.index(best[1].split()[0]), NOTES.index(second[1].split()[0])
    if best[2] != second[2] and (b - a) % 12 == (9 if best[2] == "maior" else 3):
        conf = min(conf, 0.6)  # relativos têm as mesmas notas; o perfil sozinho não decide entre eles
    scale = [0, 2, 4, 5, 7, 9, 11] if best[2] == "maior" else [0, 2, 3, 5, 7, 8, 10]
    root = NOTES.index(best[1].split()[0])
    return {"key": best[1], "confidence": round(conf, 2), "alternative": second[1],
            "scale": [NOTES[(root + i) % 12] for i in scale]}


def _chords(chroma: np.ndarray, beat_times: np.ndarray, duration: float) -> list[dict]:
    names, templates = [], []
    for root in range(12):
        for suffix, ivs in CHORDS.items():
            t = np.zeros(12)
            t[[(root + i) % 12 for i in ivs]] = 1
            names.append(NOTES[root] + suffix)
            templates.append(t / np.linalg.norm(t))
    templates = np.array(templates)
    bounds = np.r_[0.0, beat_times, duration]
    frames = np.minimum((bounds * SR / HOP).astype(int), chroma.shape[1])
    out: list[dict] = []
    for i in range(len(bounds) - 1):
        seg = chroma[:, frames[i]:frames[i + 1]]
        if not seg.size:
            continue
        v = np.median(seg, axis=1)
        if v.max() < 1e-6:
            continue
        sim = templates @ (v / (np.linalg.norm(v) + 1e-9))
        k = int(sim.argmax())
        name, conf = names[k], float(np.clip((sim[k] - 0.6) / 0.35, 0, 0.9))
        if out and out[-1]["chord"] == name:
            out[-1]["end"] = round(float(bounds[i + 1]), 3)
            out[-1]["confidence"] = round((out[-1]["confidence"] + conf) / 2, 2)
        else:
            out.append({"start": round(float(bounds[i]), 3), "end": round(float(bounds[i + 1]), 3),
                        "chord": name, "confidence": round(conf, 2)})
    return out


def _structure(y: np.ndarray, chroma: np.ndarray, duration: float) -> list[dict]:
    import librosa
    if duration < 20:
        return [{"start": 0.0, "end": round(duration, 3), "label": "A", "role_guess": None}]
    mfcc = librosa.feature.mfcc(y=y, sr=SR, hop_length=HOP, n_mfcc=13)
    n = min(mfcc.shape[1], chroma.shape[1])
    feats = np.vstack([librosa.util.normalize(mfcc[:, :n], axis=1), chroma[:, :n]])
    step = int(SR / HOP)  # ~1 s
    blocks = np.array([feats[:, i:i + step].mean(axis=1) for i in range(0, n, step)]).T
    k = int(np.clip(round(duration / 25) + 1, 2, 10))
    bounds = list(librosa.segment.agglomerative(blocks, k)) + [blocks.shape[1]]
    means = [blocks[:, a:b].mean(axis=1) for a, b in zip(bounds, bounds[1:])]
    rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
    labels: list[np.ndarray] = []
    out = []
    for i, (a, b) in enumerate(zip(bounds, bounds[1:])):
        dists = [float(np.linalg.norm(means[i] - m)) for m in labels]
        if dists and min(dists) < 1.1:
            letter = chr(65 + int(np.argmin(dists)))
        else:
            letter = chr(65 + len(labels))
            labels.append(means[i])
        energy = float(rms[a * step: max(a * step + 1, b * step)].mean())
        out.append({"start": round(a * step * HOP / SR, 2),
                    "end": round(min(duration, b * step * HOP / SR), 2), "label": letter,
                    "energy": energy})
    hi = max(s["energy"] for s in out)
    repeated = {s["label"] for s in out if sum(o["label"] == s["label"] for o in out) > 1}
    for i, s in enumerate(out):
        rel = s["energy"] / (hi + 1e-9)
        role = None
        if i == 0 and rel < 0.75:
            role = "introdução"
        elif i == len(out) - 1 and rel < 0.75:
            role = "finalização"
        elif i and rel > 0.9 and s["energy"] > out[i - 1]["energy"] * 1.5:
            role = "drop/refrão"
        elif s["label"] in repeated:
            role = "refrão" if rel > 0.85 else "verso"
        elif rel < 0.6:
            role = "bridge/respiro"
        s["role_guess"] = role
        s["energy"] = round(rel, 2)
        s["end"] = round(duration, 2) if i == len(out) - 1 else s["end"]
    return out


def _octave(y: np.ndarray, onset: np.ndarray, beats: np.ndarray) -> tuple[np.ndarray, float | None]:
    """Escolhe a oitava do andamento quando as duas leituras caem em 62-95 e 125-190 BPM.

    Na grade rápida, o pulso de verdade tem ataque grave/médio-grave (bumbo, caixa) em todas as batidas;
    se uma batida sim, outra não fica bem mais fraca, o que há ali é subdivisão (chimbal, baixo).
    Devolve a grade escolhida e a razão fraca/forte (None quando não há o que decidir)."""
    import librosa
    if len(beats) < 8:
        return beats, None
    bpm = 60 * SR / HOP / float(np.median(np.diff(beats)))
    if 62 <= bpm <= 95:
        grid = np.empty(2 * len(beats) - 1, dtype=int)
        grid[::2], grid[1::2] = beats, (beats[1:] + beats[:-1]) // 2
    elif 125 <= bpm <= 190:
        grid = beats
    else:
        return beats, None
    mel = librosa.power_to_db(librosa.feature.melspectrogram(y=y, sr=SR, hop_length=HOP, n_mels=64, fmax=11000),
                              ref=np.max, top_db=60)
    flux = np.maximum(0, np.diff(mel, axis=1, prepend=mel[:, :1]))
    hz = librosa.mel_frequencies(n_mels=64, fmax=11000)

    def alternation(env: np.ndarray) -> tuple[float, int]:
        hit = np.array([env[max(0, i - 2):i + 3].max() for i in grid])
        even, odd = float(np.median(hit[::2])), float(np.median(hit[1::2]))
        return min(even, odd) / (max(even, odd) + 1e-9), int(odd > even)

    band = lambda low, high: flux[(hz >= low) & (hz < high)].mean(axis=0)
    body, phase = alternation(band(150, 700))
    sub, _ = alternation(band(0, 150))
    # o grave sozinho engana (baixo em colcheias), mas grave claramente alternado também descarta o dobro
    ratio = body if sub >= 0.6 else min(body, sub)
    # bumbo em todos os tempos (four-on-floor): ataques percussivos iguais nas duas metades da grade
    ratio = max(ratio, alternation(onset)[0])
    fast = ratio >= OCTAVE_SPLIT
    if fast == (bpm > 110):
        return beats, ratio
    return (grid if fast else grid[phase::2]), ratio


def analyze_music(path: str) -> dict:
    p = safe_path(path)
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")

    @uses_librosa
    def compute(_a: Path) -> dict:
        import librosa
        y = audio_samples(p, SR, 1, 0.0, 900.0)
        duration = len(y) / SR
        harmonic, percussive = librosa.effects.hpss(y)
        chroma = librosa.feature.chroma_cqt(y=harmonic, sr=SR, hop_length=HOP)
        # sem os pratos agudos, a subdivisão do contratempo não toma o lugar do pulso
        onset = librosa.onset.onset_strength(y=percussive, sr=SR, hop_length=HOP, fmax=4000)
        tempo, beats = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP)
        tempo = float(np.atleast_1d(tempo)[0])
        beats, octave = _octave(y, onset, beats)
        beat_times = librosa.frames_to_time(beats, sr=SR, hop_length=HOP)
        out: dict = {"duration_s": round(duration, 3), "analyzed_limit_s": 900}
        if len(beat_times) >= 4:
            iois = np.diff(beat_times)
            bpm = 60.0 / float(np.median(iois))
            # o grid por quadros quantiza o intervalo; a regressão recupera o BPM médio
            steady = np.abs(iois - np.median(iois)) < np.median(iois) * 0.08
            if steady.mean() > 0.8:
                bpm = 60.0 / float(iois[steady].mean())
            stability = float(1 - min(1.0, np.std(iois) / (np.mean(iois) + 1e-9) * 4))
            strength = onset[np.minimum(beats, len(onset) - 1)]
            phase = int(np.argmax([strength[i::4].mean() for i in range(4)]))
            accents = sorted((strength[i::4].mean() for i in range(4)), reverse=True)
            out["tempo"] = {"bpm": round(bpm, 1), "tracker_bpm": round(tempo, 1),
                            "confidence": round(float(np.clip(stability, 0.05, 0.95)), 2),
                            "half_double": [round(bpm / 2, 1), round(bpm * 2, 1)]}
            if octave is not None:
                # o mesmo som pode ser contado nas duas oitavas: a alternativa vai sempre junto
                out["tempo"]["alternative"] = round(bpm / 2 if bpm > 110 else bpm * 2, 1)
                out["tempo"]["ambiguous"] = True  # metade ou dobro: só o ouvido (ou quem fez a música) decide
                out["tempo"]["octave_confidence"] = round(float(np.clip(abs(octave - OCTAVE_SPLIT) * 3, 0.1, 0.7)), 2)
            out["beats_s"] = [round(float(t), 3) for t in beat_times]
            out["downbeats_s"] = out["beats_s"][phase::4]
            out["meter"] = {"estimate": "4/4 (assumido)", "downbeat_confidence":
                            round(float(np.clip((accents[0] - accents[1]) / (accents[0] + 1e-9) * 3, 0.05, 0.7)), 2)}
        else:
            out["tempo"] = {"bpm": None, "confidence": 0.0, "note": "sem pulso rítmico detectável"}
            out["beats_s"], out["downbeats_s"] = [], []
        out["key"] = _key(chroma.mean(axis=1))
        out["chords"] = _chords(chroma, beat_times, duration)
        out["structure"] = _structure(y, chroma, duration)
        rms = librosa.feature.rms(y=y, hop_length=HOP)[0]
        step = max(1, int(SR / HOP))
        out["intensity"] = [[round(i * HOP / SR, 1), round(float(rms[i:i + step].mean()), 4)]
                            for i in range(0, len(rms), step)][:900]
        out["percussive_ratio"] = round(float(np.sum(percussive**2) /
                                              (np.sum(percussive**2) + np.sum(harmonic**2) + 1e-9)), 3)
        out["note"] = "Tom, acordes, compasso e estrutura são estimativas; confira de ouvido."
        return out

    return cached(p, "music", {}, compute)[0]


def detect_instruments(path: str) -> dict:
    tags = audio.classify_audio(path)
    keys = ("guitar", "drum", "bass", "piano", "keyboard", "synth", "violin", "string", "brass", "flute",
            "saxophone", "trumpet", "organ", "percussion", "cymbal", "hi-hat", "snare", "singing",
            "vocal", "choir", "rapping", "harmonica", "ukulele", "bell", "sampler")
    genres = ("music", "hop", "rock", "pop", "jazz", "funk", "reggae", "metal", "electronic", "techno",
              "house", "trap", "country", "blues", "classical", "soul", "disco", "ambient")
    inst, genre = {}, {}
    for w in tags["windows"]:
        for e in w["events"]:
            low = e["label"].lower()
            if any(k in low for k in keys):
                inst.setdefault(e["label"], {"max_p": 0.0, "first_s": w["start"]})
                inst[e["label"]]["max_p"] = max(inst[e["label"]]["max_p"], e["p"])
            elif any(k in low for k in genres) and low != "music":
                genre[e["label"]] = max(genre.get(e["label"], 0), e["p"])
    return {"instruments_probable": inst, "genre_estimates": dict(sorted(genre.items(), key=lambda x: -x[1])),
            "note": "Classificador AudioSet: evidência aproximada; não identifica plugins nem presets."}


def analyze_mix(path: str) -> dict:
    a = audio.analyze_audio(path)
    l = a["loudness_full_file"]
    bands = a["spectrum_energy_pct"]
    notes = []
    if bands["subgrave_20_60"] + bands["grave_60_250"] > 70:
        notes.append("energia concentrada nos graves")
    if bands["brilho_6k_20k"] < 0.3:
        notes.append("pouco brilho acima de 6 kHz")
    if a["stereo"] and a["stereo"]["dual_mono"]:
        notes.append("canais idênticos (mono em arquivo estéreo)")
    elif a["stereo"] and a["stereo"]["correlation"] < 0.2:
        notes.append("imagem estéreo muito aberta; verifique compatibilidade mono")
    return {"spectrum_energy_pct": bands, "stereo": a["stereo"], "crest_factor_db": a["crest_factor_db"],
            "loudness": l, "notes": notes + a["issues"]}


def analyze_mastering(path: str) -> dict:
    a = audio.analyze_audio(path)
    l = a["loudness_full_file"]
    lufs, tp = l.get("integrated_lufs"), l.get("true_peak_dbtp")
    notes = []
    if lufs is not None:
        notes.append(f"{lufs} LUFS; plataformas de streaming costumam normalizar perto de -14 LUFS")
    if tp is not None and tp > -1.0:
        notes.append(f"true peak {tp} dBTP acima de -1 dBTP (risco de distorção na conversão)")
    if a["crest_factor_db"] < 8:
        notes.append("limitação/compressão forte (crest factor baixo)")
    return {"loudness": l, "crest_factor_db": a["crest_factor_db"], "peak_dbfs": a["peak_dbfs"],
            "clipping_regions": a["clipping"]["region_count"], "notes": notes}


def _tempo_map(onset: np.ndarray, duration: float) -> list[dict]:
    """Trechos de andamento: a grade de batidas segue o andamento local e só mudanças sustentadas viram trecho novo."""
    import librosa
    local = librosa.feature.tempo(onset_envelope=onset, sr=SR, hop_length=HOP, aggregate=None, ac_size=6.0)
    _, frames = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP, bpm=local, trim=False)
    beats = librosa.frames_to_time(frames, sr=SR, hop_length=HOP)
    if len(beats) < 9:
        return []
    bpm = 60 / np.diff(beats)
    k = 4  # média de um compasso para cada lado: tira o serrilhado da grade de quadros
    smooth = np.array([np.median(bpm[max(0, i - k):i + k + 1]) for i in range(len(bpm))])
    cuts, ref = [0], smooth[0]
    for i in range(1, len(smooth)):
        ahead = smooth[i:i + k]
        if len(ahead) == k and np.all(np.abs(ahead / ref - 1) > .035) and i - cuts[-1] >= k:
            cuts.append(i)
            ref = float(np.median(ahead))
        elif i - cuts[-1] < 2 * k:
            ref = float(np.median(smooth[cuts[-1]:i + 1]))
    rate = lambda a, b: 60 / float(np.polyfit(np.arange(b + 1 - a), beats[a:b + 1], 1)[0])  # a reta usa todas as batidas do trecho
    ends = [*cuts[1:], len(smooth)]
    i = 1
    while i < len(cuts):  # medidos por inteiro, trechos vizinhos iguais são o mesmo andamento
        if ends[i] - cuts[i] < 4 or abs(rate(cuts[i], ends[i]) / rate(cuts[i - 1], ends[i - 1]) - 1) < .03:
            ends[i - 1] = ends.pop(i)
            cuts.pop(i)
        else:
            i += 1
    out = []
    for a, b in zip(cuts, ends):
        out.append({"start": round(float(beats[a]) if a else 0.0, 3), "end": round(float(beats[b]) if b < len(smooth) else duration, 3),
                    "bpm": round(rate(a, b), 1), "beats": b - a})
    return out


def _melody(y: np.ndarray, min_note: float = .09) -> list[dict]:
    """Notas da voz principal (monofônica) por pYIN, separadas por mudança de altura e por novo ataque."""
    import librosa
    f0, voiced, prob = librosa.pyin(y, fmin=65, fmax=1600, sr=SR, hop_length=HOP, frame_length=2048)
    attacks = set(librosa.onset.onset_detect(y=y, sr=SR, hop_length=HOP).tolist())
    level = librosa.feature.rms(y=y, hop_length=HOP)[0]
    floor = max(1e-4, float(level.max()) * .03)
    pitch = np.where(voiced & (level[:len(f0)] > floor), np.round(librosa.hz_to_midi(np.nan_to_num(f0, nan=440.0))), -1)
    notes, i, step = [], 0, HOP / SR
    while i < len(pitch):
        j = i + 1
        while j < len(pitch) and pitch[j] == pitch[i] and not (j in attacks and j - i > 3):
            j += 1
        if pitch[i] > 0 and (j - i) * step >= min_note:
            notes.append({"start": round(i * step, 3), "end": round(j * step, 3), "midi": int(pitch[i]), "note": f"{NOTES[int(pitch[i]) % 12]}{int(pitch[i]) // 12 - 1}",
                          "velocity": int(np.clip(40 + 87 * level[i:j].max() / (level.max() + 1e-9), 1, 127)), "confidence": round(float(np.nanmean(prob[i:j])), 2)})
        i = j
    return notes


def analyze_music_detail(path: str, start: float = 0.0, duration: float = 180.0) -> dict:
    """Andamento variável, melodia principal, transientes e dinâmica por trecho. Complementa analyze_music."""
    p = safe_path(path)
    if not get_metadata(str(p))["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")
    if start < 0 or not 1 <= duration <= 600:
        raise OmniError("start deve ser >= 0 e duration entre 1 e 600 s.")

    @uses_librosa
    def compute(_a: Path) -> dict:
        import librosa
        y = audio_samples(p, SR, 1, start, duration)
        if len(y) < SR:
            raise OmniError("Trecho curto demais.")
        total = len(y) / SR
        harmonic, percussive = librosa.effects.hpss(y)
        onset = librosa.onset.onset_strength(y=percussive, sr=SR, hop_length=HOP)
        tempo = _tempo_map(onset, total)
        frames = librosa.onset.onset_detect(onset_envelope=onset, sr=SR, hop_length=HOP, backtrack=False)
        peak = float(onset.max() or 1)
        spec = np.abs(librosa.stft(y, n_fft=2048, hop_length=HOP)) ** 2
        hz = librosa.fft_frequencies(sr=SR, n_fft=2048)
        kind = lambda f: ("grave", "médio", "agudo")[int(np.argmax([spec[(hz >= a) & (hz < b), f].sum() * w for a, b, w in ((20, 200, 1), (200, 3000, 1.5), (3000, 11000, 6))]))]
        hits = [{"time": round(start + float(f) * HOP / SR, 3), "strength": round(float(onset[f]) / peak, 2), "band": kind(min(int(f) + 1, spec.shape[1] - 1))}
                for f in frames if onset[f] > peak * .08]
        db = lambda z: round(float(20 * np.log10(np.sqrt(np.mean(z ** 2)) + 1e-9)), 1)
        win = [y[i:i + 3 * SR] for i in range(0, len(y) - SR, 3 * SR)]
        moving = max((t["bpm"] for t in tempo), default=0) / max(min((t["bpm"] for t in tempo), default=1), 1) > 1.035
        return {"range": [start, round(start + total, 3)], "tempo_map": [{**t, "start": round(t["start"] + start, 3), "end": round(t["end"] + start, 3)} for t in tempo],
                "variable_tempo": moving, "melody": [{**n, "start": round(n["start"] + start, 3), "end": round(n["end"] + start, 3)} for n in _melody(harmonic)][:1500],
                "transients": hits[:2000], "transients_per_second": round(len(hits) / total, 2),
                "dynamics": {"rms_db_every_3s": [db(w) for w in win], "range_db": round(max(map(db, win)) - min(map(db, win)), 1) if win else 0},
                "note": "Melodia é a linha mais forte e só vale para uma voz por vez; em mixagem densa, separe as fontes antes."}

    return cached(p, "music_detail", {"start": start, "duration": duration}, compute)[0]


def melody_to_midi(path: str, start: float = 0.0, duration: float = 180.0) -> dict:
    """Transcreve a melodia principal para MIDI aproximado, com o mapa de andamento quando ele varia."""
    d = analyze_music_detail(path, start, duration)
    if not d["melody"]:
        raise OmniError("Nenhuma melodia monofônica detectada nesse trecho.")
    out = audio.export_dir(safe_path(path)) / f"melodia_{start:g}_{duration:g}.mid"
    tempo = [(t["start"] - start, t["bpm"]) for t in d["tempo_map"]] or [(0.0, 120.0)]
    _midi(out, tempo[0][1], [(n["start"] - start, n["end"] - start, [n["midi"]]) for n in d["melody"]], tempo, [n["velocity"] for n in d["melody"]])
    return {"midi": str(out), "notes": len(d["melody"]), "tempo_map": d["tempo_map"], "warning": d["note"]}


def _midi(path: Path, bpm: float, events: list[tuple[float, float, list[int]]], tempo: list[tuple[float, float]] | None = None,
          velocity: list[int] | None = None) -> None:
    tpq = 480
    tempo = tempo or [(0.0, bpm)]

    def tick(t: float) -> int:
        total = 0.0
        for i, (at, b) in enumerate(tempo):
            stop = tempo[i + 1][0] if i + 1 < len(tempo) else float("inf")
            total += max(0.0, min(t, stop) - at) * b / 60
        return round(total * tpq)

    msgs = [(tick(at), 0, b"\xff\x51\x03" + int(60_000_000 / b).to_bytes(3, "big")) for at, b in tempo]
    for k, (start, end, pitches) in enumerate(events):
        for n in pitches:
            msgs.append((tick(start), 2, bytes([0x90, n, velocity[k] if velocity else 80])))
            msgs.append((max(tick(end), tick(start) + 1), 1, bytes([0x80, n, 0])))
    msgs.sort()

    def vlq(v: int) -> bytes:
        out = [v & 0x7F]
        while v := v >> 7:
            out.append((v & 0x7F) | 0x80)
        return bytes(reversed(out))

    track, last = b"", 0
    for at, _, data in msgs:
        track += vlq(at - last) + data
        last = at
    track += vlq(0) + b"\xff\x2f\x00"
    path.write_bytes(b"MThd" + struct.pack(">IHHH", 6, 0, 1, tpq) + b"MTrk"
                     + struct.pack(">I", len(track)) + track)


def export_reaper(path: str) -> dict:
    """Marcadores CSV, ReaScript (tempo + regiões) e MIDI estimado dos acordes."""
    p = safe_path(path)
    m = analyze_music(str(p))
    out = audio.export_dir(p)
    bpm = m["tempo"]["bpm"] or 120.0
    with (out / "reaper_markers.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["#", "Name", "Start", "End", "Length"])
        for i, s in enumerate(m["structure"], 1):
            w.writerow([f"R{i}", s.get("role_guess") or s["label"], s["start"], s["end"],
                        round(s["end"] - s["start"], 3)])
    lua = ["-- Gerado pelo OmniVision: tempo e regiões (estimativas)",
           f"reaper.SetCurrentBPM(0, {bpm}, true)"]
    for s in m["structure"]:
        name = (s.get("role_guess") or s["label"]).replace("\\", "").replace('"', "")
        lua.append(f'reaper.AddProjectMarker2(0, true, {s["start"]}, {s["end"]}, "{name}", -1, 0)')
    lua.append("reaper.UpdateArrange()")
    (out / "reaper_import.lua").write_text("\n".join(lua) + "\n", encoding="utf-8")
    events = []
    for c in m["chords"]:
        root = c["chord"][:2] if c["chord"][1:2] == "#" else c["chord"][:1]
        ivs = CHORDS[c["chord"][len(root):]]
        events.append((c["start"], c["end"], [48 + NOTES.index(root) + i for i in ivs]))
    _midi(out / "chords_estimate.mid", bpm, events)
    return {"markers_csv": str(out / "reaper_markers.csv"), "reascript": str(out / "reaper_import.lua"),
            "midi": str(out / "chords_estimate.mid"), "bpm": bpm, "key": m["key"]["key"]}
