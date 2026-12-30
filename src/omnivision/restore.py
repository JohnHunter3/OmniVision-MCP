"""Restauração conservadora de um trecho de áudio: clipping leve, ruído de fundo e nível.

Mede antes, aplica só o que a medida pede, mede depois e descarta o passo que não melhorou. Fora do intervalo
as amostras não mudam, a saída é sempre um arquivo novo e o que foi perdido não é reconstruído.
"""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np

from . import projects
from .audio import export_dir
from .core import OmniError, config, content_id, digest, ffmpeg_input, heavy_slot, run, safe_output, safe_path, tool
from .media import get_metadata

STEPS = ("declip", "denoise", "level")
CLIP_MIN, CLIP_MAX = 0.05, 8.0  # % de amostras achatadas: abaixo não há o que fazer, acima a perda é grande
SNR_CLEAN = 35.0  # dB: acima disso não se reduz ruído
LEVEL_OFF = 3.0  # dB de diferença para o restante do arquivo


def _db(x: float) -> float:
    return float(20 * np.log10(x + 1e-9))


def _flat(y: np.ndarray) -> np.ndarray:
    """Marca amostras em patamar no pico do trecho (3 ou mais seguidas do mesmo lado)."""
    mark = np.zeros(y.shape, bool)
    for ch in range(y.shape[1]):
        x = y[:, ch]
        peak = np.abs(x).max()
        if peak < 0.02:
            continue
        for side in (x >= peak * 0.999, x <= -peak * 0.999):
            run3 = side[2:] & side[1:-1] & side[:-2]
            for k in range(3):
                mark[k:k + len(run3), ch] |= run3
    return mark


def _frames(y: np.ndarray, sr: int) -> tuple[np.ndarray, np.ndarray]:
    mono, n = y.mean(axis=1), int(sr * 0.02)
    f = mono[:len(mono) // n * n].reshape(-1, n)
    return f, np.sqrt((f ** 2).mean(axis=1))


def _active(rms: np.ndarray) -> float | None:
    """Nível dos quadros com conteúdo (a 25 dB do mais forte)."""
    if not len(rms) or rms.max() < 1e-4:
        return None
    return _db(float(np.sqrt((rms[rms > rms.max() * 0.056] ** 2).mean())))


def _measure(y: np.ndarray, sr: int, context: float | None) -> dict:
    frames, rms = _frames(y, sr)
    if len(rms) < 10:
        raise OmniError("Trecho curto demais para medir (mínimo de 0,2 s).")
    quiet = frames[rms <= np.percentile(rms, 10)]
    power = np.abs(np.fft.rfft(quiet * np.hanning(quiet.shape[1]), axis=1)) ** 2 + 1e-20
    hz = np.fft.rfftfreq(quiet.shape[1], 1 / sr)
    power = power[:, (hz >= 100) & (hz <= 8000)]  # AAC/MP3 cortam os agudos: fora daí o ruído pareceria tonal
    flatness = float(np.median(np.exp(np.log(power).mean(axis=1)) / power.mean(axis=1)))
    noise, level = _db(float(np.percentile(rms, 5))), _active(rms)
    speech = _db(float(np.percentile(rms, 95)))
    return {"clipped_pct": round(100 * float(_flat(y).mean()), 3), "noise_db": round(noise, 1),
            "snr_db": round(speech - noise, 1), "noise_flatness": round(flatness, 2),
            "level_db": None if level is None else round(level, 1), "peak_db": round(_db(float(np.abs(y).max())), 1),
            "level_offset_db": None if level is None or context is None else round(level - context, 1)}


def _read(p: Path, start: float, end: float | None) -> tuple[np.ndarray, int, int, int, float | None]:
    """(amostras n×canais, taxa, início e fim em amostras, nível do restante)."""
    meta = get_metadata(str(p))
    if not meta["audio_tracks"]:
        raise OmniError("Arquivo sem trilha de áudio.")
    if meta["duration_s"] > 1800:
        raise OmniError("Restauração limitada a 30 minutos por arquivo.")
    stream = meta["audio_tracks"][0]
    sr, channels = int(stream.get("sample_rate") or 48000), int(stream.get("channels") or 2)
    raw = run([tool("ffmpeg"), "-v", "error", "-nostdin", *ffmpeg_input(p), "-map", "0:a:0", "-ac", str(channels),
               "-ar", str(sr), "-f", "f32le", "-"]).stdout
    y = np.frombuffer(raw, np.float32).reshape(-1, channels).copy()
    a = max(0, round(start * sr))
    b = len(y) if end is None else min(len(y), round(end * sr))
    if not 0 <= a < b:
        raise OmniError(f"Intervalo inválido (duração {len(y) / sr:.2f} s).")
    rest = np.concatenate([y[:a], y[b:]])
    context = _active(_frames(rest, sr)[1]) if len(rest) >= sr // 2 else None
    return y, sr, a, b, context


def inspect_audio_damage(path: str, start: float = 0.0, end: float | None = None) -> dict:
    """Mede clipping, ruído de fundo e nível de um trecho, comparado ao restante do arquivo. Não altera nada."""
    y, sr, a, b, context = _read(safe_path(path), start, end)
    return {"start": round(a / sr, 3), "end": round(b / sr, 3), "sample_rate": sr, "channels": y.shape[1],
            **_measure(y[a:b], sr, context)}


def _lag(before: np.ndarray, after: np.ndarray, limit: int) -> int:
    """Atraso em amostras (0 a limit) que o filtro introduziu, por correlação."""
    a, b = before.mean(axis=1), after.mean(axis=1)
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(b, n) * np.conj(np.fft.rfft(a, n)), n)
    return int(np.argmax(corr[:limit + 1]))


def _ffilter(part: np.ndarray, sr: int, chain: str, work: Path) -> np.ndarray:
    import soundfile as sf
    src, out = work.with_suffix(".in.wav"), work.with_suffix(".out.wav")
    try:
        sf.write(src, np.pad(part, ((0, sr // 10), (0, 0))), sr, "FLOAT")
        run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(src), "-af", chain, "-c:a", "pcm_f32le",
             str(out)])
        got = sf.read(out, dtype="float32", always_2d=True)[0]
    finally:
        src.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
    lag = _lag(part, got, sr // 10)  # o afftdn atrasa a saída (25 ms); sem compensar, o trecho sai fora do lugar
    fixed = part.copy()
    n = min(len(got) - lag, len(part))
    fixed[:n] = got[lag:lag + n]
    return fixed


def restore_audio(path: str, start: float = 0.0, end: float | None = None, steps: list[str] | None = None,
                  project: str = "") -> dict:
    """Restaura um trecho (declip leve, redução de ruído, nível) em arquivo novo, com medida antes e depois."""
    import soundfile as sf
    steps = list(steps or STEPS)
    if set(steps) - set(STEPS):
        raise OmniError(f"steps aceita: {', '.join(STEPS)}")
    p = safe_path(path)
    began = time.monotonic()
    y, sr, a, b, context = _read(p, start, end)
    pad = min(a, sr // 2)  # margem para os filtros estabilizarem
    part = y[a - pad:min(len(y), b + sr // 2)].copy()
    region = slice(pad, pad + b - a)
    before = _measure(part[region], sr, context)
    now, applied, rejected = before, [], []
    stem = f"{p.stem[:40]}_restaurado_{digest([content_id(p), a, b, steps])[:8]}"
    out = projects.out_file(project, "editable", f"{stem}.wav") if project else export_dir(p) / f"{stem}.wav"
    safe_output(out)
    work = config().cache_dir / f"restore_{digest([str(out)])}"
    work.parent.mkdir(parents=True, exist_ok=True)

    with heavy_slot():
        if "declip" in steps and before["clipped_pct"] > CLIP_MIN:
            if before["clipped_pct"] > CLIP_MAX:
                rejected.append({"step": "declip", "reason": f"{before['clipped_pct']}% achatado: perda grande demais "
                                                              "para recuperar; regrave ou use outra fonte"})
            else:
                got = _ffilter(part, sr, "adeclip=window=55:overlap=75:arorder=8:threshold=2", work)
                after = _measure(got[region], sr, context)
                if after["clipped_pct"] <= before["clipped_pct"] * 0.5:
                    part, now = got, after
                    applied.append({"step": "declip", "method": "adeclip",
                                    "nature": "amostras achatadas são interpoladas (estimativa, não o original)"})
                else:
                    rejected.append({"step": "declip", "reason": "o filtro não reduziu o patamar"})
        if "denoise" in steps and now["snr_db"] < SNR_CLEAN and now["noise_db"] > -70:
            if now["noise_flatness"] < 0.2:
                rejected.append({"step": "denoise", "reason": "o fundo mais baixo é tonal (música ou fala contínua), "
                                                              "não ruído"})
            else:
                nr = 12  # o padrão do afftdn; acima disso a voz começa a soar metálica
                nf = float(np.clip(now["noise_db"], -80, -20))
                got = _ffilter(part, sr, f"afftdn=nr={nr}:nf={nf:.1f}", work)
                after = _measure(got[region], sr, context)
                lost = (now["level_db"] or 0) - (after["level_db"] or 0)
                if now["noise_db"] - after["noise_db"] >= 3 and lost <= 2:
                    part, now = got, after
                    applied.append({"step": "denoise", "method": "afftdn", "reduction_db": nr, "noise_floor_db": nf})
                else:
                    rejected.append({"step": "denoise", "reason": "ganho pequeno ou perda de nível do conteúdo"})
        gain = 0.0
        if "level" in steps and now["level_offset_db"] is not None and abs(now["level_offset_db"]) > LEVEL_OFF:
            gain = float(np.clip(-now["level_offset_db"], -12, 12))
        if applied or gain:
            peak = float(np.abs(part[region]).max()) * 10 ** (gain / 20)
            if peak > 0.89:  # teto de -1 dBFS
                gain -= _db(peak) - _db(0.89)
        if gain:
            part = part * np.float32(10 ** (gain / 20))
            now = _measure(part[region], sr, context)
            applied.append({"step": "level", "gain_db": round(gain, 2)})

    result = {"original": str(p), "start": round(a / sr, 3), "end": round(b / sr, 3), "before": before,
              "after": now, "applied": applied, "rejected": rejected, "path": None,
              "limits": "conteúdo perdido não é recuperado; inteligibilidade e timbre pedem escuta humana"}
    if not applied:
        result["note"] = "nada aplicado: a medida não pede correção segura"
    else:
        fade = min(int(sr * 0.02), (b - a) // 4)
        mix = np.ones((b - a, 1), np.float32)
        mix[:fade, 0] = np.linspace(0, 1, fade)
        mix[-fade:, 0] = np.linspace(1, 0, fade)
        y[a:b] = y[a:b] * (1 - mix) + part[region] * mix
        sf.write(out, y, sr, "FLOAT")
        result["path"] = str(out)
        if get_metadata(str(p)).get("video"):
            video = safe_output(out.with_name(f"{out.stem}{p.suffix.lower()}"))
            run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", *ffmpeg_input(p), "-i", str(out), "-map", "0:v:0",
                 "-map", "1:a:0", "-map_metadata", "0", "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", str(video)])
            result["video"] = str(video)
            result["video_note"] = "imagem copiada sem recodificar; o áudio inteiro foi recodificado em AAC"
    result["cost_s_per_min"] = round((time.monotonic() - began) / (len(y) / sr / 60), 2)
    return result
