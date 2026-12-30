"""Teoria musical mínima para compor sem o SONORA: a interface que `bridges/composer.py` espera em `C`.

Implementação própria e menor que a do SONORA. Com o SONORA instalado, a teoria dele continua sendo usada.
"""

from __future__ import annotations

import re
import struct
from pathlib import Path

import numpy as np

NOTE_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
QUALITIES = {"": (0, 4, 7), "m": (0, 3, 7), "5": (0, 7), "7": (0, 4, 7, 10), "maj7": (0, 4, 7, 11), "m7": (0, 3, 7, 10),
             "m9": (0, 3, 7, 10, 14), "maj9": (0, 4, 7, 11, 14), "9": (0, 4, 7, 10, 14), "add9": (0, 4, 7, 14), "madd9": (0, 3, 7, 14),
             "sus2": (0, 2, 7), "sus4": (0, 5, 7), "7sus4": (0, 5, 7, 10), "5add9": (0, 7, 14), "10add9": (0, 4, 7, 14),
             "10sus4": (0, 5, 7), "6": (0, 4, 7, 9), "m6": (0, 3, 7, 9), "dim": (0, 3, 6), "aug": (0, 4, 8)}
MODES = {"maior": (0, 2, 4, 5, 7, 9, 11), "menor": (0, 2, 3, 5, 7, 8, 10), "menor harmonica": (0, 2, 3, 5, 7, 8, 11),
         "dorico": (0, 2, 3, 5, 7, 9, 10), "frigio": (0, 1, 3, 5, 7, 8, 10), "lidio": (0, 2, 4, 6, 7, 9, 11),
         "mixolidio": (0, 2, 4, 5, 7, 9, 10), "penta menor": (0, 3, 5, 7, 10), "penta maior": (0, 2, 4, 7, 9), "blues": (0, 3, 5, 6, 7, 10)}
# 16 semicolcheias por compasso; maiúscula é forte, minúscula é fraca
GROOVES = {"half_time": {"K": "K.....k...K.....", "S": "........S.......", "H": "H.h.H.h.H.h.H.h."},
           "drill": {"K": "K.....k....k....", "S": "........S.....s.", "H": "H..h..h.H..h..h."},
           "boom_bap": {"K": "K......k..K.....", "S": "....S.......S...", "H": "H.h.H.h.H.h.H.h."},
           "rnb": {"K": "K.......k.K.....", "S": "....S.......S...", "H": "hhHhhhHhhhHhhhHh"},
           "tamborzao": {"K": "K..k..K...K.....", "S": "......S.......S.", "H": "H.h.H.h.H.h.H.h."},
           "rock": {"K": "K.......K.k.....", "S": "....S.......S...", "H": "H.h.H.h.H.h.H.h."}}
DRUMS = {"K": 36, "S": 38, "C": 39, "H": 42, "O": 46, "R": 37, "P": 63}


def pc(name: str) -> int:
    return (NOTE_PC[name[0]] + name.count("#") - name[1:].count("b")) % 12


def chord(text: str) -> dict:
    m = re.fullmatch(r"([A-G][#b]?)([^/]*)(?:/([A-G][#b]?))?", text.strip())
    if not m or m[2] not in QUALITIES:
        raise ValueError(f"acorde desconhecido: {text}")
    root = pc(m[1])
    return {"nome": text, "raiz": root, "baixo": pc(m[3] or m[1]), "intervalos": QUALITIES[m[2]], "classes": sorted({(root + i) % 12 for i in QUALITIES[m[2]]})}


def chords(text: str) -> list:
    return [chord(x) for x in re.split(r"[\s|]+", text.strip()) if x]


def scale(root, mode: str, lo: int = 0, hi: int = 127) -> list[int]:
    base = pc(root) if isinstance(root, str) else root
    return [n for n in range(lo, hi + 1) if (n - base) % 12 in MODES[mode]]


def lead(progression: list, lo: int = 52, hi: int = 76, voices: int = 4) -> list[list[int]]:
    """Cada voz vai para a nota do acorde seguinte mais perto de onde estava."""
    out, previous = [], None
    for c in progression:
        order = sorted(c["intervalos"], key=lambda i: (i % 12 == 7, i % 12 == 0))  # a quinta e a tônica saem primeiro
        classes = [(c["raiz"] + i) % 12 for i in order[:voices]]
        anchors = previous or [lo + (hi - lo) * (k + 1) // (len(classes) + 1) for k in range(len(classes))]
        notes: list[int] = []
        for k, cls in enumerate(classes):
            target = anchors[min(k, len(anchors) - 1)]
            options = [n for n in range(lo, hi + 1) if n % 12 == cls and n not in notes]
            notes.append(min(options, key=lambda n: (abs(n - target), n)))
        previous = sorted(notes)
        out.append(previous)
    return out


def groove(name, bars: int = 1, q: float = 0, vel: int = 104, skip: tuple = ()) -> list:
    pattern = GROOVES[name] if isinstance(name, str) else name
    hits = [(q + bar * 4 + i / 4, 0.2, DRUMS[drum], vel if step.isupper() else int(vel * 0.7))
            for bar in range(bars) for drum, line in pattern.items() if drum not in skip for i, step in enumerate(line) if step != "."]
    return sorted(hits)


def roll(q: float, length: float, hits: int, note: int = 42, v0: int = 48, v1: int = 92) -> list:
    return [(q + length * i / hits, length / hits * 0.9, note, int(v0 + (v1 - v0) * i / max(hits - 1, 1))) for i in range(hits)]


def place(motif: list, notes: list[int], anchor: int, q: float = 0, vel: int = 88) -> list:
    """(início, duração, grau) vira nota da escala em torno de `anchor`."""
    home = min(range(len(notes)), key=lambda i: abs(notes[i] - anchor))
    return [(q + at, dur, notes[max(0, min(len(notes) - 1, home + degree))], vel) for at, dur, degree in motif]


def develop(motif: list, how: str, k: int = 1) -> list:
    if how == "sequencia":
        return [(at, d, g + int(k)) for at, d, g in motif]
    if how == "inversao":
        pivot = motif[0][2]
        return [(at, d, pivot - (g - pivot)) for at, d, g in motif]
    if how == "fragmento":
        head = [n for n in motif if n[0] < 4]
        return head + [(at + 4, d, g) for at, d, g in head]
    if how == "deslocar":
        return [(at + float(k), d, g) for at, d, g in motif if at + float(k) < 8]
    if how == "resposta":
        return [*motif[:-1], (motif[-1][0], motif[-1][1], 0)]
    return motif


def fit(notes: list, progression: list, bar: int = 4, strong: tuple = (0, 2)) -> list:
    """Nos tempos fortes a melodia vai para a nota do acorde mais próxima."""
    out = []
    for at, dur, pitch, vel in notes:
        if any(abs(at % bar - s) < 0.01 for s in strong):
            classes = progression[int(at // bar) % len(progression)]["classes"]
            pitch = min((pitch + d for d in range(-6, 7) if (pitch + d) % 12 in classes), key=lambda n: (abs(n - pitch), n), default=pitch)
        out.append((at, dur, pitch, vel))
    return out


def humanize(notes: list, style: str = "piano", bpm: float = 120, seed: int = 1, phrase: int = 8) -> list:
    rng = np.random.default_rng(seed)
    jitter = {"grade": 0.0, "hats": 0.005}.get(style, 0.012) * bpm / 60
    return [(max(0.0, at + float(rng.normal(0, jitter)) if jitter else at), dur, pitch, int(np.clip(vel + rng.integers(-5, 6), 1, 127)))
            for at, dur, pitch, vel in notes]


def _varlen(value: int) -> bytes:
    out = [value & 0x7F]
    while value := value >> 7:
        out.append(value & 0x7F | 0x80)
    return bytes(reversed(out))


def write_midi(composition: dict, path: Path, tpq: int = 480) -> int:
    """SMF formato 1: andamento na primeira pista, uma pista por papel, bateria no canal 10.

    Nota repetida antes do fim da anterior encurta a anterior (senão o note off dela cortaria a nova). Com `bars`, todas as
    pistas terminam no fim do último compasso."""
    end = int(composition.get("bars", 0) * 4 * tpq)

    def track(events: list[tuple[int, bytes]]) -> bytes:
        data, last = bytearray(), 0
        for tick, message in sorted(events, key=lambda e: (e[0], e[1][0] & 0xF0 == 0x90)):  # desliga antes de ligar
            data += _varlen(tick - last) + message
            last = tick
        data += _varlen(max(0, end - last)) + b"\xff\x2f\x00"
        return b"MTrk" + struct.pack(">I", len(data)) + bytes(data)

    tempo = [(0, b"\xff\x51\x03" + int(60_000_000 / composition["bpm"]).to_bytes(3, "big"))]
    tracks, total, channel = [track(tempo)], 0, 0
    for name, notes in composition["tracks"].items():
        if name == "bateria":
            ch = 9
        else:
            ch, channel = channel, (channel + 2 if channel == 8 else channel + 1)
        label = name.encode()
        events = [(0, b"\xff\x03" + _varlen(len(label)) + label)]
        spans = {}  # (nota, início) -> (fim, força); no mesmo instante fica a última
        for at, dur, pitch, vel in notes:
            on = int(round(at * tpq))
            spans[pitch, on] = (max(int(round((at + dur) * tpq)), on + 1), vel)
        order = sorted(spans)
        for (pitch, on), following in zip(order, [*order[1:], (None, 0)]):
            off, vel = spans[pitch, on]
            if following[0] == pitch:
                off = min(off, following[1])
            events += [(on, bytes((0x90 | ch, pitch, vel))), (off, bytes((0x80 | ch, pitch, 0)))]
        tracks.append(track(events))
        total += len(spans)
    Path(path).write_bytes(b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), tpq) + b"".join(tracks))
    return total
