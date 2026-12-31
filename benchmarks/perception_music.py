"""Análise musical contra gabarito sintetizado aqui mesmo (material original, só numpy).

Uso: PYTHONPATH=src python benchmarks/perception_music.py [dev|holdout|fresh|all] [--json ARQ]
`dev` serve para ajustar; `holdout` só para conferir depois. Tolerâncias fixadas antes da primeira medição.
`fresh` só tem casos de oitava de tempo (TEMPO) e foi medido uma vez, depois de a regra congelar.
O `holdout` de oitava foi olhado uma vez para corrigir o four-on-floor; só `fresh` é inédito.
Critério de oitava, fixado antes do ajuste: (1) nenhum andamento lento verdadeiro pode ser dobrado;
(2) recuperar o máximo de 140-175 BPM; (3) andamentos médios não mudam; (4) onde o som é o mesmo nas duas
leituras ("igual*"), o resultado é informativo, mas a alternativa tem de ser oferecida.
O caso denso é só informativo: a melodia extraída é uma linha, não separação polifônica.
"""

from __future__ import annotations

import json
import os
import struct
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np

SR = 44100
TOL = {"bpm_rel": .02, "attack_s": .05, "note_s": .08, "boundary_s": 2.0,
       "chords": .75, "attacks_f": .85, "melody_f": .8, "ambiguous_confidence": .6}
PC = {n: i for i, n in enumerate("C C# D D# E F F# G G# A A# B".split())}


def _hz(midi: float) -> float:
    return 440.0 * 2 ** ((midi - 69) / 12)


def _tone(midi: int, dur: float, harmonics=(1, .5, .25, .12), decay: float = 0.0) -> np.ndarray:
    t = np.arange(int(dur * SR)) / SR
    y = sum(a * np.sin(2 * np.pi * _hz(midi) * (k + 1) * t) for k, a in enumerate(harmonics))
    env = np.minimum(1, t / .008) * np.minimum(1, (dur - t) / .02) * np.exp(-decay * t)
    return (y * env).astype(np.float64)


def _drum(kind: str, rng: np.random.Generator) -> np.ndarray:
    t = np.arange(int(.18 * SR)) / SR
    if kind == "kick":
        return np.sin(2 * np.pi * (50 * t + 2.5 * (1 - np.exp(-t * 40)))) * np.exp(-t * 22)
    noise = rng.standard_normal(len(t))
    if kind == "snare":
        return (noise * .6 + np.sin(2 * np.pi * 190 * t) * .5) * np.exp(-t * 28)
    return np.diff(noise, prepend=0.0) * np.exp(-t * 90) * .5


def _add(buf: np.ndarray, at: float, y: np.ndarray, gain: float) -> None:
    i = int(at * SR)
    y = y[: max(0, len(buf) - i)]
    buf[i:i + len(y)] += y * gain


def _write(path: Path, y: np.ndarray) -> str:
    y = y / (np.abs(y).max() + 1e-9) * .8
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((y * 32767).astype("<i2").tobytes())
    return str(path)


def _triad(symbol: str) -> list[int]:
    minor = symbol.endswith("m")
    root = 48 + PC[symbol.removesuffix("m")]
    return [root, root + (3 if minor else 4), root + 7]


def song(bpm: float, chords: list[str], bars: int, rng, drums: str = "back", hats: bool = True,
         harmonics=(1, .5, .25, .12)) -> tuple[np.ndarray, list[tuple[float, float, str]]]:
    beat = 60 / bpm
    buf = np.zeros(int(bars * 4 * beat * SR) + SR // 2)
    truth = []
    for bar in range(bars):
        name = chords[bar % len(chords)]
        t0 = bar * 4 * beat
        truth.append((t0, t0 + 4 * beat, name))
        for n in _triad(name):
            _add(buf, t0, _tone(n + 12, 4 * beat * .98, harmonics), .12)
        for b in range(4):
            _add(buf, t0 + b * beat, _tone(_triad(name)[0] - 12, beat * .8, (1, .4), 3), .25)
            kind = ("kick" if b % 2 == 0 else "snare") if drums == "back" else "kick"
            _add(buf, t0 + b * beat, _drum(kind, rng), .8 if b == 0 else .6)
            if hats:
                _add(buf, t0 + (b + .5) * beat, _drum("hat", rng), .2)
    return buf, truth


def melody(pitches: list[int], lengths: list[float], harmonics, gap: float = .03, decay: float = 1.0):
    at, parts, truth = .3, [], []
    for midi, length in zip(pitches, lengths):
        parts.append((at, _tone(midi, length - gap, harmonics, decay)))
        truth.append((at, at + length - gap, midi))
        at += length
    buf = np.zeros(int((at + .5) * SR))
    for start, y in parts:
        _add(buf, start, y, .5)
    return buf, truth


def attacks(times: list[float], rng, total: float) -> np.ndarray:
    buf = np.zeros(int(total * SR))
    kinds = ("kick", "snare", "hat")
    for i, t in enumerate(times):
        _add(buf, t, _drum(kinds[i % 3], rng), 1.0 if i % 3 != 2 else .7)
    return buf


def sections(bpm: float, a: list[str], b: list[str], order: str, rng, bars: int = 8):
    parts, bounds, t = [], [], 0.0
    for letter in order:
        if letter == "A":
            y, _ = song(bpm, a, bars, rng, hats=False, harmonics=(1, .3))
            y = y * .55
        else:
            y, _ = song(bpm, b, bars, rng, harmonics=(1, .8, .7, .6, .5, .4))
        y = y[: int(bars * 4 * 60 / bpm * SR)]
        parts.append(y)
        t += len(y) / SR
        bounds.append(t)
    return np.concatenate(parts), bounds[:-1]


SETS = {
    "dev": {
        "seed": 11,
        # nome: (bpm, progressão, tom)
        "songs": {"s70": (70, ["C", "F", "G", "C"], "C maior"), "s92": (92, ["Am", "Dm", "E", "Am"], "A menor"),
                  "s120": (120, ["G", "Em", "C", "D"], "G maior"), "s140": (140, ["Dm", "Gm", "A", "Dm"], "D menor")},
        "ambiguous": (100, ["C", "Am"], ("C maior", "A menor")),
        "attacks": [.5, 1.0, 1.25, 2.0, 2.4, 3.1, 3.5, 4.4, 5.0, 5.2, 6.1, 7.0, 7.33, 8.2, 9.0],
        "melody": ([60, 62, 64, 67, 65, 64, 62, 60, 67, 69, 71, 72], [.5, .5, .5, .75, .25, .5, .5, .75, .5, .5, .5, 1.0], (1, .4, .2)),
        "repeated": ([69, 69, 69, 72, 72, 67], [.4, .4, .4, .6, .6, .8], (1, .5, .3, .2)),
        "structure": (110, ["C", "G", "Am", "F"], ["Dm", "Bm", "E", "A"], "ABA"),
    },
    "holdout": {
        "seed": 97,
        "songs": {"s70": (70, ["Em", "C", "D", "Em"], "E menor"), "s84": (84, ["F", "Dm", "A#", "C"], "F maior"),
                  "s132": (132, ["Bm", "Em", "F#", "Bm"], "B menor"), "s140": (140, ["D", "Bm", "G", "A"], "D maior"),
                  "s160": (160, ["A", "D", "E", "A"], "A maior"), "s104": (104, ["Cm", "Fm", "G", "Cm"], "C menor")},
        "ambiguous": (88, ["G", "Em"], ("G maior", "E menor")),
        "attacks": [.3, .9, 1.6, 1.82, 2.7, 3.0, 3.9, 4.1, 4.95, 5.6, 6.5, 6.68, 7.9, 8.4],
        "melody": ([55, 58, 62, 63, 70, 69, 65, 62, 58, 57, 55], [.4, .6, .3, .3, .8, .4, .4, .6, .35, .35, .9], (1, .2, .5, .1)),
        "repeated": ([76, 76, 74, 74, 74, 79], [.5, .5, .3, .3, .3, .7], (1, .6, .2)),
        "structure": (96, ["D", "A", "Bm", "G"], ["Fm", "C#", "D#", "Cm"], "AABA"),
    },
}


_BACK = [(0, "kick", .8), (1, "snare", .6), (2, "kick", .6), (3, "snare", .6)]
_HAT8 = [(b + .5, "hat", .2) for b in range(4)]
_EIGHTHS = [b / 2 for b in range(8)]
# padrão: (bateria por compasso, posições do baixo), em tempos
PATTERNS = {
    "back": (_BACK + _HAT8, [0, 1, 2, 3]),
    "nohat": (_BACK, [0, 1, 2, 3]),
    "four": ([(b, "kick", .7) for b in range(4)] + _HAT8, [0, 1, 2, 3]),
    "hat16": (_BACK + [(b / 4, "hat", .25) for b in range(16)], [0, 1, 2, 3]),
    "bass8": (_BACK + _HAT8, _EIGHTHS),
    "sync": (_BACK + _HAT8 + [(2.5, "kick", .6)], [0, 1.5, 2, 3]),
    "ghost": (_BACK + _HAT8 + [(1.75, "snare", .15), (3.5, "snare", .2)], [0, 2]),
    "boombap": ([(0, "kick", .8), (.75, "kick", .4), (1, "snare", .7), (2.5, "kick", .7), (3, "snare", .7)]
                + [(b / 2, "hat", .3) for b in range(8)], [0, .75, 2.5]),
    "ballad": ([(0, "kick", .6), (2, "snare", .5)], _EIGHTHS),
    "shaker": (_BACK + [(b / 4, "hat", .5 if b % 2 else .3) for b in range(16)], [0, 2]),
    "syncbusy": (_BACK + _HAT8 + [(.5, "kick", .5), (2.5, "kick", .6), (3.5, "snare", .4)], _EIGHTHS),
    # som idêntico ao "back" no dobro do andamento
    "double": ([(b / 2, "kick" if b % 2 == 0 else "snare", .7) for b in range(8)] + [(b / 2 + .25, "hat", .2) for b in range(8)], _EIGHTHS),
}
TEMPO = {
    "dev": (5, [(70, "back"), (70, "bass8"), (75, "sync"), (80, "hat16"), (85, "nohat"), (65, "ballad"), (72, "boombap"),
                (92, "back"), (120, "four"), (140, "back"), (140, "four"), (150, "nohat"), (160, "back"), (170, "bass8"),
                (78, "double")]),
    "holdout": (41, [(68, "ghost"), (74, "hat16"), (78, "boombap"), (82, "bass8"), (86, "sync"), (70, "nohat"),
                     (100, "back"), (128, "four"), (144, "nohat"), (152, "back"), (164, "four"), (174, "sync"), (72, "double")]),
    "fresh": (233, [(63, "shaker"), (67, "syncbusy"), (73, "ghost"), (77, "ballad"), (83, "shaker"), (88, "syncbusy"),
                    (108, "ghost"), (124, "shaker"), (136, "ghost"), (146, "four"), (156, "boombap"), (168, "back"),
                    (172, "nohat"), (80, "double")]),
}


def groove(bpm: float, pattern: str, rng) -> np.ndarray:
    drums, bass = PATTERNS[pattern]
    beat = 60 / bpm
    bars = max(8, round(24 * bpm / 240))
    buf = np.zeros(int(bars * 4 * beat * SR) + SR // 2)
    roots = [int(x) for x in rng.permutation([0, 2, 5, 7, 9])[:4]]
    for bar in range(bars):
        t0, root = bar * 4 * beat, 48 + roots[bar % 4]
        for n in (root, root + 4, root + 7):
            _add(buf, t0, _tone(n + 12, 4 * beat * .98), .12)
        for at in bass:
            _add(buf, t0 + at * beat, _tone(root - 12, beat * (.4 if len(bass) > 4 else .7), (1, .4), 3), .25)
        for at, kind, gain in drums:
            _add(buf, t0 + at * beat, _drum(kind, rng), gain)
    return buf


def build_tempo(root: Path, which: str) -> list[dict]:
    seed, cases = TEMPO[which]
    rng = np.random.default_rng(seed)
    root.mkdir(parents=True, exist_ok=True)
    return [{"name": f"{p}{bpm}", "bpm": bpm, "pattern": p, "path": _write(root / f"{which}_t{bpm}{p}.wav", groove(bpm, p, rng))}
            for bpm, p in cases]


def build(root: Path, which: str) -> dict:
    spec = SETS[which]
    rng = np.random.default_rng(spec["seed"])
    root.mkdir(parents=True, exist_ok=True)
    out: dict = {"songs": {}}
    for name, (bpm, prog, key) in spec["songs"].items():
        y, chords = song(bpm, prog, 8 if bpm < 100 else 12, rng)
        out["songs"][name] = {"path": _write(root / f"{which}_{name}.wav", y), "bpm": bpm, "key": key, "chords": chords}
    bpm, prog, keys = spec["ambiguous"]
    out["ambiguous"] = {"path": _write(root / f"{which}_amb.wav", song(bpm, prog, 8, rng)[0]), "keys": keys}
    times = spec["attacks"]
    out["attacks"] = {"path": _write(root / f"{which}_att.wav", attacks(times, rng, times[-1] + 1)), "times": times}
    for name in ("melody", "repeated"):
        y, notes = melody(*spec[name])
        out[name] = {"path": _write(root / f"{which}_{name}.wav", y), "notes": notes}
    bpm, a, b, order = spec["structure"]
    y, bounds = sections(bpm, a, b, order, rng)
    out["structure"] = {"path": _write(root / f"{which}_form.wav", y), "bounds": bounds, "order": order}
    # denso: acordes, baixo, bateria e uma linha aguda ao mesmo tempo
    y, _ = song(116, ["C", "Am", "F", "G"], 8, rng, harmonics=(1, .7, .5, .4, .3))
    line, notes = melody(spec["melody"][0] * 2, spec["melody"][1] * 2, (1, .4, .2))
    n = min(len(y), len(line))
    out["dense"] = {"path": _write(root / f"{which}_dense.wav", y[:n] + line[:n] * .6),
                    "notes": [x for x in notes if x[1] < n / SR], "bpm": 116, "key": "C maior"}
    return out


def f_measure(found: list, truth: list, match) -> float:
    free = list(range(len(found)))
    hit = 0
    for t in truth:
        k = next((i for i in free if match(found[i], t)), None)
        if k is not None:
            free.remove(k)
            hit += 1
    return 2 * hit / (len(found) + len(truth)) if found or truth else 1.0


def read_midi(path: str) -> list[tuple[float, float, int]]:
    """Leitor do SMF de uma trilha que o melody_to_midi grava, em segundos."""
    data = Path(path).read_bytes()
    tpq = struct.unpack(">H", data[12:14])[0]
    i, tick, now, spb, on, notes = 22, 0, 0.0, .5, {}, []
    while i < len(data):
        delta = 0
        while True:
            byte = data[i]
            i += 1
            delta = delta << 7 | byte & 0x7F
            if not byte & 0x80:
                break
        now += delta / tpq * spb
        tick += delta
        status = data[i]
        if status == 0xFF:
            kind, size = data[i + 1], data[i + 2]
            if kind == 0x51:
                spb = int.from_bytes(data[i + 3:i + 3 + size], "big") / 1e6
            i += 3 + size
        else:
            if status == 0x90:
                on[data[i + 1]] = now
            else:
                notes.append((on.pop(data[i + 1]), now, data[i + 1]))
            i += 3
    return sorted(notes)


def chord_accuracy(found: list[dict], truth: list[tuple[float, float, str]]) -> float:
    total = good = 0
    for start, end, name in truth:
        for t in np.arange(start + .05, end, .1):
            total += 1
            good += any(c["start"] <= t < c["end"] and c["chord"] == name for c in found)
    return good / total


def _note(found, truth) -> bool:
    return found[2] == truth[2] and abs(found[0] - truth[0]) <= TOL["note_s"]


def evaluate(which: str, root: Path) -> list[tuple[str, str, object, bool | None]]:
    """(caso, métrica, medido, passou); passou=None é informativo."""
    from omnivision import music

    rows: list[tuple[str, str, object, bool | None]] = []
    for c in build_tempo(root, which):
        t = music.analyze_music(c["path"])["tempo"]
        right = lambda v: v is not None and abs(v / c["bpm"] - 1) <= TOL["bpm_rel"]
        if c["pattern"] == "double":
            offered = any(right(v) for v in [t["bpm"], t.get("alternative")])
            rows.append((c["name"], "oitava igual*", t["bpm"], None if offered else False))
        else:
            rows.append((c["name"], "oitava bpm", t["bpm"], right(t["bpm"])))
    if which not in SETS:
        return rows
    g = build(root, which)
    for name, s in g["songs"].items():
        r = music.analyze_music(s["path"])
        bpm = r["tempo"]["bpm"]
        rows.append((name, "bpm", bpm, bpm is not None and abs(bpm / s["bpm"] - 1) <= TOL["bpm_rel"]))
        rows.append((name, "tom", r["key"]["key"], r["key"]["key"] == s["key"]))
        acc = chord_accuracy(r["chords"], s["chords"])
        rows.append((name, "acordes", round(acc, 2), acc >= TOL["chords"]))
    a = music.analyze_music(g["ambiguous"]["path"])["key"]
    rows.append(("ambíguo", "tom/confiança", f"{a['key']} {a['confidence']}",
                 a["key"] in g["ambiguous"]["keys"] and a["confidence"] <= TOL["ambiguous_confidence"]))

    s = g["attacks"]
    hits = [h["time"] for h in music.analyze_music_detail(s["path"])["transients"]]
    f = f_measure(hits, s["times"], lambda x, t: abs(x - t) <= TOL["attack_s"])
    rows.append(("ataques", "F", round(f, 2), f >= TOL["attacks_f"]))

    for name in ("melody", "repeated"):
        s = g[name]
        found = [(n["start"], n["end"], n["midi"]) for n in music.analyze_music_detail(s["path"])["melody"]]
        f = f_measure(found, s["notes"], _note)
        rows.append((name, "notas F", round(f, 2), f >= TOL["melody_f"]))
        try:
            found = read_midi(music.melody_to_midi(s["path"])["midi"])
        except music.OmniError:
            found = []
        f = f_measure(found, s["notes"], _note)
        rows.append((name, "MIDI F", round(f, 2), f >= TOL["melody_f"]))

    s = g["structure"]
    found = music.analyze_music(s["path"])["structure"]
    cuts = [x["start"] for x in found[1:]]
    near = lambda x, t: abs(x - t) <= TOL["boundary_s"]
    f = f_measure(cuts, s["bounds"], near)
    recall = sum(any(near(c, t) for c in cuts) for t in s["bounds"]) / len(s["bounds"])
    rows.append(("estrutura", "fronteiras F/recall", f"{f:.2f}/{recall:.2f}", recall >= .99 and f >= .6))
    edges = [0.0, *s["bounds"], found[-1]["end"]]
    labels = [next(x["label"] for x in found if x["start"] <= (u + v) / 2 < x["end"]) for u, v in zip(edges, edges[1:])]
    same = all((labels[i] == labels[j]) == (s["order"][i] == s["order"][j])
               for i in range(len(labels)) for j in range(i))
    rows.append(("estrutura", "rótulos", "".join(labels), same))

    s = g["dense"]
    r = music.analyze_music(s["path"])
    found = [(n["start"], n["end"], n["midi"]) for n in music.analyze_music_detail(s["path"])["melody"]]
    rows.append(("denso", "bpm", r["tempo"]["bpm"], None))
    rows.append(("denso", "tom", r["key"]["key"], None))
    rows.append(("denso", "linha F (não polifônico)", round(f_measure(found, s["notes"], _note), 2), None))
    return rows


def main() -> None:
    args = sys.argv[1:]
    dump = args[args.index("--json") + 1] if "--json" in args else None
    which = args[0] if args and args[0] in TEMPO else None
    with tempfile.TemporaryDirectory() as tmp:
        for var in ("XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
            os.environ[var] = str(Path(tmp) / var)
        os.environ["OMNIVISION_ALLOWED_DIRS"] = tmp
        os.environ["OMNIVISION_STUDIO_DIR"] = str(Path(tmp) / "studio")
        result = {}
        for name in [which] if which else list(TEMPO):
            rows = evaluate(name, Path(tmp) / "audio")
            result[name] = rows
            scored = [r for r in rows if r[3] is not None]
            print(f"== {name}: {sum(r[3] for r in scored)}/{len(scored)}")
            for case, metric, value, ok in rows:
                print(f"  {case:10} {metric:26} {value!s:18} {'info' if ok is None else 'ok' if ok else 'FALHA'}")
        if dump:
            Path(dump).write_text(json.dumps(result, ensure_ascii=False, indent=1, default=float), encoding="utf-8")


if __name__ == "__main__":
    main()
