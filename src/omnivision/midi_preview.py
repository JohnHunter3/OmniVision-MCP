"""Prévia técnica de um MIDI em WAV: síntese própria e simples em numpy, sem banco de sons.

Serve para conferir notas, ritmo, forma e alinhamento das faixas sem estúdio. Não é produção musical: os timbres são
ondas sintéticas e não representam instrumento nem gênero algum.
"""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

from . import projects
from .core import OmniError, report, safe_path
from .music_studio import _place

MAX_BYTES, MAX_SECONDS, MAX_NOTES, PEAK = 5_000_000, 900, 100_000, 0.89  # pico ≈ -1 dBFS
NOTICE = "Prévia técnica com síntese simples: serve para conferir notas e arranjo, não é produção, mixagem nem master."


def read_midi(path: Path) -> tuple[list[tuple[str, list]], float]:
    """Faixas com notas [(início s, fim s, canal, nota, força)] e a duração em segundos (maior fim de pista)."""
    data = Path(path).read_bytes()
    bad = OmniError(f"MIDI inválido ou não suportado: {path}")
    if len(data) < 14 or data[:4] != b"MThd" or data[4:8] != b"\0\0\0\x06" or int.from_bytes(data[8:10], "big") > 1:
        raise bad
    tpq = int.from_bytes(data[12:14], "big")
    if not 0 < tpq < 0x8000:  # divisão SMPTE não é suportada
        raise bad
    tracks, tempos, last, pos = [], {0: 500_000}, 0, 14
    try:
        while pos < len(data):
            kind, size = data[pos:pos + 4], int.from_bytes(data[pos + 4:pos + 8], "big")
            body, pos = data[pos + 8:pos + 8 + size], pos + 8 + size
            if len(body) != size:
                raise bad
            if kind != b"MTrk":
                continue
            i, tick, status, name, held, notes = 0, 0, 0, "", {}, []

            def number() -> int:
                nonlocal i
                value = 0
                for _ in range(4):
                    byte = body[i]
                    i += 1
                    value = value << 7 | byte & 0x7F
                    if byte < 0x80:
                        return value
                raise bad

            while i < len(body):
                tick += number()
                if body[i] >= 0x80:
                    status = body[i]
                    i += 1
                if status == 0xFF or status in (0xF0, 0xF7):
                    meta = -1
                    if status == 0xFF:
                        meta = body[i]
                        i += 1
                    length = number()
                    chunk, i = body[i:i + length], i + length
                    if meta == 0x03:
                        name = chunk.decode("utf-8", "replace")
                    elif meta == 0x51:
                        tempos[tick] = int.from_bytes(chunk, "big")
                    status = 0  # meta e sysex encerram o status corrente
                    continue
                if not 0x80 <= status < 0xF0:
                    raise bad
                op, channel = status & 0xF0, status & 0x0F
                first, second = body[i], body[i + 1] if op not in (0xC0, 0xD0) else 0
                i += 1 if op in (0xC0, 0xD0) else 2
                if op == 0x90 and second:
                    held.setdefault((channel, first), []).append((tick, second))
                elif op in (0x80, 0x90) and held.get((channel, first)):
                    start, velocity = held[channel, first].pop(0)
                    notes.append((start, tick, channel, first, velocity))
            last = max(last, tick)
            if notes:
                label = name or f"faixa {len(tracks) + 1}"
                if label in {n for n, _ in tracks}:  # o resultado usa o nome como chave
                    label = f"{label} {len(tracks) + 1}"
                tracks.append((label, sorted(notes)))
            if sum(len(n) for _, n in tracks) > MAX_NOTES:
                raise OmniError(f"MIDI com mais de {MAX_NOTES} notas: longo demais para uma prévia.")
    except IndexError:
        raise bad from None

    marks = sorted(tempos.items())

    def seconds(tick: int) -> float:
        total = 0.0
        for k, (at, us) in enumerate(marks):
            stop = marks[k + 1][0] if k + 1 < len(marks) else tick
            total += max(0, min(tick, stop) - at) * us / 1e6 / tpq
        return total

    return [(name, [(seconds(a), seconds(b), c, p, v) for a, b, c, p, v in notes]) for name, notes in tracks], seconds(last)


def _drum(pitch: int, rate: int) -> np.ndarray:
    length = {35: .25, 36: .25, 38: .18, 39: .14, 40: .18, 42: .05, 44: .05, 46: .22}.get(pitch, .12)
    t = np.arange(int(length * rate)) / rate
    fade = np.exp(-5 * t / length)
    if pitch in (35, 36):  # bumbo: seno que desce
        return np.sin(2 * np.pi * (45 * t + 110 * .03 * (1 - np.exp(-t / .03)))) * fade
    noise = np.random.default_rng(pitch).uniform(-1, 1, len(t))
    if pitch in (42, 44, 46):  # chimbal: ruído sem os graves
        return np.diff(noise, prepend=0) * .25 * fade
    return (noise * .5 + np.sin(2 * np.pi * 185 * t) * .3) * fade


# timbre sintético -> (harmônicos, ataque s, decaimento, ganho); por padrão o papel da faixa escolhe o seu
TIMBRES = {"grave": ((1, .25), .005, .8, .8), "sustentado": ((1, .2), .12, .15, .25), "sino": ((1, 0, .3), .008, 1.0, .5),
           "dedilhado": ((1, .4, .2), .005, 1.8, .3), "suave": ((1,), .03, .6, .4), "pluck": ((1, .5, .33, .25), .002, 4.0, .35),
           "orgao": ((1, .5, 0, .25), .02, .05, .2)}
ROLE_TIMBRE = {"808": "grave", "baixo": "grave", "pad": "sustentado", "textura": "sustentado", "melodia": "sino"}


def _tone(timbre: str, pitch: int, length: int, rate: int) -> np.ndarray:
    t = np.arange(length) / rate
    phase = 2 * np.pi * 440 * 2 ** ((pitch - 69) / 12) * t
    harmonics, attack, decay, gain = TIMBRES[timbre]
    wav = sum(amp * np.sin(k * phase) for k, amp in enumerate(harmonics, 1) if amp)
    ramp = max(1, min(int(attack * rate), length // 2))
    release = max(1, min(int(.02 * rate), length // 2))
    env = np.exp(-decay * t)
    env[:ramp] *= np.linspace(0, 1, ramp)
    env[-release:] *= np.linspace(1, 0, release)
    return wav * env * gain


def _render(role: str, notes: list, total: int, rate: int, timbre: str = "") -> np.ndarray:
    timbre = timbre or ROLE_TIMBRE.get(role, "dedilhado")
    out = np.zeros(total, dtype=np.float32)
    for start, end, channel, pitch, velocity in notes:
        a = int(round(start * rate))
        if a >= total:
            continue
        sound = _drum(pitch, rate) if channel == 9 else _tone(timbre, pitch, max(2, int(round((end - start) * rate))), rate)
        sound = sound[:total - a]
        out[a:a + len(sound)] += (sound * (velocity / 127)).astype(np.float32)
    return out


def _save(path: Path, samples: np.ndarray, rate: int) -> str:
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(np.round(np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return str(path)


def preview_midi(midi: str, stems: bool = False, sample_rate: int = 44100, project: str = "", name: str = "") -> dict:
    """Prévia TÉCNICA (não é produção): MIDI -> WAV mono com síntese simples, sem estúdio. stems=True grava uma faixa por pista, alinhadas."""
    if not 22050 <= sample_rate <= 48000:
        raise OmniError("sample_rate deve ficar entre 22050 e 48000.")
    source = safe_path(midi, {".mid", ".midi"})
    if source.stat().st_size > MAX_BYTES:
        raise OmniError("Arquivo MIDI grande demais para uma prévia.")
    tracks, seconds = read_midi(source)
    if not tracks:
        raise OmniError("O MIDI não tem nenhuma nota.")
    if seconds > MAX_SECONDS:
        raise OmniError(f"MIDI com {seconds:.0f} s: a prévia vai até {MAX_SECONDS} s.")
    total = int(round(seconds * sample_rate))
    out = _place(project, "previews", f"{projects.slug(name or f'{source.stem}_previa')}.wav")

    mix, loudest = np.zeros(total, dtype=np.float32), 0.0
    for k, (role, notes) in enumerate(tracks):
        report(0.7 * k / len(tracks), f"prévia: {role}")
        part = _render(role, notes, total, sample_rate)
        loudest = max(loudest, float(np.abs(part).max(initial=0)))
        mix += part
    # um único ganho para tudo: as faixas somadas reproduzem a mixagem e nenhuma estoura
    loudest = max(loudest, float(np.abs(mix).max(initial=0)))
    gain = PEAK / loudest if loudest else 0.0
    result = {"audio": _save(out, mix * gain, sample_rate), "preview": True, "notice": NOTICE, "seconds": round(total / sample_rate, 3),
              "sample_rate": sample_rate, "channels": 1, "tracks": {role: len(notes) for role, notes in tracks}}
    if stems:
        result["stems"] = {}
        for k, (role, notes) in enumerate(tracks):
            report(0.7 + 0.3 * k / len(tracks), f"faixa: {role}")
            target = _place(project, "previews", f"{out.stem}_{k + 1}_{projects.slug(role)}.wav")
            result["stems"][role] = _save(target, _render(role, notes, total, sample_rate) * gain, sample_rate)
    return result
