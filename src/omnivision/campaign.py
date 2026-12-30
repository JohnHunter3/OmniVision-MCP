"""Campanha: um registro de dados e de marca, várias peças (vídeos curtos e carrosséis) e um pacote de entrega.

É só coordenação: versões de timeline, render, design, voz, direitos e exportação são os módulos existentes.
Cada peça tem uma impressão das entradas que de fato usa; o resultado fica em `campanha/pieces/<peça>/<impressão>/`,
criado de uma vez. Mudar um dado só muda a impressão de quem o usa, e retomar não refaz nem duplica o que está pronto.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import time
from pathlib import Path

import numpy as np

from . import assets, captions, design, director, ocr, offers, projects, quality, render, voice, workflow
from .core import (OmniError, config, content_id, current_job, digest, file_lock, report, run, safe_path, tool,
                   write_atomic)
from .media import get_metadata
from .memory import fold
from .models import find_whisper_model
from .timeline import layout

FILE = "campaign.json"
PROFILES = {"vertical": {"width": 360, "height": 640, "fps": 24, "max_s": 30.0},
            "quadrado": {"width": 480, "height": 480, "fps": 24, "max_s": 30.0},
            "feed": {"width": 432, "height": 540, "fps": 24, "max_s": 30.0}}
BRAND = {"palette", "font", "tone", "pronunciation", "required", "forbidden", "voice_style"}
PIECE = {"video": {"id", "kind", "role", "format", "scenes", "required"},
         "carousel": {"id", "kind", "argument", "slides", "required"}}
SCENE = {"text", "caption", "title", "source", "in", "out", "speech", "says"}
PLACEHOLDER = re.compile(r"\{(\w+)\}")
TAIL = 0.3  # respiro depois de cada fala sintética, em segundos


# ------------------------------------------------------------------------------- definição
def _keys(obj) -> set[str]:
    return set(PLACEHOLDER.findall(json.dumps(obj, ensure_ascii=False)))


def _fill(text: str, data: dict) -> str:
    return PLACEHOLDER.sub(lambda m: data[m.group(1)], str(text))


def _texts(piece: dict) -> list[str]:
    """Tudo o que a peça diz ou escreve, ainda com os marcadores."""
    if piece["kind"] == "carousel":
        return [str(v) for s in piece["slides"] for v in (s.values() if isinstance(s, dict) else [s])]
    return [str(s[k]) for s in piece["scenes"] for k in ("text", "caption", "title") if s.get(k)]


def _check(c: dict) -> dict:
    if not c["data"] or not all(re.fullmatch(r"\w+", k) and isinstance(v, str) and v.strip() for k, v in c["data"].items()):
        raise OmniError("data precisa ser {nome: texto} com nomes sem espaços.")
    if extra := set(c["brand"]) - BRAND:
        raise OmniError(f"Campos de marca desconhecidos: {', '.join(sorted(extra))}. Use: {', '.join(sorted(BRAND))}")
    if c["brand"].get("voice_style") not in (None, "", "natural"):
        raise OmniError('voice_style deve ser "" ou "natural".')
    for name, p in c["profiles"].items():
        if set(p) != set(PROFILES["vertical"]):
            raise OmniError(f"Perfil {name} precisa de width, height, fps e max_s.")
    ids = [str(p.get("id", "")) for p in c["pieces"]]
    if not c["pieces"] or len(set(ids)) != len(ids) or not all(re.fullmatch(r"[a-z0-9_-]{1,30}", i) for i in ids):
        raise OmniError("pieces precisa de ids únicos com letras minúsculas, números, - ou _.")
    for p in c["pieces"]:
        kind = p.get("kind")
        if kind not in PIECE or set(p) - PIECE[kind]:
            raise OmniError(f"Peça {p['id']}: kind video ou carousel; campos aceitos: {sorted(PIECE.get(kind, []))}")
        if kind == "carousel" and not p.get("slides"):
            raise OmniError(f"Peça {p['id']}: faltam slides.")
        if kind == "video":
            if p.get("format", "vertical") not in c["profiles"]:
                raise OmniError(f"Peça {p['id']}: format deve ser um de {', '.join(c['profiles'])}")
            if not p.get("scenes"):
                raise OmniError(f"Peça {p['id']}: faltam scenes.")
            for s in p["scenes"]:
                if set(s) - SCENE or not s.get("source") or not s.get("text"):
                    raise OmniError(f"Peça {p['id']}: cada cena precisa de text e source; aceita {sorted(SCENE)}")
                if not isinstance(s.get("says") or {}, dict):
                    raise OmniError(f"Peça {p['id']}: says é um objeto com a chave do dado e como ela é dita, por exemplo {{\"preco\": \"quarenta e nove e noventa\"}}.")
                if not s["source"].startswith("color:") and str(Path(s["source"]).resolve()) not in c["sources"]:
                    raise OmniError(f"Peça {p['id']}: {Path(s['source']).name} não está entre as fontes permitidas.")
        used = _keys([p, c["brand"].get("required", [])])
        if unknown := used - set(c["data"]):
            raise OmniError(f"Peça {p['id']} usa dados inexistentes: {', '.join(sorted(unknown))}")
    return c


def define_campaign(name: str, data: dict, pieces: list[dict], brand: dict | None = None,
                    sources: list[str] | None = None, profiles: dict | None = None, use: str = "publicacao") -> dict:
    """Cria a campanha. Textos usam {dado}. use: uso que as fontes precisam ter declarado para entrar na entrega.

    brand aceita voice_style="natural": narração mais expressiva, que demora mais e precisa do modelo de transcrição.
    """
    if use not in assets.USES:
        raise OmniError(f"use deve ser um de: {', '.join(assets.USES)}")
    files = [str(safe_path(s)) for s in sources or []]
    c = _check({"data": dict(data), "brand": dict(brand or {}), "profiles": PROFILES | (profiles or {}),
                "sources": files, "pieces": [dict(p) for p in pieces], "use": use})
    made = projects.create_project(name, sources=files)
    _write(Path(made["path"]), c | {"name": name, "history": [], "approvals": {}, "built": {}, "heard": {}})
    return {"campaign": made["project"], "pieces": [p["id"] for p in pieces], "next": "plan_campaign"}


def _load(campaign: str) -> tuple[Path, dict]:
    d = projects.folder(campaign)
    if not (d / FILE).is_file():
        raise OmniError(f"O projeto {campaign} não é uma campanha.")
    return d, json.loads((d / FILE).read_text(encoding="utf-8"))


def _write(d: Path, c: dict) -> None:
    write_atomic(d / FILE, json.dumps(c, ensure_ascii=False, indent=1))


@contextlib.contextmanager
def _edit(campaign: str):
    with file_lock(projects.folder(campaign) / ".campaign.lock"):
        d, c = _load(campaign)
        yield d, c
        _write(d, c)


# ------------------------------------------------------------------------------ dependências
def _scene_keys(scene: dict) -> set[str]:
    return _keys([scene.get("text"), scene.get("caption"), scene.get("title")]) | set(scene.get("says") or {})


def _spoken(text: str, brand: dict) -> str:
    for term, say in (brand.get("pronunciation") or {}).items():
        text = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lambda _: say, text)
    return text


def _sources(piece: dict) -> list[str]:
    return sorted({s["source"] for s in piece.get("scenes", []) if not s["source"].startswith("color:")})


def _required(c: dict, piece: dict) -> list[str]:
    return [*c["brand"].get("required", []), *piece.get("required", [])]


def _fingerprint(c: dict, piece: dict, level: str) -> str:
    """Só o que entra no resultado: texto resolvido, mídia, marca aplicada, perfil e qualidade."""
    data, brand = c["data"], c["brand"]
    look = {k: brand.get(k) for k in ("palette", "font")}
    if piece["kind"] == "carousel":
        return digest([[_fill(t, data) for t in _texts(piece)], look, level])
    scenes = []
    for s in piece["scenes"]:
        src = s["source"]
        media = src if src.startswith("color:") else content_id(Path(src)) if Path(src).is_file() else "ausente"
        filled = {k: _fill(s[k], data) for k in ("text", "caption", "title") if s.get(k)}
        scenes.append([filled, media, s.get("in"), s.get("out"), bool(s.get("speech")),
                       None if s.get("speech") else _spoken(filled["text"], brand)])
    # só entra quando pedido: as peças prontas e aprovadas com a voz padrão continuam valendo
    style = [_voice_style(c, piece)] if _voice_style(c, piece) else []
    return digest([scenes, look, c["profiles"][piece.get("format", "vertical")], level, *style])


def _voice_style(c: dict, piece: dict) -> str:
    """Estilo da voz sintética da peça; vazio na voz padrão e em peça sem narração."""
    narrated = any(not s.get("speech") for s in piece.get("scenes", []))
    return (c["brand"].get("voice_style") or "") if narrated else ""


def _value_in(value: str, heard: str) -> bool:
    """A fala apresenta o valor como o da oferta? Sem número, vale a sequência de palavras."""
    if offers.numbers(value):
        return offers.assess(value, heard)["situation"] == "confirmada"
    return bool(director._hits(director._tokens(heard), director._tokens(value)))


def _in_scene(words: list[dict], a: float, b: float) -> list[dict]:
    """Use a mesma janela para conferir a fala e para montar as legendas."""
    return [w for w in words if a <= w["start"] < b and w["end"] <= b + 0.05]


def _cut_numbers(words: list[dict], a: float, b: float) -> list[str]:
    """Números que o corte parte no começo ou no fim: soam na peça, mas não chegam inteiros à conferência."""
    inside = _in_scene(words, a, b)
    edge = [w["w"] for w in words if w not in inside and w["end"] > a + 0.05 and w["start"] < b - 0.05]
    spelled = (set(offers.ONES) | set(offers.TENS) | set(offers.HUNDREDS)) - {"um", "uma"}  # quase sempre artigo
    return [w for w in edge if re.search(r"\d", w) or fold(w).strip(".,!?") in spelled]


def _mark(c: dict, piece: dict, n: int, key: str) -> str:
    """O que uma confirmação manual confirmou. Mudou o dado, a mídia, o trecho ou o texto, ela deixa de valer."""
    s = piece["scenes"][n]
    src = s["source"]
    media = src if src.startswith("color:") else content_id(Path(src)) if Path(src).is_file() else "ausente"
    written = [_fill(s[k], c["data"]) for k in ("text", "caption", "title") if s.get(k)]
    return digest([key, c["data"].get(key), media, s.get("in"), s.get("out"), written, (s.get("says") or {}).get(key)])


def _confirmed(c: dict, piece: dict, n: int, key: str, mark: str) -> dict:
    """{} sem confirmação; senão quem, quando e se ainda vale."""
    got = (c.get("confirmations") or {}).get(f"{piece['id']}/{n}/{key}")
    return {} if not got else {k: got[k] for k in ("by", "note", "at")} | {"valid": got["mark"] == mark}


def _scene_heard(c: dict, scene: dict) -> list[dict] | None:
    """Palavras transcritas da fonte inteira. None quando ainda não houve transcrição."""
    src = scene["source"]
    return None if src.startswith("color:") else c["heard"].get(content_id(Path(src)))


def _window(scene: dict) -> tuple[float, float]:
    return float(scene.get("in", 0)), float(scene.get("out", "inf"))


def _facts(c: dict, piece: dict) -> list[dict]:
    """Situação de cada dado nas falas gravadas, com o trecho que a sustenta. Só conta o que está dentro do corte."""
    data, rows = c["data"], []
    for n, scene in enumerate(piece.get("scenes", [])):
        src = scene["source"]
        if not scene.get("speech") or not src.startswith("color:") and not Path(src).is_file():
            continue
        words, (a, b) = _scene_heard(c, scene), _window(scene)
        heard = None if words is None else " ".join(w["w"] for w in _in_scene(words, a, b))
        where = {"scene": n + 1, "source": Path(src).name, "interval": [a, None if b == float("inf") else b]}
        for key in sorted(_scene_keys(scene)):
            row = {"key": key, "value": data[key]} | where
            declared = (scene.get("says") or {}).get(key)
            told = _confirmed(c, piece, n, key, _mark(c, piece, n, key))
            if told and told["valid"]:
                row |= {"situation": "confirmada_manualmente", "confirmation": told}
            elif declared is not None:
                same = director._tokens(declared) == director._tokens(data[key])
                row |= {"situation": "confirmada_manualmente" if same else "conflitante", "evidence": [f"says: {declared}"]}
            elif heard is None:
                row["situation"] = "nao_verificada"
            elif offers.numbers(data[key]):
                row |= {k: v for k, v in offers.assess(data[key], heard, _fill(scene["text"], data)).items() if v}
            else:
                row["situation"] = "confirmada" if _value_in(data[key], heard) else "ausente"
            if told and not told["valid"]:
                row["confirmation"] = told  # fica à vista: foi confirmado antes, mas algo mudou
            if heard and "evidence" not in row:
                row["evidence"] = [heard[:120]]
            rows.append(row)
        if heard and (notes := offers.conditions(heard)):
            rows.append({"key": None, "situation": "nao_verificada", "note": "ressalvas ditas na fala", "evidence": notes} | where)
        known = {m.value for v in data.values() for m in offers.mentions(v)}
        for m in offers.mentions(heard or ""):
            if m.money and m.role == "price" and m.value not in known:
                rows.append({"key": None, "value": f"R$ {m.value}", "situation": "nao_verificada", "evidence": [m.context],
                             "note": "a fala cita um preço que não está nos dados"} | where)
    return rows


def _problems(c: dict, piece: dict) -> tuple[list[str], list[str]]:
    """(bloqueios, conferências pendentes) sem executar nada pesado."""
    data, blocks, pending = c["data"], [], []
    said = [_fill(t, data) for t in _texts(piece)]
    written = list(said)
    facts = _facts(c, piece)
    for n, scene in enumerate(piece.get("scenes", [])):
        src = scene["source"]
        if not src.startswith("color:") and not Path(src).is_file():
            blocks.append(f"fonte ausente: {Path(src).name}")
            continue
        if not scene.get("speech"):
            continue
        mine = [f for f in facts if f["scene"] == n + 1 and f["key"]]
        words = _scene_heard(c, scene)
        if words and any(f["situation"] != "confirmada_manualmente" for f in mine) and (cut := _cut_numbers(words, *_window(scene))):
            blocks.append(f"revisar: o corte em {Path(src).name} parte a fala de “{' '.join(cut)}”; ajuste in/out ou "
                          "confirme com confirm_fact")
        for f in mine:
            heard = f"(trecho: “{' / '.join(f.get('evidence', []))}”)"
            if f["situation"] == "nao_verificada":
                pending.append(f"confirmar {f['key']} na fala de {f['source']} (transcrição na construção)")
            elif f["situation"] == "conflitante" and (scene.get("says") or {}).get(f["key"]) is not None:
                blocks.append(f"conflito com fala gravada: a gravação diz {f['key']} = “{scene['says'][f['key']]}”, o dado é “{f['value']}”")
            elif f["situation"] == "conflitante" and f.get("role"):
                blocks.append(f"conflito com fala gravada: {f['source']} nega {f['key']} = “{f['value']}” {heard}")
            elif f["situation"] in ("conflitante", "ausente"):
                blocks.append(f"conflito com fala gravada: {f['key']} = “{f['value']}” não foi ouvido em {f['source']} {heard}")
            elif f["situation"] == "ambigua":
                blocks.append(f"revisar: em {f['source']}, {f['key']} = “{f['value']}” parece {f['role']} {heard}; confirme com confirm_fact")
        if words and (inside := _in_scene(words, *_window(scene))):
            said.append(" ".join(w["w"] for w in inside))
    if _voice_style(c, piece) and not find_whisper_model():
        blocks.append("a voz natural precisa do modelo de transcrição: omnivision models install whisper-small")
    stream = director._tokens(" ".join(said))
    for term in c["brand"].get("forbidden", []):
        if director._hits(stream, director._tokens(term)):
            blocks.append(f"termo proibido: {term}")
    for term in _required(c, piece):
        if not director._hits(stream, director._tokens(_fill(term, data))):
            blocks.append(f"falta o obrigatório: {_fill(term, data)}")
    for h in c["history"]:  # valor antigo digitado à mão não acompanha o registro
        old, new = h["old"], data.get(h["key"], "")
        if old != new and old not in new and any(old in t for t in written):
            blocks.append(f"valor antigo de {h['key']} escrito na peça: “{old}”")
    return list(dict.fromkeys(blocks)), pending


def _result(d: Path, piece: str, fp: str) -> dict | None:
    f = d / "pieces" / piece / fp / "done.json"
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def _state(d: Path, c: dict, piece: dict) -> dict:
    pid = piece["id"]
    built = c["built"].get(pid) or {}
    level = built.get("quality", "preview")
    fp = _fingerprint(c, piece, level)
    blocks, pending = _problems(c, piece)
    done = _result(d, pid, fp)
    facts = _facts(c, piece) + ([] if blocks else _screen_facts(c, piece, done))
    blocks += [f"revisar: a tela mostra “{f['value']}”, que não está nos dados (cena {f['scene']}); corrija ou confirme com confirm_fact"
               for f in facts if f["situation"] == "conflitante" and f.get("origin") == "tela"]
    approval = c["approvals"].get(pid)
    # uma pessoa aprovou esta mesma peça antes de existir a leitura de papéis: a dúvida fica à vista, mas não desfaz a aprovação
    old = bool(approval and approval.get("rules", 0) < offers.RULES and approval["fingerprint"] == fp and done and all(b.startswith("revisar:") for b in blocks))
    notes, blocks = (blocks, []) if old else ([], blocks)
    status = "bloqueada" if blocks else "pronta" if done else "desatualizada" if built else "pendente"
    valid = status == "pronta" and approval and approval["fingerprint"] == fp
    return {"id": pid, "kind": piece["kind"], "status": status, "fingerprint": fp, "quality": level,
            "data": sorted(_keys([piece, _required(c, piece)]) | {k for s in piece.get("scenes", []) for k in _scene_keys(s)}),
            "sources": [Path(s).name for s in _sources(piece)], "blocks": blocks, "pending": pending, "facts": facts,
            **({"review_notes": notes} if notes else {}),
            "technical": done["validation"] if done and not blocks else None,
            "approval": ({k: approval[k] for k in ("by", "simulated", "at")} if valid else None),
            "approval_status": "aprovada" if valid else "invalidada" if approval else "aguardando"}


def _read_screen(video: Path, tl: dict) -> list[dict]:
    """Valores em dinheiro lidos num quadro do meio de cada cena do vídeo pronto."""
    rows = []
    for n, (c, pos) in enumerate(zip(tl["video"], layout(tl)), 1):
        t = (pos["start"] + pos["frames"] / 2) / tl["fps"]
        items = [i for i in ocr.extract_text(str(video), t)["items"] if i["confidence"] >= 0.9]
        rows.append({"scene": n, "t": round(t, 2), "values": sorted({m.value for i in items for m in offers.mentions(i["text"]) if m.money}),
                     "text": " | ".join(i["text"] for i in items)[:160]})
    return rows


def _screen_facts(c: dict, piece: dict, done: dict | None) -> list[dict]:
    """Compara o que a tela mostra com o texto da peça e os dados. OCR erra: o que não foi lido fica como não verificado."""
    rows = []
    for row in (done or {}).get("screen") or []:
        n = row["scene"] - 1
        scene = piece["scenes"][n]
        words = _scene_heard(c, scene) if scene.get("speech") else None
        texts = [_fill(scene[k], c["data"]) for k in ("text", "caption", "title") if scene.get(k)] + list(c["data"].values())
        texts.append(" ".join(w["w"] for w in _in_scene(words, *_window(scene))) if words else "")
        known = {m.value for t in texts for m in offers.mentions(t)}
        whole = {v.split(",")[0] for v in known}
        base = {"origin": "tela", "scene": row["scene"], "evidence": [row["text"]], "t": row["t"]}
        for value in row["values"]:
            if value in known:
                continue
            key = f"tela:{value}"
            told = _confirmed(c, piece, n, key, _mark(c, piece, n, key))
            # leitura partida não é conflito: "R$ 49" (centavos pequenos) ou "e noventa centavos" (legenda em dois blocos)
            sure = value.split(",")[0] not in whole and not (value.startswith("0,") and any(k.endswith(value[1:]) for k in known))
            rows.append(base | {"key": key, "value": f"R$ {value}", "situation": "confirmada_manualmente" if told and told["valid"] else
                                "conflitante" if sure else "nao_verificada"} | ({"confirmation": told} if told else {}))
        for m in offers.mentions(_fill(scene.get("title", ""), c["data"])):
            if m.money:
                seen = m.value in row["values"]
                rows.append(base | {"key": None, "value": f"R$ {m.value}", "situation": "confirmada" if seen else "nao_verificada"})
    return rows


def confirm_fact(campaign: str, piece: str, key: str, by: str, note: str = "", scene: int = 1) -> dict:
    """Uma pessoa confirma um dado que a conferência automática não resolveu (key de facts em campaign_status).

    Guarda quem, quando e o que foi confirmado. Se o dado, a mídia, o corte ou o texto mudar, a confirmação deixa de valer.
    """
    if not by.strip():
        raise OmniError("Informe quem confirma.")
    with _edit(campaign) as (d, c):
        found = next((p for p in c["pieces"] if p["id"] == piece), None)
        if not found:
            raise OmniError(f"Peça inexistente: {piece}")
        fact = next((f for f in _state(d, c, found)["facts"] if f["key"] == key and f["scene"] == scene), None)
        if not fact:
            raise OmniError(f"Nada a confirmar em {piece}, cena {scene}: {key}")
        c.setdefault("confirmations", {})[f"{piece}/{scene - 1}/{key}"] = {
            "mark": _mark(c, found, scene - 1, key), "by": by.strip(), "note": note, "was": fact["situation"],
            "value": fact["value"], "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        state = _state(d, c, found)
    projects.log_event(campaign, "dado confirmado", piece=piece, key=key, by=by.strip())
    return {"campaign": campaign, "piece": piece, "key": key, "was": fact["situation"], "status": state["status"], "blocks": state["blocks"]}


def campaign_status(campaign: str) -> dict:
    """Situação de cada peça: dados e fontes de que depende, bloqueios, validação técnica e aprovação (separadas)."""
    d, c = _load(campaign)
    return {"campaign": campaign, "data": c["data"], "pieces": [_state(d, c, p) for p in c["pieces"]]}


def _cost(d: Path, c: dict, piece: dict) -> dict:
    seconds = sum(len(_fill(s["text"], c["data"])) / 15 + TAIL for s in piece.get("scenes", []))
    size = {"slides": len(piece["slides"])} if piece["kind"] == "carousel" else {"video_s": round(seconds, 1)}
    measured = {}
    for f in (d / "pieces").glob("*/*/done.json"):
        r = json.loads(f.read_text(encoding="utf-8"))
        if r["kind"] == piece["kind"] and r.get("voice_style", "") == _voice_style(c, piece):  # a natural demora mais
            measured.setdefault(f.parent.parent.name, []).append(r["seconds"])
    values = measured.get(piece["id"]) or [v for vs in measured.values() for v in vs]
    return size | {"estimate_s": round(sum(values) / len(values), 1) if values else None,
                   "basis": "média do medido nesta campanha" if values else "sem medição ainda"}


def plan_campaign(campaign: str) -> dict:
    """Simulação sem efeitos: o que seria construído ou reaproveitado, o custo e o que está bloqueado."""
    d, c = _load(campaign)
    rows = []
    for p in c["pieces"]:
        s = _state(d, c, p)
        action = "bloquear" if s["blocks"] else "reaproveitar" if s["status"] == "pronta" else "construir"
        rows.append({k: s[k] for k in ("id", "kind", "status", "data", "sources", "blocks", "pending")}
                    | {"action": action} | ({"cost": _cost(d, c, p)} if action == "construir" else {}))
    build = [r for r in rows if r["action"] == "construir"]
    return {"campaign": campaign, "pieces": rows, "voice_style": c["brand"].get("voice_style") or "padrao",
            "build": len(build), "reuse": sum(r["action"] == "reaproveitar" for r in rows),
            "blocked": sum(r["action"] == "bloquear" for r in rows),
            "estimate_s": (round(sum(r["cost"]["estimate_s"] for r in build), 1)
                           if all(r["cost"]["estimate_s"] is not None for r in build) else None),
            "note": "Nada foi criado nem alterado."}


def update_campaign(campaign: str, data: dict | None = None, brand: dict | None = None,
                    pieces: list[dict] | None = None, dry_run: bool = False) -> dict:
    """Altera dados, marca ou peças (por id) e diz quais peças são afetadas. dry_run só mostra."""
    with file_lock(projects.folder(campaign) / ".campaign.lock"):
        d, c = _load(campaign)
        before = {p["id"]: _state(d, c, p) for p in c["pieces"]}
        history = [{"key": k, "old": c["data"][k], "new": v, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                   for k, v in (data or {}).items() if k in c["data"] and c["data"][k] != v]
        by_id = {p["id"]: p for p in c["pieces"]} | {p["id"]: dict(p) for p in pieces or []}
        new = c | {"data": c["data"] | (data or {}), "brand": c["brand"] | (brand or {}),
                   "pieces": list(by_id.values()), "history": c["history"] + history}
        _check(new)
        affected, unchanged = [], []
        for p in new["pieces"]:
            now, old = _state(d, new, p), before.get(p["id"])
            same = old and (now["fingerprint"], now["blocks"]) == (old["fingerprint"], old["blocks"])
            if same:
                unchanged.append(p["id"])
            else:
                affected.append({"id": p["id"], "status": now["status"], "blocks": now["blocks"],
                                 "approval_invalidated": bool(old and old["approval"] and not now["approval"])})
        if not dry_run:
            _write(d, new)
    if not dry_run:
        projects.log_event(campaign, "campanha alterada", data=sorted(data or {}), pieces=[a["id"] for a in affected])
    return {"campaign": campaign, "dry_run": dry_run, "affected": affected, "unchanged": unchanged}


# -------------------------------------------------------------------------------- construção
def _narration(d: Path, text: str, style: str = "") -> dict:
    """Fala sintética (voz F1), guardada por conteúdo e estilo: cena que não mudou não é sintetizada de novo."""
    cache = d / "assets" / f"fala_{digest([text, 'F1', 'pt'] + [style] * bool(style))}"
    wav, meta = cache.with_suffix(".wav"), cache.with_suffix(".json")
    if not (wav.is_file() and meta.is_file()):
        made = voice.narrate(text, voice="F1", language="pt", style=style)
        shutil.move(made["path"], wav)
        write_atomic(meta, json.dumps({"duration_s": made["duration_s"], "words": made["words"]}, ensure_ascii=False))
    return json.loads(meta.read_text(encoding="utf-8")) | {"path": str(wav)}


def _words(text: str, start: float, seconds: float) -> list[dict]:
    """Legenda com o texto escrito (não o de pronúncia), repartido pela duração da fala."""
    return voice._word_times(text, start, np.ones(max(1, int(seconds * 100)), np.float32), 100)


def _heard(campaign: str, src: str) -> list[dict]:
    key = content_id(Path(src))
    if (words := _load(campaign)[1]["heard"].get(key)) is None:
        words = director._words(src, "pt")
        with _edit(campaign) as (_, c):
            c["heard"][key] = words
    return words


def _timeline(campaign: str, d: Path, c: dict, piece: dict) -> dict:
    profile = c["profiles"][piece.get("format", "vertical")]
    brand, data = c["brand"], c["data"]
    video, audio, titles, words, at = [], [], [], [], 0.0
    for i, s in enumerate(piece["scenes"]):
        report(i / len(piece["scenes"]) * 0.3, f"{piece['id']}: cena {i + 1}")
        text = _fill(s.get("caption") or s["text"], data)
        if s.get("speech"):
            total = get_metadata(s["source"])["duration_s"]
            a, b = float(s.get("in", 0)), min(float(s.get("out", total)), total)
            if "says" in s:
                words += _words(text, at, b - a)
            else:
                words += [w | {"start": round(at + w["start"] - a, 3), "end": round(at + w["end"] - a, 3)}
                          for w in _in_scene(_heard(campaign, s["source"]), a, b)]
            video.append({"src": s["source"], "in": a, "out": b})
            length = b - a
        else:
            said = _narration(d, _spoken(_fill(s["text"], data), brand), _voice_style(c, piece))
            length = said["duration_s"] + TAIL
            words += _words(text, at, said["duration_s"])
            audio.append({"src": said["path"], "role": "voice", "at": round(at, 3)})
            src = s["source"]
            clip = {"src": src, "duration": round(length, 3), "mute": True}
            if not src.startswith("color:") and get_metadata(src)["type"] == "video":
                start = float(s.get("in", 0))
                if start + length > get_metadata(src)["duration_s"] + 0.05:
                    raise OmniError(f"{Path(src).name} é curto demais para a fala de {length:.1f} s.")
                clip |= {"in": start}
            video.append(clip)
        if s.get("title"):
            titles.append({"text": _fill(s["title"], data), "at": round(at, 3), "duration": round(length, 3)})
        at += length
    if at > profile["max_s"] + 0.05:
        raise OmniError(f"A peça tem {at:.1f} s e o perfil permite {profile['max_s']:g} s.")
    style = {}
    if palette := brand.get("palette"):
        style["accent"] = palette[min(1, len(palette) - 1)]
    if brand.get("font"):
        style["font"] = brand["font"]
    tl = {"name": piece["id"], "width": profile["width"], "height": profile["height"], "fps": profile["fps"],
          "video": video, "audio": audio, "titles": titles, "captions": {"words": words, "style": style}}
    return tl


def _piece_project(campaign: str, pid: str) -> str:
    name = f"{projects.slug(campaign)[:28]} {pid}"
    try:
        projects.folder(name)
    except OmniError:
        projects.create_project(name)
    return projects.slug(name)


def _build_video(campaign: str, d: Path, c: dict, piece: dict, out: Path, level: str) -> dict:
    tl = _timeline(campaign, d, c, piece)
    project = _piece_project(campaign, piece["id"])
    from .timeline import validate
    tl = validate(tl)
    current = projects.manifest(project)["timeline_version"]
    if current and projects.load_timeline(project, current) == tl:
        version = current  # retomada: a versão já salva vale
    else:
        version = projects.save_timeline(project, tl, f"campanha {campaign}")["version"]
    made = render.render(tl, out / "video.mp4", quality=level)
    w, h = (int(v) for v in made["render_resolution"].split("x"))
    check = quality.validate_media(str(out / "video.mp4"),
                                   {"width": w, "height": h, "duration_s": made["duration_s"], "audio": True})
    if not check["valid"]:
        raise OmniError(f"Validação técnica reprovada: {check['issues']}")
    write_atomic(out / "legendas.srt", captions.render(tl["captions"]["words"], "srt", tl["width"], tl["height"]))
    run([tool("ffmpeg"), "-v", "error", "-nostdin", "-y", "-ss", f"{made['duration_s'] / 2:.3f}",
         "-i", str(out / "video.mp4"), "-frames:v", "1", str(out / "miniatura.jpg")])
    return {"project": project, "version": version, "screen": _read_screen(out / "video.mp4", tl),
            "validation": {"ok": True, "resolution": made["render_resolution"], "duration_s": made["duration_s"],
                           "decoded": True}}


def _build_carousel(campaign: str, c: dict, piece: dict, out: Path) -> dict:
    slides = [_fill(s, c["data"]) if isinstance(s, str) else {k: _fill(v, c["data"]) for k, v in s.items()}
              for s in piece["slides"]]
    options = {k: v for k, v in (("palette", c["brand"].get("palette")), ("font", c["brand"].get("font"))) if v}
    project = _piece_project(campaign, piece["id"])
    made = design.create_carousel(slides, project=project, name=piece["id"], **options)
    for n, slide in enumerate(made["slides"], 1):
        shutil.copy2(slide["png"], out / f"slide_{n:02d}.png")
        shutil.copy2(slide["path"], out / f"slide_{n:02d}.svg")
    if not made["validation"]["ok"]:
        raise OmniError(f"Arte reprovada na validação: {made['validation']['issues'][:3]}")
    return {"project": project, "validation": {"ok": True, "slides": len(made["slides"]),
                                               "score": made["validation"]["score"]}}


def build_campaign(campaign: str, pieces: list[str] | None = None, quality: str = "preview") -> dict:
    """Constrói só o que falta ou mudou. Cancelado (cancel_job), pode ser chamado de novo sem duplicar."""
    if quality not in ("preview", "final"):
        raise OmniError("quality deve ser preview ou final.")
    d, c = _load(campaign)
    if unknown := set(pieces or []) - {p["id"] for p in c["pieces"]}:
        raise OmniError(f"Peças inexistentes: {', '.join(sorted(unknown))}")
    wanted = [p for p in c["pieces"] if not pieces or p["id"] in pieces]
    built, reused, blocked, failed = [], [], {}, {}
    with file_lock(d / ".build.lock"):
        for i, piece in enumerate(wanted):
            pid = piece["id"]
            report(i / len(wanted), f"peça {pid}")
            c = _load(campaign)[1]
            blocks, pending = _problems(c, piece)
            if not blocks and pending:  # só agora, na construção, a fala é transcrita
                for s in piece["scenes"]:
                    if s.get("speech") and "says" not in s:
                        _heard(campaign, s["source"])
                c = _load(campaign)[1]
                blocks, pending = _problems(c, piece)
                blocks.extend(pending)
            if blocks:
                blocked[pid] = blocks
                continue
            fp = _fingerprint(c, piece, quality)
            final = d / "pieces" / pid / fp
            if _result(d, pid, fp):
                reused.append(pid)
            else:
                part = final.with_name(f".{fp}.part")
                shutil.rmtree(part, ignore_errors=True)
                shutil.rmtree(final, ignore_errors=True)
                part.mkdir(parents=True)
                started = time.monotonic()
                try:
                    info = (_build_video(campaign, d, c, piece, part, quality) if piece["kind"] == "video"
                            else _build_carousel(campaign, c, piece, part))
                    report((i + 0.9) / len(wanted), f"{pid}: pronta")
                    write_atomic(part / "done.json", json.dumps(
                        info | {"kind": piece["kind"], "fingerprint": fp, "quality": quality,
                                "voice_style": _voice_style(c, piece),
                                "seconds": round(time.monotonic() - started, 2)}, ensure_ascii=False, indent=1))
                    os.rename(part, final)
                    built.append(pid)
                except OmniError as exc:
                    if current_job.get().cancel.is_set() or "cancelado" in str(exc):
                        raise
                    failed[pid] = str(exc)
                    continue
                finally:
                    shutil.rmtree(part, ignore_errors=True)
            with _edit(campaign) as (_, state):
                state["built"][pid] = {"fingerprint": fp, "quality": quality}
    projects.log_event(campaign, "campanha construída", built=built, reused=reused, blocked=sorted(blocked))
    c = _load(campaign)[1]
    review = {p["id"]: s["blocks"] for p in wanted if p["id"] in built + reused and (s := _state(d, c, p))["blocks"]}
    return {"campaign": campaign, "built": built, "reused": reused, "blocked": blocked, "failed": failed} | (
        {"review": review} if review else {})


def approve_piece(campaign: str, piece: str, by: str, note: str = "", simulated: bool = False) -> dict:
    """Registra o julgamento de uma pessoa sobre a versão atual. Validação técnica não aprova nada."""
    if not by.strip():
        raise OmniError("Informe quem aprova.")
    with _edit(campaign) as (d, c):
        match = [p for p in c["pieces"] if p["id"] == piece]
        if not match:
            raise OmniError(f"Peça inexistente: {piece}")
        state = _state(d, c, match[0])
        if state["status"] != "pronta":
            raise OmniError(f"Só se aprova peça pronta; {piece} está {state['status']}.")
        c["approvals"][piece] = {"fingerprint": state["fingerprint"], "by": by.strip(), "note": note,
                                 "simulated": simulated, "rules": offers.RULES, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    projects.log_event(campaign, "peça aprovada", piece=piece, simulated=simulated)
    return {"piece": piece, "approval_status": "aprovada", "simulated": simulated}


# ----------------------------------------------------------------------------------- entrega
def _private_marks() -> list[bytes]:
    cfg = config()
    return [str(p).encode() for p in (Path.home(), cfg.studio_dir, cfg.cache_dir, cfg.exports_dir)]


def _files(root: Path) -> list[Path]:
    return sorted(p for p in root.rglob("*") if p.is_file())


def _licensed(c: dict, piece: dict) -> list[str]:
    """Fontes da peça sem o uso da campanha declarado (sem declaração conta como não autorizado)."""
    with assets._db() as con:
        table = {r["scope"]: r for r in con.execute("SELECT * FROM rights")}
    return [Path(s).name for s in _sources(piece)
            if not ((r := assets._rights(s, table)) and c["use"] in r["uses"] and not r.get("expired"))]


def _editable(campaign: str, done: dict, dest: Path, private: set[str]) -> list[dict]:
    """Projeto Kdenlive pelo exportador existente; originais saem do pacote e ficam para religar."""
    made = Path(workflow.export_project(done["project"], ["pacote"], done["version"])["files"]["pacote"])
    shutil.copytree(made.parent, dest)
    shutil.rmtree(made.parent)  # a cópia intermediária contém os originais
    relink = []
    for f in _files(dest / "media") if (dest / "media").is_dir() else []:
        sha = content_id(f)
        if sha in private:
            relink.append({"file": f"{dest.parent.name}/{dest.name}/media/{f.name}", "content_id": sha})
            f.unlink()
    return relink


def export_campaign(campaign: str, approved_only: bool = False) -> dict:
    """Pacote de entrega com índice, manifesto, limitações e instruções; sem originais nem caminhos pessoais."""
    d, c = _load(campaign)
    states = {p["id"]: _state(d, c, p) for p in c["pieces"]}
    out = projects.out_file(campaign, "editable", f"{projects.slug(campaign)}_entrega")
    part = out.with_name(f".{out.name}.part")
    shutil.rmtree(part, ignore_errors=True)
    part.mkdir()
    included, excluded, relink = [], {}, []
    try:
        for i, piece in enumerate(c["pieces"]):
            pid, s = piece["id"], states[piece["id"]]
            report(i / len(c["pieces"]), f"empacotando {pid}")
            if s["status"] != "pronta":
                excluded[pid] = s["blocks"] or [f"peça {s['status']}"]
            elif unlicensed := _licensed(c, piece):
                excluded[pid] = [f"sem direito de {c['use']} declarado: {', '.join(unlicensed)}"]
            elif approved_only and s["approval_status"] != "aprovada":
                excluded[pid] = ["sem aprovação"]
            else:
                source = d / "pieces" / pid / s["fingerprint"]
                dest = part / "pecas" / pid
                shutil.copytree(source, dest, ignore=shutil.ignore_patterns("done.json"))
                done = _result(d, pid, s["fingerprint"])
                if piece["kind"] == "video":
                    private = {content_id(Path(p)) for p in _sources(piece)}
                    relink += _editable(campaign, done, dest / "editavel", private)
                included.append({"id": pid, "kind": piece["kind"], "data": {k: c["data"][k] for k in s["data"]},
                                 "source_ids": sorted(content_id(Path(p)) for p in _sources(piece)),
                                 "fingerprint": s["fingerprint"], "quality": s["quality"],
                                 "technical_validation": done["validation"], "approval_status": s["approval_status"],
                                 "approval": s["approval"]})
        if not included:
            raise OmniError(f"Nenhuma peça pode ser entregue: {excluded}")
        synthetic = any(not s.get("speech") for p in c["pieces"] for s in p.get("scenes", []))
        limits = [f"Peça fora do pacote — {k}: {'; '.join(v)}" for k, v in excluded.items()]
        limits += [f"Religar mídia original (não incluída): {r['file']} (conteúdo {r['content_id']})" for r in relink]
        limits += [f"Sem aprovação humana: {p['id']}" for p in included if p["approval_status"] != "aprovada"]
        limits += [f"Aprovação SIMULADA, não é decisão de uma pessoa: {p['id']}" for p in included
                   if (p["approval"] or {}).get("simulated")]
        limits += ["Legendas estilizadas, títulos e mixagem estão no render; no projeto Kdenlive podem não ser editáveis.",
                   "Os arquivos .kdenlive não foram abertos na interface do editor.",
                   "Os perfis de formato são de teste; não atestam conformidade com nenhuma rede social."]
        if synthetic:
            limits.append("A locução é sintética (voz local F1).")
        index = [f"# Entrega: {c['name']}", "", "Ver LIMITACOES.md, manifesto.json e REABRIR.md.", ""]
        index += [f"- {p['id']} ({p['kind']}): pecas/{p['id']}/ — validação técnica ok; aprovação {p['approval_status']}"
                  for p in included]
        write_atomic(part / "INDICE.md", "\n".join(index) + "\n")
        write_atomic(part / "LIMITACOES.md", "# Limitações\n\n" + "".join(f"- {x}\n" for x in limits))
        write_atomic(part / "REABRIR.md", "# Reabrir\n\nCopie a pasta inteira. Vídeos e slides abrem direto. Para editar um "
                     "vídeo, abra o .kdenlive em pecas/<peça>/editavel/ e religue a mídia listada em LIMITACOES.md. "
                     "Os slides têm a fonte editável em .svg.\n")
        write_atomic(part / "relatorio.json", json.dumps({"excluded": excluded, "relink": relink}, ensure_ascii=False, indent=1))
        listing = [{"path": f.relative_to(part).as_posix(), "bytes": f.stat().st_size, "sha256": content_id(f)}
                   for f in _files(part)]
        write_atomic(part / "manifesto.json", json.dumps(
            {"schema": "omnivision.campaign", "version": 1, "name": c["name"], "use": c["use"], "pieces": included,
             "files": listing, "limitations": limits}, ensure_ascii=False, indent=1))
        _audit(part, c)
        os.rename(part, out)
    finally:
        shutil.rmtree(part, ignore_errors=True)
    projects.log_event(campaign, "entrega exportada", pieces=[p["id"] for p in included])
    return {"path": str(out), "included": [p["id"] for p in included], "excluded": excluded,
            "files": len(listing) + 1, "relink": len(relink)}


def _audit(root: Path, c: dict) -> None:
    """Recusa o pacote com caminho pessoal em qualquer arquivo ou valor antigo nos textos."""
    current = " ".join(c["data"].values())
    old = {h["old"] for h in c["history"] if h["old"] not in current}
    marks = _private_marks()
    for f in _files(root):
        blob = f.read_bytes()
        if any(m in blob for m in marks):
            raise OmniError(f"Caminho pessoal dentro do pacote: {f.relative_to(root)}")
        if f.relative_to(root).parts[0] == "pecas" and f.suffix in (".srt", ".svg", ".kdenlive"):
            text = " ".join(blob.decode("utf-8", "replace").split())
            if stale := [v for v in old if re.search(rf"(?<![\w.,]){re.escape(v)}(?!\w|[.,]\d)", text)]:
                raise OmniError(f"Valor antigo no pacote ({f.relative_to(root)}): {', '.join(stale)}")


def verify_campaign_package(path: str) -> dict:
    """Reabre um pacote em qualquer pasta: confere arquivos e hashes do manifesto e decodifica os vídeos."""
    root = safe_path(Path(path) / "manifesto.json", {".json"}).parent
    m = json.loads((root / "manifesto.json").read_text(encoding="utf-8"))
    problems = []
    for item in m["files"]:
        f = (root / item["path"]).resolve()
        if not f.is_relative_to(root) or not f.is_file():
            problems.append(f"ausente: {item['path']}")
        elif content_id(f) != item["sha256"]:
            problems.append(f"alterado: {item['path']}")
        elif f.suffix == ".mp4" and not quality.validate_media(str(f))["valid"]:
            problems.append(f"não decodifica: {item['path']}")
    return {"ok": not problems, "files": len(m["files"]), "pieces": len(m["pieces"]), "problems": problems,
            "limitations": m["limitations"]}
