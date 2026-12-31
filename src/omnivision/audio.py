"""Medições acústicas, voz/música/eventos, exportações e separação de fontes."""

from __future__ import annotations

import os
import re
import shutil
from functools import lru_cache
from pathlib import Path

import numpy as np

from . import host
from .core import OmniError, cached, config, ffmpeg_input, heavy_slot, run, safe_path, tool
from .media import audio_samples, fmt_time, get_metadata, iter_frames
from .models import path_of, require


def _db(x: float) -> float:
    return round(float(20 * np.log10(max(x, 1e-9))), 2)


def _source(path: str):
    p = safe_path(path)
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")
    return p, meta


def _runs(mask: np.ndarray, hop_s: float, min_s: float) -> list[dict]:
    edges = np.flatnonzero(np.diff(np.r_[0, mask.astype(np.int8), 0]))
    return [{"start": round(a * hop_s, 3), "end": round(b * hop_s, 3)}
            for a, b in zip(edges[::2], edges[1::2]) if (b - a) * hop_s >= min_s]


def measure_av_sync(path: str, max_offset: float = 0.5) -> dict:
    """Atraso entre imagem e som em mídia com marcadores (claquete, palma ou par clarão+bipe).

    Positivo: o som chega depois da imagem. Precisão de um quadro. Sem marcadores, não mede.
    """
    p, meta = _source(path)
    if not meta.get("video"):
        raise OmniError("Arquivo sem vídeo: não há com o que comparar o som.")
    flashes, previous = [], None
    for t, frame in iter_frames(p, 64):
        level = float(frame.mean())
        if previous is not None and level - previous > 40:
            flashes.append(float(t))
        previous = level
    rate = 8000
    samples = np.abs(audio_samples(p, rate))
    hop = rate // 200  # 5 ms
    envelope = samples[: len(samples) // hop * hop].reshape(-1, hop).max(axis=1)
    loud = envelope > max(0.05, float(envelope.max(initial=0)) * 0.3)
    onsets = [i * hop / rate for i in range(len(loud)) if loud[i] and (i == 0 or not loud[i - 20:i].any())]
    pairs = []
    for flash in flashes:
        near = min(onsets, key=lambda o: abs(o - flash), default=None)
        if near is not None and abs(near - flash) <= max_offset:
            pairs.append((flash, near - flash))
    if not pairs:
        raise OmniError("Não achei um clarão acompanhado de som (claquete, palma ou bipe): sem marcadores não dá para medir.")
    times, offsets = np.array([a for a, _ in pairs]), np.array([b for _, b in pairs])
    drift = float(np.polyfit(times, offsets, 1)[0]) * 60_000 if len(pairs) >= 3 and np.ptp(times) >= 2 else None
    third = max(1, len(pairs) // 3)
    start, middle, end = (float(np.median(x)) for x in (offsets[:third], offsets[third:-third] if len(pairs) > 2 * third else offsets, offsets[-third:]))
    median = float(np.median(offsets))
    drifting = drift is not None and abs(end - start) > 0.04
    return {"pairs": len(pairs), "offset_s": round(median, 3), "start_s": round(start, 3), "middle_s": round(middle, 3),
            "end_s": round(end, 3), "drift_ms_per_min": None if drift is None else round(drift, 1),
            "audio": "no tempo" if abs(median) <= 0.04 else "atrasado" if median > 0 else "adiantado",
            "correction_s": round(-median, 3),
            "note": "Há deriva: um deslocamento fixo não resolve; corrija a velocidade do áudio." if drifting
                    else "Desloque o áudio por correction_s. Precisão de um quadro."}


def loudness(path: str) -> dict:
    """EBU R128 (LUFS, LRA, true peak) medido pelo ffmpeg."""
    p, _ = _source(path)

    def compute(_a: Path) -> dict:
        r = run([tool("ffmpeg"), "-nostdin", "-hide_banner", "-nostats", *ffmpeg_input(p), "-map",
                 "0:a:0", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"])
        text = r.stderr.decode(errors="replace")
        text = text[text.rfind("Summary:"):]
        out = {}
        for key, pattern in (("integrated_lufs", r"I:\s+(-?[\d.]+) LUFS"),
                             ("loudness_range_lu", r"LRA:\s+(-?[\d.]+) LU"),
                             ("true_peak_dbtp", r"Peak:\s+(-?[\d.]+|-inf) dBFS")):
            if m := re.search(pattern, text):
                out[key] = None if m.group(1) == "-inf" else float(m.group(1))
        return out

    return cached(p, "loudness", {}, compute)[0]


def analyze_audio(path: str, start: float = 0.0, end: float | None = None,
                  silence_db: float = -45.0, min_silence: float = 0.4) -> dict:
    p, meta = _source(path)

    def compute(_a: Path) -> dict:
        rate = 44100
        channels = min(2, meta["audio_tracks"][0].get("channels") or 1)
        y = audio_samples(p, rate, channels, start, end)
        y2 = y.reshape(len(y), -1)
        mono = y2.mean(axis=1)
        hop = 2048
        n = max(1, len(mono) // hop)
        frames = mono[: n * hop].reshape(n, hop) if len(mono) >= hop else mono[None, :]
        rms = np.sqrt((frames**2).mean(axis=1))
        rms_db = 20 * np.log10(np.maximum(rms, 1e-9))
        hop_s = hop / rate
        peak = float(np.abs(y2).max())
        total_rms = float(np.sqrt((mono**2).mean()))

        clip = (np.abs(y2) >= 0.999).any(axis=1)
        edges = np.flatnonzero(np.diff(np.r_[0, clip.astype(np.int8), 0]))
        clips = [(a, b) for a, b in zip(edges[::2], edges[1::2]) if b - a >= 3]

        silences = [{"start": s["start"] + start, "end": s["end"] + start}
                    for s in _runs(rms_db < silence_db, hop_s, min_silence)]

        win = np.hanning(frames.shape[1])
        power = np.zeros(frames.shape[1] // 2 + 1)
        for i in range(0, len(frames), 256):
            power += (np.abs(np.fft.rfft(frames[i:i + 256] * win, axis=1)) ** 2).sum(axis=0)
        freqs = np.fft.rfftfreq(frames.shape[1], 1 / rate)
        total = power.sum() + 1e-12
        bands = {name: round(float(power[(freqs >= lo) & (freqs < hi)].sum() / total * 100), 2)
                 for name, lo, hi in (("subgrave_20_60", 20, 60), ("grave_60_250", 60, 250),
                                      ("medio_grave_250_500", 250, 500), ("medio_500_2k", 500, 2000),
                                      ("presenca_2k_6k", 2000, 6000), ("brilho_6k_20k", 6000, 20000))}
        loud_idx = np.argsort(power[1:])[::-1] + 1
        dominant: list[float] = []
        for i in loud_idx:
            f = float(freqs[i])
            if all(abs(f - g) > max(30, g * 0.08) for g in dominant):
                dominant.append(round(f, 1))
            if len(dominant) == 5:
                break

        stereo = None
        if y2.shape[1] == 2:
            left, right = y2[:, 0], y2[:, 1]
            den = float(np.sqrt((left**2).sum() * (right**2).sum()))
            corr = float((left * right).sum() / den) if den > 0 else 1.0
            mid, side = (left + right) / 2, (left - right) / 2
            stereo = {"correlation": round(corr, 3),
                      "balance_db": round(_db(np.sqrt((left**2).mean())) - _db(np.sqrt((right**2).mean())), 2),
                      "side_to_mid_db": round(_db(np.sqrt((side**2).mean())) - _db(np.sqrt((mid**2).mean())), 2),
                      "phase_warning": corr < -0.2, "dual_mono": bool(np.abs(left - right).max() < 1e-4)}

        # mudanças bruscas: média de 1 s antes e depois
        k = max(1, int(1 / hop_s))
        jumps, i = [], k
        while i < len(rms_db) - k:
            before, after = float(rms_db[i - k:i].mean()), float(rms_db[i:i + k].mean())
            if abs(after - before) > 12 and max(before, after) > silence_db:
                jumps.append({"time": round(i * hop_s + start, 2), "change_db": round(after - before, 1)})
                i += k * 2
            else:
                i += 1

        floor = float(np.percentile(rms_db, 10))
        speech_level = float(np.percentile(rms_db, 90))
        step = max(1, len(rms_db) // 600)
        issues = []
        if clips:
            issues.append(f"clipping em {len(clips)} trecho(s)")
        if stereo and stereo["phase_warning"]:
            issues.append("possível problema de fase entre canais")
        if total_rms < 10 ** (-35 / 20):
            issues.append("volume muito baixo")
        if speech_level - floor < 15 and floor > -45:
            issues.append("piso de ruído alto ou material sem pausas")
        return {"duration_s": round(len(mono) / rate, 3), "sample_rate_analysis": rate,
                "rms_dbfs": _db(total_rms), "peak_dbfs": _db(peak),
                "crest_factor_db": round(_db(peak) - _db(total_rms), 2),
                "dynamic_spread_db": round(speech_level - floor, 2),
                "noise_floor_dbfs_est": round(floor, 2),
                "clipping": {"samples": int(clip.sum()), "regions": [
                    {"start": round(a / rate + start, 3), "end": round(b / rate + start, 3)}
                    for a, b in clips[:20]], "region_count": len(clips)},
                "silences": silences, "silence_threshold_db": silence_db,
                "spectrum_energy_pct": bands, "dominant_freqs_hz": dominant,
                "spectral_centroid_hz": round(float((freqs * power).sum() / total), 1),
                "stereo": stereo, "volume_jumps": jumps[:20], "issues": issues,
                "rms_series_db": [[round(i * hop_s + start, 2), round(float(rms_db[i:i + step].max()), 1)]
                                  for i in range(0, len(rms_db), step)]}

    params = {"s": start, "e": end, "db": silence_db, "min": min_silence}
    result = cached(p, "audio", params, compute)[0]
    return result | {"loudness_full_file": loudness(str(p))}


# ----------------------------------------------------------------------- voz e eventos
@lru_cache(maxsize=1)
def _vad_config():
    import sherpa_onnx
    cfg = sherpa_onnx.VadModelConfig()
    cfg.silero_vad.model = str(require("silero-vad"))
    cfg.silero_vad.threshold = 0.5
    cfg.silero_vad.min_silence_duration = 0.3
    cfg.silero_vad.min_speech_duration = 0.25
    cfg.silero_vad.max_speech_duration = 20
    cfg.sample_rate = 16000
    return cfg


def detect_speech(path: str) -> dict:
    p, _ = _source(path)
    require("silero-vad")

    def compute(_a: Path) -> dict:
        import sherpa_onnx
        y = audio_samples(p, 16000)
        cfg = _vad_config()
        vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=60)
        segs = []

        def drain():
            while not vad.empty():
                s = vad.front
                segs.append({"start": round(s.start / 16000, 3),
                             "end": round((s.start + len(s.samples)) / 16000, 3)})
                vad.pop()

        size = cfg.silero_vad.window_size
        for i in range(0, len(y) - size + 1, size):
            vad.accept_waveform(y[i:i + size])
            drain()
        vad.flush()
        drain()
        total = sum(s["end"] - s["start"] for s in segs)
        return {"segments": segs, "speech_seconds": round(total, 2),
                "speech_ratio": round(total * 16000 / max(1, len(y)), 3)}

    return cached(p, "vad", {}, compute)[0]


def classify_audio(path: str, window: float = 5.0) -> dict:
    """Rótulos AudioSet por janela (voz, música, instrumentos, efeitos, ambiente)."""
    p, _ = _source(path)
    model_dir = require("audio-tagger")
    window = float(np.clip(window, 1.0, 10.0))

    def compute(_a: Path) -> dict:
        import sherpa_onnx
        rate = 16000
        y = audio_samples(p, rate)
        labels = next(model_dir.glob("class_labels_indices.csv"))
        model = next(iter(sorted(model_dir.glob("model.int8.onnx")) or model_dir.glob("*.onnx")))
        with heavy_slot():
            tagger = sherpa_onnx.AudioTagging(sherpa_onnx.AudioTaggingConfig(
                model=sherpa_onnx.AudioTaggingModelConfig(ced=str(model), num_threads=config().threads),
                labels=str(labels), top_k=6))
            step = int(window * rate)
            windows = []
            for i in range(0, len(y), step):
                chunk = y[i:i + step]
                if len(chunk) < rate // 2 and windows:
                    break
                if np.sqrt((chunk**2).mean()) < 10 ** (-55 / 20):
                    events = [{"label": "Silence", "p": 1.0}]
                else:
                    stream = tagger.create_stream()
                    stream.accept_waveform(rate, chunk)
                    events = [{"label": e.name, "p": round(float(e.prob), 3)}
                              for e in tagger.compute(stream) if e.prob >= 0.08]
                windows.append({"start": round(i / rate, 2), "end": round((i + len(chunk)) / rate, 2),
                                "events": events})
            del tagger
        totals: dict[str, float] = {}
        for w in windows:
            for e in w["events"]:
                totals[e["label"]] = max(totals.get(e["label"], 0), e["p"])
        top = sorted(totals.items(), key=lambda x: -x[1])[:10]
        has = lambda *keys: any(any(k in e["label"] for k in keys) and e["p"] >= 0.25
                                for w in windows for e in w["events"])
        return {"windows": windows, "top_labels": [{"label": k, "max_p": v} for k, v in top],
                "speech_present": has("Speech", "Narration", "Conversation"),
                "music_present": has("Music", "Singing"),
                "note": "Probabilidades de um classificador; não são certeza."}

    return cached(p, "tags", {"w": window}, compute)[0]


def voice_music_balance(path: str) -> dict:
    """Compara o nível nos trechos com voz e sem voz (indício do equilíbrio voz/trilha)."""
    speech = detect_speech(path)["segments"]
    series = analyze_audio(path)["rms_series_db"]
    inside = [v for t, v in series if any(s["start"] <= t <= s["end"] for s in speech)]
    outside = [v for t, v in series if v > -55 and not any(s["start"] <= t <= s["end"] for s in speech)]
    if not inside or not outside:
        return {"available": False, "reason": "não há trechos com e sem voz para comparar"}
    diff = float(np.median(inside) - np.median(outside))
    return {"available": True, "voice_over_background_db": round(diff, 1),
            "hint": "trilha pode competir com a voz" if diff < 6 else "voz destacada em relação ao fundo",
            "method": "estimativa por níveis; sem separação de fontes"}


# ------------------------------------------------------------------------- exportações
def export_dir(path: Path) -> Path:
    from .core import content_id
    d = config().exports_dir / f"{path.stem[:40]}-{content_id(path)[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def extract_audio(path: str, fmt: str = "wav", start: float = 0.0, end: float | None = None) -> dict:
    p, _ = _source(path)
    codecs = {"wav": ["-c:a", "pcm_s24le"], "flac": ["-c:a", "flac"],
              "mp3": ["-c:a", "libmp3lame", "-q:a", "2"]}
    if fmt not in codecs:
        raise OmniError("Formato deve ser wav, flac ou mp3.")
    tag = "" if not start and end is None else f"_{int(start * 1000)}-{int((end or 0) * 1000)}"
    out = export_dir(p) / f"audio{tag}.{fmt}"
    seek = ["-ss", str(start)] + (["-t", str(end - start)] if end is not None else [])
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *seek, *ffmpeg_input(p), "-vn", "-map",
         "0:a:0", *codecs[fmt], str(out)])
    return {"path": str(out), "size_bytes": out.stat().st_size}


def render_audio_image(path: str, kind: str = "spectrogram") -> dict:
    p, _ = _source(path)
    filters = {"spectrogram": "showspectrumpic=s=1280x480:legend=1",
               "waveform": "showwavespic=s=1280x320:split_channels=1:colors=cyan|orange"}
    if kind not in filters:
        raise OmniError("kind deve ser spectrogram ou waveform.")

    def compute(art: Path) -> dict:
        out = art / f"{kind}.png"
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(p), "-filter_complex",
             f"[0:a:0]{filters[kind]}", "-frames:v", "1", "-update", "1", str(out)])
        img = host.read_image(out)
        if img is None:
            raise OmniError("Falha ao gerar imagem de áudio.")
        return {"path": str(out), "width": img.shape[1], "height": img.shape[0]}

    return cached(p, kind, {}, compute)[0]


def demucs_weights() -> bool:
    """Os pesos do htdemucs já estão no cache do torch? A ferramenta nunca os baixa."""
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    hub = Path(os.environ.get("TORCH_HOME") or Path(cache) / "torch") / "hub/checkpoints"
    return any(hub.glob("955717e8*.th"))


def separate_sources(path: str, stems: str = "2") -> dict:
    """Separação de fontes com Demucs (ambiente opcional instalado à parte)."""
    p, meta = _source(path)
    if stems not in ("2", "4"):
        raise OmniError("stems deve ser '2' (voz/instrumental) ou '4' (voz/bateria/baixo/outros).")
    venv = host.venv_python(config().data_dir / "demucs-venv")
    if not venv.is_file() or not demucs_weights():
        raise OmniError("Separação de fontes é opcional: rode 'omnivision models install demucs'.")
    if meta.get("duration_s", 0) > 1200:
        raise OmniError("Separação limitada a 20 minutos neste hardware; recorte com extract_audio.")

    def compute(art: Path) -> dict:
        from .core import gpu_usable
        wav = art / "input.wav"
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(p), "-vn", "-map", "0:a:0",
             "-ar", "44100", "-ac", "2", str(wav)])
        base = [str(venv), "-m", "demucs", "-n", "htdemucs", "--segment", "7", "-o", str(art / "out")]
        if stems == "2":
            base += ["--two-stems", "vocals"]
        with heavy_slot():
            device = "cuda" if gpu_usable() else "cpu"
            r = run([*base, "-d", device, str(wav)], check=False)
            if r.returncode != 0 and device == "cuda":
                device = "cpu"
                r = run([*base, "-d", device, str(wav)], check=False)
            if r.returncode != 0:
                raise OmniError("Demucs falhou: " + r.stderr.decode(errors="replace")[-400:])
        out = export_dir(p) / f"stems{stems}"
        shutil.rmtree(out, ignore_errors=True)
        shutil.move(str(next((art / "out").glob("*/input"))), out)
        shutil.rmtree(art / "out", ignore_errors=True)
        wav.unlink()
        return {"device": device, "stems": {f.stem: str(f) for f in sorted(out.glob("*.wav"))}}

    result, hit = cached(p, "stems", {"n": stems}, compute)
    if hit and not all(Path(f).is_file() for f in result["stems"].values()):
        raise OmniError("Stems em cache foram removidos; rode 'omnivision cache clean --all'.")
    return result


def report_markdown(path: str) -> dict:
    p, _ = _source(path)
    a, l = analyze_audio(str(p)), loudness(str(p))
    lines = [f"# Relatório de áudio: {p.name}", "", f"- Duração: {fmt_time(a['duration_s'])}",
             f"- LUFS integrado: {l.get('integrated_lufs')}", f"- True peak: {l.get('true_peak_dbtp')} dBTP",
             f"- RMS: {a['rms_dbfs']} dBFS | pico: {a['peak_dbfs']} dBFS",
             f"- Silêncios: {len(a['silences'])} | regiões com clipping: {a['clipping']['region_count']}",
             "", "## Energia por faixa (%)"]
    lines += [f"- {k}: {v}" for k, v in a["spectrum_energy_pct"].items()]
    lines += ["", "## Problemas", *([f"- {i}" for i in a["issues"]] or ["- nenhum detectado"])]
    out = export_dir(p) / "audio_report.md"
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"path": str(out)}


__all__ = ["analyze_audio", "classify_audio", "detect_speech", "extract_audio", "loudness",
           "path_of", "render_audio_image", "report_markdown", "separate_sources",
           "voice_music_balance"]
