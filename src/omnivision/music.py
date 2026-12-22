"""BPM, tom, acordes, compasso, estrutura, mixagem e exportação para REAPER/MIDI."""

from __future__ import annotations

import csv
import struct
from pathlib import Path

import numpy as np

from . import audio
from .core import OmniError, cached, safe_path
from .media import audio_samples, get_metadata

NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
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


def analyze_music(path: str) -> dict:
    p = safe_path(path)
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")

    def compute(_a: Path) -> dict:
        import librosa
        y = audio_samples(p, SR, 1, 0.0, 900.0)
        duration = len(y) / SR
        harmonic, percussive = librosa.effects.hpss(y)
        chroma = librosa.feature.chroma_cqt(y=harmonic, sr=SR, hop_length=HOP)
        onset = librosa.onset.onset_strength(y=percussive, sr=SR, hop_length=HOP)
        tempo, beats = librosa.beat.beat_track(onset_envelope=onset, sr=SR, hop_length=HOP)
        tempo = float(np.atleast_1d(tempo)[0])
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


def _midi(path: Path, bpm: float, events: list[tuple[float, float, list[int]]]) -> None:
    tpq = 480
    msgs = []
    for start, end, pitches in events:
        for n in pitches:
            msgs.append((int(start * bpm / 60 * tpq), 1, n, 80))
            msgs.append((int(end * bpm / 60 * tpq), 0, n, 0))
    msgs.sort()

    def vlq(v: int) -> bytes:
        out = [v & 0x7F]
        while v := v >> 7:
            out.append((v & 0x7F) | 0x80)
        return bytes(reversed(out))

    track = vlq(0) + b"\xff\x51\x03" + int(60_000_000 / bpm).to_bytes(3, "big")
    last = 0
    for tick, on, note, vel in msgs:
        track += vlq(tick - last) + bytes([0x90 if on else 0x80, note, vel])
        last = tick
    track += vlq(0) + b"\xff\x2f\x00"
    path.write_bytes(b"MThd" + struct.pack(">IHHH", 6, 0, 1, tpq) + b"MTrk"
                     + struct.pack(">I", len(track)) + track)


def export_reaper(path: str) -> dict:
    """Marcadores CSV, ReaScript (tempo + regiões) e MIDI estimado dos acordes."""
    p = safe_path(path)
    m = analyze_music(str(p))
    out = audio.export_dir(p)
    bpm = m["tempo"]["bpm"] or 120.0
    with (out / "reaper_markers.csv").open("w", newline="") as fh:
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
    (out / "reaper_import.lua").write_text("\n".join(lua) + "\n")
    events = []
    for c in m["chords"]:
        root = c["chord"][:2] if c["chord"][1:2] == "#" else c["chord"][:1]
        ivs = CHORDS[c["chord"][len(root):]]
        events.append((c["start"], c["end"], [48 + NOTES.index(root) + i for i in ivs]))
    _midi(out / "chords_estimate.mid", bpm, events)
    return {"markers_csv": str(out / "reaper_markers.csv"), "reascript": str(out / "reaper_import.lua"),
            "midi": str(out / "chords_estimate.mid"), "bpm": bpm, "key": m["key"]["key"]}
