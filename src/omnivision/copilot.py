"""Copiloto de edição: comando em português -> prévia -> aplicar -> desfazer, sempre sobre uma versão conhecida.

Gramática fechada: o que não casa por inteiro vira pergunta. Nada é gravado sem apply().
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from .core import OmniError, content_id, file_lock, write_atomic
from .media import get_metadata
from .memory import fold
from .projects import folder, load_timeline, manifest, save_timeline
from .styles import reference_profile, _resolve
from .timeline import duration, layout, validate

__all__ = ["apply", "cancel", "command", "openings", "reference_profile"]

# ------------------------------------------------------------------------------ gramática
WORDS = {"meio": .5, "um": 1, "uma": 1, "dois": 2, "duas": 2, "tres": 3, "quatro": 4, "cinco": 5, "seis": 6, "sete": 7,
         "oito": 8, "nove": 9, "dez": 10, "quinze": 15, "vinte": 20, "trinta": 30,
         "primeira": 1, "segunda": 2, "terceira": 3, "quarta": 4, "quinta": 5, "sexta": 6, "ultima": -1}
ORDINAL = r"(?:primeira|segunda|terceira|quarta|quinta|sexta|ultima)"
NUM = r"(\d+(?:[.,]\d+)?|meio|uma?|dois|duas|tres|quatro|cinco|seis|sete|oito|nove|dez|quinze|vinte|trinta)"
SCENE = rf"(?:a )?(?:cena (\d+|uma|dois|duas|tres|quatro|cinco)|({ORDINAL}) cena|({ORDINAL}))"
TARGET = rf"(a abertura|(?:a )?cena (?:\d+|uma|dois|duas|tres|quatro|cinco)|a {ORDINAL} cena|(?:esse|este) trecho|(?:essa|esta) cena)"
SECONDS = rf"{NUM} ?(?:s|seg|segundos?)"
GRAMMAR = [
    ("shorten", rf"(?:encurt[ea]r?|reduz[ai]r?|diminu[ai]r?) {TARGET} em {SECONDS}"),
    ("extend", rf"(?:aument[ea]r?|along(?:ue|a|ar)|estend[ea]r?) {TARGET} em {SECONDS}"),
    ("swap", rf"(?:troqu?[ea]r?|inverta) {SCENE} (?:com|pela) {SCENE}"),
    ("swap", r"(?:troqu?[ea]r?|inverta) as cenas (\d+) (?:e|com) (\d+)"),
    ("replace", rf"(?:troqu?[ea]r?|substitu[ai]r?) {TARGET}(?: por (.+))?"),
    ("remove", rf"(?:remov[ea]r?|apagu?[ea]r?|cort[ea]r?|tir[ea]r?) {TARGET}"),
    ("mark", r"marqu?[ea]r? (?:este|esse|o) trecho"),
    ("seek", rf"(volt|avanc)(?:e|a|ar) {SECONDS}"),
    ("music_gain", rf"(abaix|aument)(?:e|a|ar) a (?:trilha|musica)(?: (\d+))? em {NUM} ?db( durante a fala)?"),
    ("undo", r"(?:desfaca|desfazer|desfaz)(?: a ultima alteracao| isso)?"),
    ("compare", r"compar[ea]r? com a versao anterior"),
]
HELP = ("Não entendi o comando com segurança. Formas aceitas: encurte/aumente a abertura|cena N|esse trecho em X s; "
        "troque a cena N (por arquivo); troque a cena N com a cena M; remova a cena N; marque este trecho; "
        "volte/avance X s; abaixe/aumente a trilha em X dB (durante a fala); desfaça; compare com a versão anterior.")


class _Ask(Exception):
    def __init__(self, question: str, options: list[str] | None = None):
        self.question, self.options = question, options or []


def _number(text: str) -> float:
    return float(WORDS[text]) if text in WORDS else float(text.replace(",", "."))


def _parse(text: str) -> tuple[str, tuple]:
    t = re.sub(r"\s+", " ", fold(text)).strip(" .!")
    t = re.sub(r"^(?:por favor,? )|,? por favor$", "", t)
    for intent, pattern in GRAMMAR:
        if m := re.fullmatch(pattern, t):
            return intent, m.groups()
    raise _Ask(HELP)


# ------------------------------------------------------------------------------ alvo
def _scene(tl: dict, n: float) -> int:
    total = len(tl["video"])
    i = total if n == -1 else int(n)
    if not 1 <= i <= total:
        raise _Ask(f"Não existe a cena {i}: o projeto tem {total}. Qual delas?")
    return i - 1


def _scene_at(tl: dict, t: float) -> int:
    fps = tl["fps"]
    hits = [i for i, p in enumerate(layout(tl)) if p["start"] / fps - .2 <= t <= (p["start"] + p["frames"]) / fps + .2]
    if len(hits) != 1:
        raise _Ask(f"Em {t:g} s há mais de uma cena possível. Qual?" if hits else f"Não há cena em {t:g} s. Qual?",
                   [f"cena {i + 1}" for i in hits])
    return hits[0]


def _targets(tl: dict, text: str, position: float | None, selection: str) -> list[int]:
    """Índices dos clipes nomeados. "Esse trecho": seleção explícita, depois marcador/posição atual."""
    ids = [c["id"] for c in tl["video"]]
    if text == "a abertura":
        opening = [i for i, c in enumerate(ids) if c in tl["meta"].get("opening", [])]
        return opening or [0]
    if "trecho" in text or text.startswith(("essa", "esta")):
        if selection:
            if selection in ids:
                return [ids.index(selection)]
            found = [m["t"] for m in tl["markers"] if m["name"] == selection]
            if len(found) != 1:
                raise _Ask(f"Seleção '{selection}' não identifica uma cena.", ids)
            return [_scene_at(tl, found[0])]
        if position is None:
            raise _Ask("Qual trecho? Selecione uma cena ou diga o número dela.", ids)
        return [_scene_at(tl, position)]
    word = text.replace("a ", "", 1) if text.startswith("a ") else text
    return [_scene(tl, _number(next(w for w in word.split() if w != "cena")))]


# ------------------------------------------------------------------------------ mudanças
def _ripple(old: dict, new: dict) -> list[str]:
    """Reposiciona legendas, títulos, marcadores, sons e sobreposições junto com a cena em que estavam."""
    fps = old["fps"]

    def spans(tl):
        return {c["id"]: (p["start"] / fps, p["frames"] / fps, c["src"]) for c, p in zip(tl["video"], layout(tl))}

    before, after = spans(old), spans(new)

    def move(t: float) -> float | None:
        for cid, (start, length, src) in reversed(list(before.items())):
            if start - 1e-6 <= t:
                now = after.get(cid)
                if not now or now[2] != src or t - start > now[1] + 1e-6:
                    return None
                return round(now[0] + t - start, 3)
        return t

    total, notes, words = duration(new), [], []
    for w in old["captions"]["words"]:
        if (s := move(w["start"])) is not None:
            words.append(w | {"start": s, "end": round(s + w["end"] - w["start"], 3)})
    if lost := len(old["captions"]["words"]) - len(words):
        notes.append(f"{lost} palavras de legenda saem com o trecho")
    new["captions"]["words"] = words
    for key, field, label in (("titles", "at", "título(s)"), ("markers", "t", "marcador(es)")):
        kept = [x | {field: s} for x in old[key] if (s := move(x[field])) is not None]
        if lost := len(old[key]) - len(kept):
            notes.append(f"{lost} {label} saem com o trecho")
        new[key] = kept
    for key in ("audio", "overlays"):
        moved = []
        for x in old[key]:
            s = move(x["at"]) if x["at"] else 0.0
            if s is None:
                notes.append(f"{Path(x['src']).name} estava no trecho alterado e passa a começar no limite do vídeo")
                s = min(x["at"], max(0.0, total - .04))
            moved.append(x | {"at": s})
        new[key] = moved
    return notes


def _room(clip: dict) -> float:
    """Segundos de tela que ainda existem na mídia depois do fim do clipe."""
    meta = get_metadata(clip["src"]) if not clip["src"].startswith("color:") else {"type": "image"}
    return 3600.0 if meta["type"] == "image" else max(0.0, (meta["duration_s"] - clip["out"]) / clip["speed"])


def _resize(tl: dict, targets: list[int], delta: float) -> list[str]:
    """delta em segundos de tela; a abertura com várias cenas perde/ganha a partir do fim."""
    left, notes = abs(delta), []
    for i in reversed(targets):
        c = tl["video"][i]
        have = (c["out"] - c["in"]) / c["speed"]
        take = min(left, max(0.0, have - .5) if delta < 0 else _room(c))
        if take > 1e-6:
            c["out"] = round(c["out"] + (take if delta > 0 else -take) * c["speed"], 4)
            notes.append(f"cena {i + 1}: {have:.2f} s -> {have + (take if delta > 0 else -take):.2f} s (no fim)")
            left -= take
    if left > 1e-3:
        limit = abs(delta) - left
        raise _Ask(f"Só é possível {'encurtar' if delta < 0 else 'alongar'} {limit:.2f} s. Quanto deve mudar?")
    return notes


def _free_span(tl: dict, src: str, meta: dict, need: float) -> float | None:
    """Início de um trecho de `need` s de `src` que a timeline ainda não usa."""
    if meta["type"] == "image":
        return None if any(c["src"] == src for c in tl["video"]) else 0.0
    at = 0.0
    for a, b in sorted((c["in"], c["out"]) for c in tl["video"] if c["src"] == src):
        if a - at >= need - 1e-6:
            return at
        at = max(at, b)
    return at if meta["duration_s"] - at >= need - 1e-6 else None


def _materials(project: str, exclude: str = "") -> list[tuple[str, dict]]:
    """Fontes visuais do projeto, sem a referência estudada."""
    out = []
    for s in manifest(project)["sources"]:
        p = Path(s["path"])
        if p.is_file() and not (exclude and content_id(p) == exclude):
            meta = get_metadata(str(p))
            if meta["type"] in ("video", "image"):
                out.append((str(p), meta))
    return out


def _replace(project: str, tl: dict, i: int, wanted: str | None, verb_target: str) -> list[str]:
    c = tl["video"][i]
    need = c["out"] - c["in"]
    found = {p: at for p, meta in _materials(project, tl["meta"].get("excluded", "")) if (at := _free_span(tl, p, meta, need)) is not None}
    if wanted:
        found = {p: at for p, at in found.items() if fold(Path(p).name) == wanted}
    if len(found) != 1:
        if not found:
            raise _Ask(f"Não há material livre com {need:.2f} s para a cena {i + 1}. Adicione uma fonte ao projeto.")
        raise _Ask(f"Há mais de um material possível para a cena {i + 1}. Qual?",
                   [f"troque {verb_target} por {Path(p).name}" for p in found])
    (src, at), = found.items()
    new = {k: v for k, v in c.items() if k not in ("zoom", "focus", "freeze", "stabilize", "note")}
    tl["video"][i] = new | {"id": f"{c['id']}r", "src": src, "in": round(at, 4), "out": round(at + need, 4)}
    return [f"cena {i + 1}: {Path(c['src']).name} {c['in']:.2f}-{c['out']:.2f} -> {Path(src).name} {at:.2f}-{at + need:.2f}"]


def _state(project: str) -> dict:
    f = folder(project) / "copilot.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"pending": {}, "parents": {}}


def _store(project: str, state: dict) -> None:
    state["pending"] = dict(list(state["pending"].items())[-40:])
    write_atomic(folder(project) / "copilot.json", json.dumps(state, ensure_ascii=False))


def _pend(project: str, base: int, intent: str, key: str, timeline: dict, extra: dict, parent: int | None = None) -> dict:
    """Guarda a prévia. O mesmo pedido sobre a mesma versão tem o mesmo id."""
    pid = hashlib.sha256(json.dumps([base, key, timeline], sort_keys=True).encode()).hexdigest()[:12]
    with file_lock(folder(project) / ".copilot.lock"):
        state = _state(project)
        if state["pending"].get(pid, {}).get("state") != "applied":
            state["pending"][pid] = {"state": "preview", "base_version": base, "note": f"copiloto: {key}"[:200],
                                     "timeline": timeline, "parent": base if parent is None else parent}
            _store(project, state)
    return {"status": "preview", "id": pid, "intent": intent, "base_version": base, "reversible": True, **extra}


def _previous(project: str, version: int) -> int:
    return _state(project)["parents"].get(str(version), version - 1)


def command(project: str, text: str, position: float | None = None, selection: str = "") -> dict:
    """Interpreta um comando em português e devolve a prévia (ou uma pergunta). Não grava a timeline.
    position: instante do player no momento do pedido; selection: id da cena ou nome de marcador."""
    base = manifest(project)["timeline_version"]
    try:
        intent, g = _parse(text)
        tl = load_timeline(project, base)
        new, parent, notes, target = copy.deepcopy(tl), None, [], []
        if intent == "seek":
            if position is None:
                raise _Ask("Qual é a posição atual do player?")
            t = position + _number(g[1]) * (-1 if g[0] == "volt" else 1)
            return {"status": "report", "intent": intent, "position": round(min(duration(tl), max(0.0, t)), 3)}
        if intent in ("undo", "compare"):
            parent = _previous(project, base)
            if parent < 1:
                raise _Ask("Não há versão anterior.")
            new = load_timeline(project, parent)
            notes = [f"conteúdo da v{base} -> conteúdo da v{parent}"]
            if intent == "compare":
                return {"status": "report", "intent": intent, "versions": [parent, base],
                        "duration_s": [round(duration(new), 3), round(duration(tl), 3)],
                        "clips": [len(new["video"]), len(tl["video"])],
                        "changed": [k for k in tl if tl[k] != new.get(k)]}
            parent = _previous(project, parent)
        elif intent in ("shorten", "extend"):
            target = _targets(tl, g[0], position, selection)
            notes = _resize(new, target, _number(g[1]) * (-1 if intent == "shorten" else 1))
        elif intent == "swap":
            a, b = (_scene(tl, _number(next(x for x in part if x))) for part in
                    ((g[:1], g[1:]) if len(g) == 2 else (g[:3], g[3:])))
            if a == b:
                raise _Ask("As duas cenas são a mesma. Quais devo trocar?")
            target = [a, b]
            new["video"][a], new["video"][b] = new["video"][b], new["video"][a]
            notes = [f"cena {a + 1} e cena {b + 1} trocam de lugar"]
        elif intent in ("replace", "remove"):
            target = _targets(tl, g[0], position, selection)
            if len(target) != 1:
                raise _Ask("A abertura tem várias cenas. Qual delas?", [f"cena {i + 1}" for i in target])
            i = target[0]
            if intent == "replace":
                notes = _replace(project, new, i, g[1], g[0])
            elif len(tl["video"]) == 1:
                raise _Ask("É a única cena do projeto; não posso removê-la. O que devo fazer?")
            else:
                del new["video"][i]
                notes = [f"cena {i + 1} removida"]
        elif intent == "mark":
            target = _targets(tl, "esse trecho", position, selection)
            start = layout(tl)[target[0]]["start"] / tl["fps"]
            if any(abs(m["t"] - start) < .01 for m in tl["markers"]):
                raise _Ask("Esse trecho já está marcado. Quer outro?")
            new["markers"].append({"t": round(start, 3), "name": f"trecho {tl['video'][target[0]]['id']}"})
            notes = [f"marcador em {start:.2f} s"]
        elif intent == "music_gain":
            tracks = [a for a in new["audio"] if a["role"] == "music"]
            if not tracks:
                raise _Ask("O projeto não tem trilha. Qual áudio devo ajustar?")
            db = _number(g[2]) * (-1 if g[0] == "abaix" else 1)
            if g[3]:
                new["mix"]["duck_db"] = max(-40.0, min(0.0, new["mix"]["duck_db"] + db))
                for a in tracks:
                    a["duck"] = True
                notes = [f"trilha durante a fala: {tl['mix']['duck_db']:g} -> {new['mix']['duck_db']:g} dB"]
            else:
                if g[1] is None and len(tracks) > 1:
                    raise _Ask("Há mais de uma trilha. Qual?", [f"trilha {i + 1}" for i in range(len(tracks))])
                k = int(g[1] or 1)
                if not 1 <= k <= len(tracks):
                    raise _Ask(f"Há {len(tracks)} trilha(s). Qual?")
                was = tracks[k - 1]["gain_db"]
                tracks[k - 1]["gain_db"] = max(-60.0, min(24.0, was + db))
                notes = [f"trilha {k}: {was:g} -> {tracks[k - 1]['gain_db']:g} dB"]
        if intent in ("shorten", "extend", "swap", "replace", "remove"):
            if intent == "replace":
                i = target[0]
                new["meta"]["opening"] = [new["video"][i]["id"] if x == tl["video"][i]["id"] else x
                                          for x in tl["meta"].get("opening", [])]
            notes += _ripple(tl, new)
        new = validate(new)
    except _Ask as q:
        return {"status": "question", "question": q.question, "options": q.options, "base_version": base}
    return _pend(project, base, intent, fold(text).strip(" .!"), new, {
        "command": text, "target": [tl["video"][i]["id"] for i in target], "changes": notes,
        "duration_s": [round(duration(tl), 3), round(duration(new), 3)],
        "clips": [len(tl["video"]), len(new["video"])]}, parent)


def apply(project: str, preview_id: str) -> dict:
    """Grava a prévia como nova versão. Repetir devolve a mesma versão; prévia de versão antiga é recusada."""
    with file_lock(folder(project) / ".copilot.lock"):
        state = _state(project)
        p = state["pending"].get(preview_id)
        if not p:
            raise OmniError(f"Prévia não encontrada: {preview_id}. Peça o comando de novo.")
        if p["state"] == "applied":
            return {"project": project, "version": p["version"], "repeated": True}
        if p["state"] == "cancelled":
            raise OmniError("Essa prévia foi cancelada; nada foi gravado.")
        v = save_timeline(project, p["timeline"], p["note"], base_version=p["base_version"])["version"]
        p |= {"state": "applied", "version": v}
        state["parents"][str(v)] = p["parent"]
        _store(project, state)
    return {"project": project, "version": v, "repeated": False}


def cancel(project: str, preview_id: str) -> dict:
    """Descarta uma prévia ainda não aplicada."""
    with file_lock(folder(project) / ".copilot.lock"):
        state = _state(project)
        p = state["pending"].get(preview_id)
        if not p or p["state"] == "applied":
            raise OmniError("Não há prévia pendente com esse id.")
        p["state"] = "cancelled"
        _store(project, state)
    return {"project": project, "cancelled": preview_id}


# ------------------------------------------------------------------------------ aberturas
def _opening_clips(media: list[tuple[str, dict]], n: int, length: float, prefix: str) -> list[dict]:
    """`n` planos de material do próprio projeto somando `length` segundos."""
    from .director import _montage
    each, clips = length / n, _montage(media, length / n, n, 0.0, False)
    totals = {p: m.get("duration_s", 0) for p, m in media}
    out = []
    for i, c in enumerate(clips[:n]):
        if "in" in c:
            a = max(0.0, min(c["in"], totals[c["src"]] - each))
            c = c | {"in": round(a, 4), "out": round(min(totals[c["src"]], a + each), 4)}
        else:
            c = c | {"duration": round(each, 4)}
        out.append(c | {"id": f"{prefix}-{i + 1}"})
    got = sum(c.get("duration", c.get("out", 0) - c.get("in", 0)) for c in out)
    if len(out) < n or got < length - .1:
        raise OmniError(f"Material insuficiente para uma abertura de {length:.1f} s com planos de {each:.1f} s.")
    return out


def openings(project: str, style: str | dict, length: float = 4.0, calmer: float = 1.75,
             dimensions: list[str] | None = None) -> dict:
    """Duas aberturas originais: A segue o perfil; B varia só o ritmo (planos `calmer` vezes mais longos).
    Usa apenas material do projeto. Cor, legenda, títulos e áudio do projeto ficam como estão."""
    st = _resolve(style)
    wanted = dimensions or ["pacing", "transitions"]
    if bad := set(wanted) - {"pacing", "transitions"}:
        raise OmniError(f"Dimensões de abertura: pacing, transitions (recebido: {', '.join(sorted(bad))}).")
    shot = (st.get("pacing") or {}).get("shot_median_s")
    if not shot:
        raise OmniError("O perfil não tem ritmo medido (pacing.shot_median_s). Informe outra referência.")
    base = manifest(project)["timeline_version"]
    media = _materials(project, st.get("reference_id", ""))
    if not media:
        raise OmniError("O projeto não tem vídeo nem imagem próprios para montar a abertura.")
    tl = load_timeline(project, base) if base else None
    replaced, rest = [], []
    if tl:
        fps, pos = tl["fps"], layout(tl)
        cut = next((i for i, p in enumerate(pos) if p["start"] / fps >= length - 1e-6), len(pos))
        replaced, rest = tl["video"][:cut], copy.deepcopy(tl["video"][cut:])
        length = (pos[cut - 1]["start"] + pos[cut - 1]["frames"]) / fps
        if rest:  # a transição para o restante deixa de existir: a abertura entra com a duração exata
            length = pos[cut]["start"] / fps
            rest[0].pop("transition", None)
        if "pacing" not in wanted:
            shot = length / len(replaced)
    kinds = [k for k in (st.get("transitions") or {}).get("types", []) if k != "cut"]
    ratio = (st.get("transitions") or {}).get("ratio", 0)
    proposals = []
    for label, factor in (("A", 1.0), ("B", calmer)):
        n = max(1, round(length / (shot * factor)))
        soft = [i for i in range(1, n) if i % max(1, round(1 / ratio)) == 0] \
            if "transitions" in wanted and kinds and ratio > .02 else []
        # a sobreposição das transições encurta a montagem: os planos já saem com a sobra
        clips = _opening_clips(media, n, length + .2 * len(soft), f"ab{base + 1}{label}")
        for i in soft:
            clips[i]["transition"] = {"type": kinds[0], "duration": .2}
        new: dict[str, Any] = copy.deepcopy(tl) if tl else {"name": project, "meta": {}}
        new["video"] = clips + rest
        new["meta"] = new.get("meta", {}) | {"opening": [c["id"] for c in clips], "excluded": st.get("reference_id", "")}
        notes = [f"troca {len(replaced)} cena(s) iniciais por {len(clips)}"]
        if tl:  # a duração não muda: títulos, sons e marcadores ficam onde estão; só a fala antiga sai
            words = [w for w in tl["captions"]["words"] if w["start"] >= length - 1e-6]
            if lost := len(tl["captions"]["words"]) - len(words):
                notes.append(f"{lost} palavras de legenda saem com o trecho")
            new["captions"]["words"] = words
        new = validate(new)
        used = [c for c in new["video"][:n] if "transition" in c]
        starts = layout(new)
        end = (starts[len(clips) - 1]["start"] + starts[len(clips) - 1]["frames"]) / new["fps"]
        measured = {"shot_mean_s": round(sum(p["frames"] for p in starts[:len(clips)]) / len(clips) / new["fps"], 2),
                    "cuts": len(clips) - 1, "transitions": len(used), "opening_s": round(end, 2)}
        why = (f"{label}: {len(clips)} planos de cerca de {measured['shot_mean_s']} s "
               + ("seguindo o ritmo medido na referência" if factor == 1 else
                  f"(ritmo da referência x {factor:g}: mais calma)" if factor > 1 else
                  f"(ritmo da referência x {factor:g}: mais rápida)")
               + f"; {len(used)} transição(ões); imagens e som só do próprio projeto.")
        proposals.append(_pend(project, base, "opening", f"abertura {label}", new, {
            "label": label, "varied": None if factor == 1 else "pacing", "measured": measured, "explanation": why,
            "changes": notes}))
    return {"base_version": base, "dimensions": wanted, "kept_from_project": ["look", "captions", "titles", "audio", "mix"],
            "proposals": proposals}
