"""Executado com o Python do SONORA: lê um pedido JSON, compõe/monta/mixa no REAPER e grava a resposta em JSON.

Uso: sonora python sonora_bridge.py pedido.json resposta.json   (não importa nada do OmniVision)
"""

import json
import sys
import tempfile
from pathlib import Path

import numpy as np
from sonora import analysis as A, catalog as K, composition as C, critic as J, db as D, mix as X, reaper as R, research as Q
from sonora.reaper import studio

sys.path.insert(0, str(Path(__file__).parent))
import composer
from composer import BANDS, GENRES, LEVEL, NAMES, NOTES  # noqa: F401

def recipe(name: str) -> tuple:
    return composer.recipe(name, Q._norm)


def progression(tonic: int, text: str) -> list:
    return composer.progression(tonic, text, C)


def compose(spec: dict) -> dict:
    return composer.compose(spec, C, Q._norm)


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
    ask, answer = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")), Path(sys.argv[2])
    try:
        out = {"ok": ACTIONS[ask.pop("action")](ask)}
    except (Exception, SystemExit) as exc:  # a trava de repetição do estúdio usa SystemExit
        out = {"error": f"{type(exc).__name__}: {exc}"}
    answer.write_text(json.dumps(out, ensure_ascii=False, default=str), encoding="utf-8")
