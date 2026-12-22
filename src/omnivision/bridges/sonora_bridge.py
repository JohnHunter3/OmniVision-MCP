"""Executado com o Python do SONORA: lê um pedido JSON, compõe/monta/mixa no REAPER e grava a resposta em JSON.

Uso: sonora python sonora_bridge.py pedido.json resposta.json   (não importa nada do OmniVision)
"""

import json
import sys
import tempfile
import zlib
from pathlib import Path

import numpy as np
from sonora import analysis as A, catalog as K, composition as C, critic as J, db as D, mix as X, reaper as R, research as Q
from sonora.reaper import studio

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


def recipe(name: str) -> tuple:
    n = Q._norm(name)
    n = {Q._norm(k): v for k, v in NAMES.items()}.get(n, n)
    if n not in GENRES:
        raise ValueError(f"gênero sem receita: {name}. Disponíveis: {', '.join(GENRES)}")
    return n, GENRES[n]


def progression(tonic: int, text: str) -> list:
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
    if bars <= 4:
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


def compose(spec: dict) -> dict:
    """Notas de cada papel, na ordem das seções. Determinístico pela semente."""
    name, (profile, bpm0, mode, progs, groove, swing, touch, low, _) = recipe(spec["genre"])
    rng = np.random.default_rng([int(spec.get("seed", 1)), zlib.crc32(name.encode())])
    bpm, bars = float(spec.get("bpm") or bpm0), int(spec.get("bars") or 16)
    if spec.get("mode") and spec["mode"] not in C.MODES:
        raise ValueError(f"modo inválido: {spec['mode']}. Use {', '.join(C.MODES)}")
    tonic = C.pc(spec["key"]) if spec.get("key") else int(rng.integers(12))
    if spec.get("progression"):
        prog = C.chords(" ".join(spec["progression"]) if isinstance(spec["progression"], list) else spec["progression"])
    else:
        prog = progression(tonic, progs[int(rng.integers(len(progs)))])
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
            q, c, v = b * 4, prog[b % len(prog)], voicing[b]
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


def brief(x: dict) -> dict:
    return {"name": x["nome"], "id": x["id"], "category": x["categoria"], "engine": x["motor"], "license": x["licenca"], "score": x["pontos"],
            "why": [f"{k} {v:+}" for k, v in x["partes"].items()] + x["porque"][:4], "preview": x["previa"]}


def choose(profile: str, queries: dict, fixed: dict, seed: int) -> tuple:
    """Escolhe por papel pelo som medido, gênero e repetição recente; evita repetir a mesma família na mesma música."""
    con, out, taken = D.connect(), {}, set()
    try:
        for role, query in queries.items():
            if role in fixed:
                r = con.execute("SELECT name,category,engine,license,note_lo,note_hi FROM instruments WHERE name=? OR id=?", (fixed[role],) * 2).fetchone()
                if not r:
                    raise ValueError(f"instrumento fora do catálogo: {fixed[role]}")
                out[role] = {"name": r["name"], "category": r["category"], "engine": r["engine"], "license": r["license"], "why": ["escolhido no pedido"],
                             "range": [r["note_lo"], r["note_hi"]], "alternatives": []}
                continue
            if query.startswith("="):  # papel que pede instrumentos específicos: o primeiro que não apareceu nas últimas músicas
                names, recent = query[1:].split("|"), K._studio_recent()
                have = {r["name"]: r for r in con.execute(f"SELECT * FROM instruments WHERE status IN ('medido','medido_parcial') AND name IN ({','.join('?' * len(names))})", names)}
                L = [{"name": n, "id": have[n]["id"], "category": have[n]["category"], "engine": have[n]["engine"], "license": have[n]["license"],
                      "score": 5 - 4 * (n in recent), "why": ["indicado para o papel neste gênero"] + ["usado há pouco"] * (n in recent)} for n in names if n in have]
                L.sort(key=lambda x: -x["score"])
                query = "" if L else names[0]
            if not query.startswith("=") and query:
                L = [brief(x) for x in K.search(query, profile, None if role not in K.ROLES else role, n=12, con=con)]
            wide = {r["id"]: (r["note_lo"], r["note_hi"]) for r in con.execute("SELECT id,note_lo,note_hi FROM instruments")}
            if role in ("baixo", "808"):  # um baixo precisa alcançar o grave
                L = [x for x in L if wide[x["id"]][0] is None or wide[x["id"]][0] <= 36] or L
            if role == "bateria" and query:  # o kit pedido pelo nome vem antes da semelhança
                L.sort(key=lambda x: (Q._norm(x["name"]) != Q._norm(query), -x["score"]))
            L = [x for x in L if not Q._norm(x["name"]).endswith(" init")] or L  # "Init" é o som vazio de fábrica do plugin
            free = [x for x in L if x["name"] not in taken] or L
            if not free:
                raise ValueError(f"nenhum instrumento medido para {role}: {query}")
            close = [x for x in free if x["score"] >= free[0]["score"] - .6] if role != "bateria" else free[:1]
            pick = close[seed % len(close)]
            r = con.execute("SELECT note_lo,note_hi FROM instruments WHERE id=?", (pick["id"],)).fetchone()
            taken.add(pick["name"])
            out[role] = {**{k: pick[k] for k in ("name", "category", "engine", "license", "why")}, "query": queries[role], "range": [r["note_lo"], r["note_hi"]],
                         "alternatives": [x["name"] for x in free if x is not pick][:3]}
    finally:
        con.close()
    return out


def into_range(notes: list, lo, hi) -> list:
    """Transpõe por oitavas a parte inteira e, no que ainda sobrar, a nota isolada."""
    if lo is None or hi is None or not notes:
        return notes
    ps = [n[2] for n in notes]
    shift = min((s for s in range(-36, 37, 12)), key=lambda s: (sum(not lo <= p + s <= hi for p in ps), abs(s)))
    fold = lambda p: next((x for x in (p, p - 12, p + 12, p - 24, p + 24) if lo <= x <= hi), min(max(p, lo), hi))
    return [(a, d, fold(p + shift), *r) for a, d, p, *r in notes]


SPLIT = {"Kick": (35, 36), "Caixa": (37, 38, 39, 40), "Hats": (42, 44, 46)}
KIT_ROLE = {"Kick": "kick", "Caixa": "caixa", "Hats": "hats", "Percussao": "percussao"}


def build(spec: dict) -> dict:
    """Monta o projeto do REAPER: faixas, efeitos, reverb e delay em bus, sidechain, automação e regiões."""
    if spec.get("tracks"):
        song = {"genre": spec["genre"], "profile": recipe(spec["genre"])[1][0], "bpm": float(spec.get("bpm") or 120), "bars": 0, "marks": spec.get("marks") or []}
        parts = {t["name"]: {"role": t.get("role", "harmonia"), "notes": [tuple(n) for n in t["notes"]], "instrument": t.get("instrument"),
                             "query": t.get("query") or t["name"]} for t in spec["tracks"]}
        song["bars"] = int(np.ceil(max(n[0] + n[1] for p in parts.values() for n in p["notes"]) / 4))
        tools = choose(song["profile"], {k: v["query"] for k, v in parts.items()}, {k: v["instrument"] for k, v in parts.items() if v["instrument"]}, spec.get("seed", 1))
    else:
        song = compose(spec)
        parts = {r: {"role": r, "notes": n} for r, n in song["tracks"].items()}
        wanted = {r: q for r, q in {**recipe(spec["genre"])[1][8], **(spec.get("queries") or {})}.items() if r in parts}
        tools = choose(song["profile"], wanted, spec.get("instruments") or {}, spec.get("seed", 1))
        parts = {r: p for r, p in parts.items() if r in tools}
    names = sorted({t["name"] for t in tools.values()})
    repeated = sorted(set(names) & K._studio_recent(spec.get("title")))
    if spec.get("register"):
        studio.paleta(spec["title"], names)  # trava de repetição do estúdio: falha e explica
    end, ops, roles, notes = song["bars"] * 4, [{"op": "bpm", "valor": song["bpm"]}], {}, {}
    wet, kick, lows = [], None, []
    for key, p in parts.items():
        role, tool = p["role"], tools[key]
        if role == "bateria":
            rest = {n[2] for n in p["notes"]} - {x for v in SPLIT.values() for x in v}
            for name, keep in {**SPLIT, "Percussao": tuple(rest)}.items():
                L = [n for n in p["notes"] if n[2] in keep]
                if L:
                    ops += [K.track(tool["name"], name, vol={"Kick": -5, "Caixa": -7, "Hats": -14}.get(name, -12)), {"op": "midi", "track": name, "ini": 0, "fim": end, "notas": L}]
                    roles[name], notes[name] = KIT_ROLE[name], {"papel": "bateria", "notas": L}
                    kick = name if name == "Kick" else kick
            wet += [("Caixa", -20)] if "Caixa" in roles else []
            continue
        name = key if spec.get("tracks") else {"808": "808"}.get(role, role.capitalize())
        L = into_range(p["notes"], *tool["range"])
        t = K.track(tool["name"], name, vol=LEVEL.get(role, -12))
        t["fx"] += [studio.eq(hp={"harmonia": 110, "pad": 160, "melodia": 180, "textura": 220}.get(role, 0) or 28)]
        ops += [t, {"op": "midi", "track": name, "ini": 0, "fim": end, "notas": L}]
        roles[name], notes[name] = role if role in X.ROLES else "harmonia", {"papel": role, "notas": L}
        if role in ("808", "baixo"):
            lows.append(name)
        else:
            wet.append((name, {"pad": -16, "textura": -16, "melodia": -13}.get(role, -15)))
        if role == "pad":  # o pad cresce em cada seção em vez de ficar parado
            ops.append({"op": "envelope", "track": name, "tipo": "volume", "pontos": [p_ for a, b, _ in song["marks"] for p_ in ([a, -5.0], [b - .5, 0.0], [b - .05, -3.0])] or [[0, -3], [end, 0]]})
    ops += [{"op": "track", "nome": "Reverb", "fx": [studio.hall(2.6, 100, 0)], "vol": -6}] + [{"op": "send", "de": n, "para": "Reverb", "db": db} for n, db in wet]
    roles["Reverb"] = "bus"
    lead = [n for n, r in roles.items() if r == "melodia"]
    if lead:
        ops += [{"op": "track", "nome": "Delay", "fx": [studio.delay()], "vol": -8}, {"op": "send", "de": lead[0], "para": "Delay", "db": -16}]
        roles["Delay"] = "bus"
    if kick and lows:  # o kick abre espaço no grave
        for low in lows:
            ops += [{"op": "track_config", "track": low, "canais": 4}, {"op": "fx", "track": low, "fx": studio.side(-22, 4)}, {"op": "send", "de": kick, "para": low, "db": 0, "canal": 2}]
    ops += [{"op": "marcador", "q": a, "fim": b, "nome": n} for a, b, n in song["marks"]]
    out = Path(spec["out"])
    if out.exists():
        raise ValueError(f"já existe: {out}")
    out.parent.mkdir(parents=True, exist_ok=True)
    R.run([*ops, {"op": "salvar", "caminho": str(out)}], 600)
    check = C.audit(notes, song["bpm"], song["bars"], Q.genre(song["profile"]).get("camadas_simultaneas_max"))
    return {"project": str(out), **{k: song[k] for k in ("genre", "bpm", "key", "mode", "bars", "progression", "groove", "swing", "sections") if k in song},
            "duration_s": round(end * 60 / song["bpm"], 2), "tracks": {n: {"role": r, "notes": len(notes[n]["notas"]) if n in notes else 0} for n, r in roles.items()},
            "roles": roles, "instruments": tools, "repeated_recently": repeated, "composition_check": check["problemas"], "layers_per_bar": check["camadas_por_compasso"]}


def master(s: dict) -> dict:
    """O ganho do master do SONORA vai até +12 dB: se a mix está baixa demais, o resto entra antes, num ganho separado e visível."""
    src, tgt = Path(s["rpp"]), X._target(s["genre"], s.get("lufs"))
    with tempfile.TemporaryDirectory(dir=str(src.parent), prefix=".entrada-") as d:
        level = A.loudness(R.Project(src).render(d, "nivel"))["lufs_integrado"]
        need, base = tgt["alvo_lufs"] - level if level is not None else 0, src
        if need > 9:
            base = Path(d) / src.name
            R.Project(src).edit([{"op": "fx", "track": "master", "fx": {"nome": "JS: utility/volume_pan", "params": [[0, round(min(need - 5, 12), 1), "bruto"]], "apelido": "Ganho de entrada"}}], base)
        out = X.master(base, s["genre"], s["folder"], s.get("lufs"), s.get("tp", -1.0), s["out"], formats=tuple(s.get("formats") or ("mp3",)), name=src.stem)
    return {**out, "ganho_de_entrada_db": round(min(need - 5, 12), 1) if base is not src else 0}


def write_midi(song: dict, out: str) -> int:
    import pretty_midi
    m, s, n = pretty_midi.PrettyMIDI(initial_tempo=song["bpm"]), 60 / song["bpm"], 0
    for role, L in song["tracks"].items():
        i = pretty_midi.Instrument(0, is_drum=role == "bateria", name=role)
        i.notes = [pretty_midi.Note(int(v), int(p), a * s, (a + d) * s) for a, d, p, v in L]
        m.instruments.append(i)
        n += len(L)
    m.write(out)
    return n


def genres(_: dict) -> dict:
    return {"with_recipe": {k: {"bpm": v[1], "mode": v[2], "groove": v[4] if isinstance(v[4], str) else "4x4", "roles": list(v[8])} for k, v in GENRES.items()},
            "profiles_only": sorted(set(Q.names()) - {v[0] for v in GENRES.values()})}


def profile(s: dict) -> dict:
    out = {"profile": Q.genre(s["genre"])}
    try:
        n, g = recipe(s["genre"])
        out["recipe"] = {"name": n, "bpm": g[1], "mode": g[2], "progressions": [[c["nome"] for c in progression(0, p)] for p in g[3]], "swing": g[5], "harmony": g[6], "bass": g[7], "searches": g[8]}
    except ValueError as exc:
        out["note"] = str(exc)
    return out


def catalog(s: dict) -> dict:
    con = D.connect()
    try:
        where, args = ["1=1"], []
        for col, k in (("category", "category"), ("engine", "engine"), ("format", "format"), ("status", "status")):
            if s.get(k):
                where.append(f"lower({col})=lower(?)")
                args.append(s[k])
        if s.get("query"):
            where.append("lower(name||' '||coalesce(maker,'')||' '||coalesce(plugin,'')||' '||coalesce(character,'')||' '||coalesce(genres,'')) LIKE ?")
            args.append(f"%{s['query'].lower()}%")
        w = " AND ".join(where)
        rows = con.execute(f"SELECT name,maker,plugin,format,category,preset,character,genres,license,status,path FROM instruments WHERE {w} ORDER BY status='sob_demanda',category,name LIMIT ? OFFSET ?",
                           (*args, s.get("limit", 30), s.get("offset", 0))).fetchall()
        real = lambda r: "validado (som medido)" if r["status"] in ("medido", "medido_parcial") else "existe no plugin, ainda não medido"
        return {"total": con.execute(f"SELECT count(*) FROM instruments WHERE {w}", args).fetchone()[0],
                "by_status": dict(con.execute("SELECT status,count(*) FROM instruments GROUP BY 1").fetchall()),
                "by_category": dict(con.execute("SELECT category,count(*) FROM instruments GROUP BY 1").fetchall()),
                "plugins": dict(con.execute("SELECT plugin,count(*) FROM instruments GROUP BY 1").fetchall()),
                "items": [{**{k: r[k] for k in r.keys() if r[k] and k != "status"}, "availability": real(r), "file_found": bool(r["path"]) and Path(r["path"]).exists()} for r in rows]}
    finally:
        con.close()


ACTIONS = {
    "genres": genres, "profile": profile, "catalog": catalog,
    "search": lambda s: {"results": [brief(x) for x in K.search(s["query"], s.get("genre"), s.get("role"), n=s.get("n", 6))]},
    "midi": lambda s: (lambda g: {"midi": s["out"], "notes": write_midi(g, s["out"]), **{k: v for k, v in g.items() if k not in ("tracks", "marks")}, "tracks": {k: len(v) for k, v in g["tracks"].items()}})(compose(s)),
    "create": build,
    "query": lambda s: R.Project(s["rpp"]).query(),
    "balance": lambda s: X.balance(s["rpp"], s["roles"], s.get("genre"), s.get("vocal", False), s.get("out"), folder=s.get("stems")),
    "master": master,
    "render": lambda s: {"files": [str(x) for x in ((lambda r: r if isinstance(r, list) else [r])(R.Project(s["rpp"]).render(s["folder"], s.get("name"), s.get("fmt", "wav"), s.get("stems", False))))]},
    "edit": lambda s: {"result": R.Project(s["rpp"]).edit(s["ops"], s["out"]), "project": s["out"]},
    "export_midi": lambda s: {"midi": s["out"], "notes": X.midi(s["rpp"], s["out"])},
    "critique": lambda s: J.critique(s["path"], s["genre"], s.get("rpp"), s.get("vocal", False), s.get("roles"), deep=s.get("deep", False), save=False),
    "plugins": lambda s: {"plugins": [x["nome"] for x in R.run([{"op": "plugins", "filtro": s.get("query", "")}])[0]["r"]]},
}

if __name__ == "__main__":
    ask, answer = json.loads(Path(sys.argv[1]).read_text()), Path(sys.argv[2])
    try:
        out = {"ok": ACTIONS[ask.pop("action")](ask)}
    except (Exception, SystemExit) as exc:  # a trava de repetição do estúdio usa SystemExit
        out = {"error": f"{type(exc).__name__}: {exc}"}
    answer.write_text(json.dumps(out, ensure_ascii=False, default=str))
