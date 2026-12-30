"""Composição original por gênero. Um único compositor para os dois caminhos: a ponte do SONORA passa a teoria dele em `C`;
sem o SONORA, o OmniVision passa `omnivision.theory`. Não importa nada de nenhum dos dois (a ponte roda no Python do SONORA)."""

from __future__ import annotations

import unicodedata
import zlib

import numpy as np


def _norm(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", str(text).lower().strip()) if not unicodedata.combining(c))


NOTES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
CLAP4 = dict(C="....C.......C...", O="..O...O...O...O.", H="h.h.h.h.h.h.h.h.")
# receita por gênero: perfil do SONORA, modo, progressões (semitons da tônica + qualidade), bateria, balanço, toque da harmonia e do
# baixo, papéis com a busca de timbre, e o que não usar. É ponto de partida: tudo pode ser trocado no pedido.
GENRES = {
    "emo trap": ("emo trap", 142, "menor", ["0m9 8maj7 3maj7 10add9", "0m9 5m9 8maj9 7m7"], "half_time", 0, "arp", "kick",
                 {"harmonia": "guitarra eletrica limpa melancolica", "pad": "pad escuro ambiente", "melodia": "bell suave", "808": "808 profundo", "bateria": "=Kit Emo Trap|Kit Trap Moderno|Kit PluggnB|Kit Trap Dark"}),
    "trap": ("trap melodico", 140, "menor", ["0m 8 3 10", "0m7 8maj7 5m7 7m7"], "half_time", 0, "arp", "kick",
             {"harmonia": "pluck escuro", "melodia": "lead suave", "pad": "pad ambiente", "808": "808 longo", "bateria": "=Kit Trap Moderno|Kit Trap Dark|Kit Trap BR|Kit PluggnB|Kit Rage"}),
    "drill": ("drill", 142, "frigio", ["0m 1maj7 0m 10m", "0m 8maj7 1maj7 0m"], "drill", 0, "block", "kick",
              {"harmonia": "piano sombrio", "melodia": "=Violins Spiccato|Marcato Strings|Attack Strings|Violins Pizzicato", "808": "808 com slide", "bateria": "kit drill"}),
    "boom bap": ("boom bap", 90, "dorico", ["0m9 5 0m9 3maj7", "0m7 8maj7 5m7 10 "], "boom_bap", .32, "block", "groove",
                 {"harmonia": "rhodes quente", "melodia": "=Solo Sax|Tenor Sax|Muted Trumpet|Alto Sax", "baixo": "=Upright Bass|Electric Bass", "bateria": "kit boom bap"}),
    "r&b": ("r&b", 78, "menor", ["0m9 5m9 10 3maj9", "8maj9 7m7 0m9 3maj7"], "rnb", .18, "block", "groove",
            {"harmonia": "rhodes suave", "pad": "pad quente", "melodia": "guitarra eletrica limpa", "baixo": "baixo suave", "bateria": "kit rnb"}),
    "hip-hop": ("hip-hop", 94, "menor", ["0m7 8maj7 3maj7 10", "0m9 5m7 0m9 7m7"], "boom_bap", .2, "arp", "groove",
                {"harmonia": "teclado quente", "melodia": "=Muted Trumpet|Flute|Alto Sax|Clarinet", "baixo": "=Electric Bass|Upright Bass|Fretless Synth Bass", "bateria": "kit boom bap"}),
    "funk brasileiro": ("funk brasileiro", 135, "menor", ["0m 0m 8 7m", "0m 10 0m 8"], "tamborzao", 0, "stab", "kick",
                        {"harmonia": "=Brass Stabs|Buggy Brass|Toto Brass|Synth Brass", "melodia": "=Flute|Flute 1|Flute 2", "808": "808 curto", "bateria": "kit funk brasileiro"}),
    "phonk": ("phonk", 130, "frigio", ["0m 1 0m 10m", "0m 0m 8 1"], "half_time", 0, "stab", "kick",
              {"harmonia": "synth sujo escuro", "melodia": "=Phonk Cowbell", "808": "808 distorcido", "bateria": "kit phonk"}),
    "rock alternativo": ("rock alternativo", 118, "dorico", ["0sus2 5add9 10 3add9", "0m 10add9 5 5sus4"], "rock", 0, "strum", "eighths",
                         {"harmonia": "guitarra eletrica limpa", "melodia": "guitarra eletrica distorcida sustain longo", "baixo": "=Electric Bass|Growly Bass Clean", "bateria": "=Big Rusty Drums|Black Pearl Kit|Red Zeppelin Kit|Muldjord Kit"}),
    "pop": ("pop", 112, "maior", ["0add9 7 9m7 5maj7", "9m7 5maj7 0add9 7sus4"], "rock", 0, "block", "eighths",
            {"harmonia": "piano claro", "pad": "pad brilhante", "melodia": "pluck claro", "baixo": "baixo redondo", "bateria": "=Kit RnB|DRS Kit|Black Pearl Kit"}),
    "eletronica": ("edm", 126, "menor", ["0m 8maj7 3 10", "8 10 0m 3add9"], CLAP4, 0, "stab", "offbeat",
                   {"harmonia": "synth brilhante", "pad": "pad amplo", "melodia": "lead brilhante", "baixo": "baixo synth", "bateria": "kit house"}),
    "lo-fi": ("lo-fi", 78, "dorico", ["2m9 7 0maj7 9m7", "0maj9 9m9 2m9 7"], "boom_bap", .34, "block", "groove",
              {"harmonia": "teclado intimo", "melodia": "=Clarinet|Muted Trumpet|Flute|Alto Sax", "baixo": "=Upright Bass|Electric Bass|Surge Sub Bass", "textura": "textura", "bateria": "kit lo-fi"}),
    "cinematografica": ("cinematic", 84, "menor", ["0m 8 3 10", "0m 5m 8maj7 7sus4"], "", 0, "sustain", "drone",
                        {"harmonia": "=String Section Small|Cello Section|Viola Section|Low Strings", "pad": "pad profundo", "melodia": "=French Horn|Solo Cello|Solo Violin|Trumpet",
                         "baixo": "=Contrabass Arco|Double Bass|Low Strings", "percussao": "=Percussao Cinematografica"}),
    "ambient": ("ambient", 66, "lidio", ["0maj9 2add9 0maj9 9m9", "0add9 7sus4 9m9 5maj7"], "", 0, "sustain", "drone",
                {"harmonia": "pad ataque lento", "melodia": "bell suave ambiente", "textura": "textura", "baixo": "baixo sub"}),
    "orquestral": ("orquestral", 88, "menor", ["0m 5m 7 0m", "0m 8 5m 7sus4"], "", 0, "sustain", "drone",
                   {"harmonia": "=Violin Section|String Section Small|Viola Section|Cello Section", "melodia": "=Oboe|Flute|Clarinet|Solo Violin",
                    "pad": "=French Horn|Trombone|Euphonium Ensemble", "baixo": "=Contrabass Arco|Double Bass|Cello Section", "percussao": "=Percussao Cinematografica"}),
    "synthwave": ("synthwave", 100, "menor", ["0m 8maj7 3 10", "0m7 10 8maj7 10sus4"], "rock", 0, "sustain", "eighths",
                  {"harmonia": "synth analogico quente", "pad": "pad quente", "melodia": "lead", "baixo": "baixo synth", "bateria": "kit synth 80"}),
    "house": ("house", 124, "dorico", ["0m9 5 0m9 10", "0m7 3maj7 5m7 7m7"], CLAP4 | {"K": "K...K...K...K..."}, .08, "stab", "offbeat",
              {"harmonia": "teclado orgao", "melodia": "pluck", "pad": "pad quente", "baixo": "baixo redondo", "bateria": "kit house"}),
    "techno": ("techno", 132, "frigio", ["0m 0m 1 0m", "0m 0m 0m 10m"], CLAP4 | {"K": "K...K...K...K..."}, 0, "stab", "offbeat",
               {"harmonia": "synth escuro", "melodia": "pluck metalico", "textura": "textura", "baixo": "baixo distorcido", "bateria": "kit techno"}),
}
NAMES = {"trap melodico": "trap", "rnb": "r&b", "lofi": "lo-fi", "edm": "eletronica", "eletrônica": "eletronica", "cinematic": "cinematografica",
         "cinematográfica": "cinematografica", "orquestra": "orquestral", "funk": "funk brasileiro", "hip hop": "hip-hop", "rock": "rock alternativo"}
CELLS = [[(0, 1.5), (1.5, .5), (2, 1)], [(.5, .5), (1, 1), (2.5, 1)], [(0, .75), (.75, .75), (1.5, 1.5)], [(0, 1), (1, .5), (1.5, .5), (2, 1.5)],
         [(1, .5), (1.5, .5), (2, 2)], [(0, .5), (.5, .5), (1, 2)], [(0, 2), (2.5, .5), (3, .5)]]
DEVELOP = [("", 0), ("resposta", 0), ("sequencia", 1), ("inversao", 0), ("sequencia", -2), ("fragmento", 0), ("sequencia", 2), ("deslocar", .5)]
BANDS = {"harmonia": (52, 76), "pad": (48, 72), "melodia": (67, 88), "808": (24, 50), "baixo": (28, 50), "textura": (55, 72), "percussao": (36, 60)}
LEVEL = {"harmonia": -10, "pad": -16, "melodia": -9, "808": -6, "baixo": -8, "textura": -20, "percussao": -12}


def recipe(name: str, norm=_norm) -> tuple:
    n = norm(name)
    n = {norm(k): v for k, v in NAMES.items()}.get(n, n)
    if n not in GENRES:
        raise ValueError(f"gênero sem receita: {name}. Disponíveis: {', '.join(GENRES)}")
    return n, GENRES[n]


def progression(tonic: int, text: str, C) -> list:
    out = []
    for x in text.split():
        k = 0
        while k < len(x) and x[k].isdigit():
            k += 1
        if k > 1 and int(x[:k]) > 11:  # "07" não existe: o grau vai de 0 a 11 e o resto é a qualidade
            k = 1
        out.append(C.chord(NOTES[(tonic + int(x[:k])) % 12] + x[k:]))
    return out


def sections(bars: int, drums: bool) -> list:
    """Forma com contraste: (nome, compassos, camadas)."""
    if bars <= 5:  # o plano em cinco partes precisa de pelo menos seis compassos
        return [("Tema", bars, {"tudo"})]
    unit = max(1, bars // 8)
    plan = [("Intro", unit, {"harmonia", "pad", "textura"}), ("Tema A", 2 * unit, {"harmonia", "baixo", "808", "bateria", "percussao", "textura"}),
            ("Tema B", 2 * unit, {"tudo"}), ("Pausa", unit, {"harmonia", "melodia", "textura", "pad"})]
    left = bars - 6 * unit
    end = max(1, unit) if left > unit else 0
    return [*plan, ("Tema C", left - end, {"tudo"}), *([("Final", end, {"harmonia", "pad", "melodia"})] if end else [])]


def motif(rng) -> list:
    """Dois compassos: pergunta com um salto e bastante silêncio, para dar para lembrar e respirar."""
    out, g = [], int(rng.choice([0, 2, 4]))
    leap = rng.integers(1, 4)
    for bar in range(2):
        for i, (q, d) in enumerate(CELLS[rng.integers(len(CELLS))]):
            out.append((bar * 4 + q, d, g))
            step = int(rng.choice([-1, 1, 1, -2])) if len(out) != leap else int(rng.choice([3, 4, -3]))
            g = int(np.clip(g + step, -3, 7))
    return out


def compose(spec: dict, C, norm=_norm) -> dict:
    """Notas de cada papel, na ordem das seções. Determinístico pela semente."""
    name, (profile, bpm0, mode, progs, groove, swing, touch, low, _) = recipe(spec["genre"], norm)
    rng = np.random.default_rng([int(spec.get("seed", 1)), zlib.crc32(name.encode())])
    bpm, bars = float(spec.get("bpm") or bpm0), int(spec.get("bars") or 16)
    if spec.get("mode") and spec["mode"] not in C.MODES:
        raise ValueError(f"modo inválido: {spec['mode']}. Use {', '.join(C.MODES)}")
    tonic = C.pc(spec["key"]) if spec.get("key") else int(rng.integers(12))
    if spec.get("progression"):
        prog = C.chords(" ".join(spec["progression"]) if isinstance(spec["progression"], list) else spec["progression"])
    else:
        prog = progression(tonic, progs[int(rng.integers(len(progs)))], C)
    if not prog:
        raise ValueError("progressão vazia")
    # a melodia usa o modo que contém mais notas dos acordes; no empate, o típico do gênero
    inside = lambda m: sum((n - tonic) % 12 in C.MODES[m] for c in prog for n in c["classes"])
    mode = spec.get("mode") or max([mode, "menor", "dorico", "maior", "mixolidio", "frigio", "lidio", "menor harmonica"], key=inside)
    scale = C.scale(tonic, mode, 40, 96)
    form, tracks, marks, bar = sections(bars, bool(groove)), {}, [], 0
    add = lambda role, notes: tracks.setdefault(role, []).extend(notes)
    voicing = C.lead([prog[i % len(prog)] for i in range(bars)], *BANDS["harmonia"])
    pads = C.lead([prog[i % len(prog)] for i in range(bars)], *BANDS["pad"], voices=3)
    theme, turn = motif(rng), 0
    kit = C.GROOVES[groove] if isinstance(groove, str) and groove else groove
    if kit == CLAP4:
        kit = {**CLAP4, "K": "K...K...K...K..."}
    for title, n, layers in form:
        on = lambda r: "tudo" in layers or r in layers
        marks.append((bar * 4, (bar + n) * 4, title))
        full = "tudo" in layers
        for b in range(bar, bar + n):
            q, v = b * 4, voicing[b]
            if on("harmonia"):
                how = "sustain" if title in ("Intro", "Pausa", "Final") and touch != "arp" else touch
                base = 62 + 8 * full
                if how == "sustain":
                    add("harmonia", [(q, 3.95, p, base + 2 * i) for i, p in enumerate(v)])
                elif how == "arp":
                    order = [[0, 1, 2, 3, 2, 1, 2, 3], [0, 2, 1, 3, 2, 3, 1, 2], [0, 1, 3, 2, 3, 1, 2, None]][(b // 2) % 3]
                    add("harmonia", [(q + i / 2, .95 if i % 2 else 1.4, v[k % len(v)], base + (12 if i in (0, 4) else 0) - 3 * (i % 2)) for i, k in enumerate(order) if k is not None])
                elif how == "stab":
                    spots = [[.5, 1.5, 2.75, 3.5], [.5, 2, 2.75], [0, 1.5, 3]][b % 3]
                    add("harmonia", [(q + s, .3, p, base + 8 - 3 * i) for s in spots for i, p in enumerate(v)])
                elif how == "strum":
                    add("harmonia", [(q + s + .018 * (i if s % 1 == 0 else len(v) - i), .45, p, base + (10 if s in (0, 2) else -4) - 2 * i)
                                     for s in ([0, 1, 1.5, 2.5, 3, 3.5] if b % 2 else [0, .5, 1.5, 2, 2.5, 3.5]) for i, p in enumerate(v)])
                else:
                    hits = [(0, 2.4), (2.5, 1.4)] if b % 4 != 3 else [(0, 1.4), (1.5, 1), (2.75, 1.2)]
                    add("harmonia", [n_ for s, d in hits for n_ in [(q + s + .012 * i, d, p, base + 2 * i - (6 if s else 0)) for i, p in enumerate(v)]])
            if on("pad") and touch != "sustain" or full and on("pad"):
                add("pad", [(q, 4.0, p, 56) for p in pads[b]])
            if on("textura"):
                add("textura", [(q, 4.0, BANDS["textura"][0] + (tonic - BANDS["textura"][0]) % 12, 50)] if b % 2 == 0 else [])
            if kit and on("bateria"):
                fill = (b == bar + n - 1 and n > 1)
                skip = () if full else ("O",)
                hits = [h for h in C.groove(kit, 1, q, skip=skip) if not (fill and h[0] >= q + 3 and h[2] in (42, 46))]
                if fill:
                    hits += C.roll(q + 3, 1, 6 if swing else 8, 42, 46, 96)
                add("bateria", hits)
            if on("percussao") and not kit and (full or b == bar):
                add("percussao", [(q, 1.5, 36, 92), (q + 2.5, .5, 36, 60), (q + 3, 1, 38, 72)] if full else [(q, 3, 36, 84)])
        kicks = [h[0] for h in tracks.get("bateria", []) if h[2] == 36 and bar * 4 <= h[0] < (bar + n) * 4]
        role = "808" if low == "kick" else "baixo"
        if on(role):
            for b in range(bar, bar + n):
                q, root = b * 4, BANDS[role][0] + (prog[b % len(prog)]["baixo"] - BANDS[role][0]) % 12
                fifth = root + 7 if root + 7 <= BANDS[role][1] else root - 5
                if low == "kick":
                    ks = [k - q for k in kicks if q <= k < q + 4] or [0]
                    add(role, [(q + k, (ks + [4])[i + 1] - k - .04, root if i < 2 or b % 4 != 3 else fifth, 108 - 6 * bool(i)) for i, k in enumerate(ks)])
                elif low == "eighths":
                    add(role, [(q + i / 2, .44, root + (12 if i in (3, 7) and b % 2 and root < 38 else 0), 98 - 9 * (i % 2)) for i in range(8)])
                elif low == "offbeat":
                    add(role, [(q + i + .5, .4, root if i != 3 else fifth, 100 - 3 * i) for i in range(4)])
                elif low == "groove":
                    walk = [(0, 1.4, root), (1.75, .7, root), (2.5, .9, fifth), (3.5, .45, root + (2 if (root + 2 - tonic) % 12 in C.MODES[mode] else 1))]
                    add(role, [(q + a, d, p, 94 - 5 * i) for i, (a, d, p) in enumerate(walk if b % 2 else walk[:3])])
                else:
                    add(role, [(q, 3.95, root, 78)])
        if on("melodia"):
            for b in range(bar, bar + n, 2):
                how, k = DEVELOP[turn % len(DEVELOP)]
                turn += 1
                m = C.develop(theme, how, k) if how else theme
                line = [x for x in C.place(m, scale, 74, b * 4, 84 + 8 * full) if x[0] + .1 < min(b + 2, bar + n) * 4]
                line = [(a, min(d, (bar + n) * 4 - a), p, vel + (6 if a % 4 == 0 else -(i % 3) * 3)) for i, (a, d, p, vel) in enumerate(line)]
                add("melodia", C.fit(line, prog))
        bar += n
    if swing:  # balanço: atrasa as semicolcheias fracas
        for r in tracks:
            tracks[r] = [(q + (swing * .25 if round(q * 4) % 2 else 0), *rest) for q, *rest in tracks[r]]
    feel = {"bateria": "hats" if not swing else "atrasado", "harmonia": "guitarra" if touch in ("arp", "strum") else "piano", "pad": "cordas", "808": "grade",
            "baixo": "grade", "melodia": "piano", "textura": "cordas", "percussao": "piano"}
    end = bars * 4
    for i, r in enumerate(tracks):
        L = C.humanize(tracks[r], feel[r], bpm, spec.get("seed", 1) * 31 + i) if spec.get("humanize", True) else tracks[r]
        if r in ("808", "baixo"):
            L.sort()
            L = [(a, min(d, (L[k + 1][0] if k + 1 < len(L) else end) - a - .02), p, v) for k, (a, d, p, v) in enumerate(L)]
        tracks[r] = [(round(float(a), 4), round(float(max(.05, min(d, end - a))), 4), int(p), int(v)) for a, d, p, v in L if a < end]
    return {"genre": name, "profile": profile, "bpm": bpm, "key": NOTES[tonic], "mode": mode, "bars": bars, "progression": [c["nome"] for c in prog],
            "groove": groove if isinstance(groove, str) else "4x4", "swing": swing, "sections": [{"name": t, "start_bar": a // 4 + 1, "bars": (b - a) // 4} for a, b, t in marks],
            "tracks": tracks, "marks": marks}
