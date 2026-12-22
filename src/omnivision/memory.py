"""Memória criativa: registros versionados, preferências aprendidas por feedback e perfil criativo.

Mecanismo: recuperação de registros + acúmulo de evidências. Nenhum modelo é treinado.
Escopos: `project:<nome>`, `domain:<nome>` ou `global`. O mais específico vence.
"""

from __future__ import annotations

import json
import re
import time
import unicodedata
from typing import Any

from .core import OmniError
from .store import db, dumps, new_id

KINDS = ("project", "preference", "reference", "style", "feedback", "error", "solution", "tool",
         "config", "visual_identity", "music")
DOMAINS = ("profissional", "pessoal", "comercial", "musical", "experimental")
# Chaves que o planejamento realmente consome (outras são aceitas e devolvidas ao cliente).
KNOWN_KEYS = {
    "transition.prefer": "lista de transições preferidas", "transition.avoid": "lista a evitar",
    "caption.style": "clean|karaoke|highlight|pop|box", "caption.density": "low|normal|high",
    "caption.size": "fator (1.0 = padrão)", "caption.font": "família", "caption.color": "#RRGGBB",
    "caption.accent": "#RRGGBB", "pacing": "slow|medium|fast", "zoom.amount": "0 a 0.3",
    "music.gain_db": "ajuste relativo", "bass.gain_db": "ajuste de grave", "music.genre": "gênero",
    "color.look": "natural|quente|frio|contrastado|cinema|pb", "color.palette": "lista de #RRGGBB",
    "duration.target_s": "segundos", "intensity": "low|medium|high",
    "instrument.avoid": "lista", "instrument.prefer": "lista", "language": "pt-BR etc.",
}
LIST_KEYS = {k for k in KNOWN_KEYS if k.endswith((".avoid", ".prefer"))} | {"color.palette"}

TRANSITIONS = {"glitch": "glitch", "fade": "fade", "dissol": "dissolve", "crossfade": "dissolve",
               "zoom": "zoom", "whip": "whip", "chicote": "whip", "slide": "slide", "desliza": "slide",
               "wipe": "wipe", "cortina": "wipe", "circul": "circle", "flash": "flash", "corte seco": "cut"}
NEGATIVE = r"\b(nao|nunca|evite|evitar|pare de|sem|odeio|detestei|menos|chega de)\b"
BROAD = r"\b(sempre|nunca|todos?|todas?|proxim[oa]s?|daqui (pra|para) frente|novamente|de novo|padrao)\b"
RULES: list[tuple[str, str, Any]] = [
    (r"\b(grave|baixo|808)\b.*\b(mais (forte|alto|pesado)|aument)|\bmais grave\b", "bass.gain_db", 2.0),
    (r"\b(grave|baixo|808)\b.*\b(mais (fraco|leve)|menos|diminu|exagerad|demais)|\bmenos grave\b", "bass.gain_db", -2.0),
    (r"legenda.*(poluid|cheia|carregad|excess|confus|limpa|simples|discret)", "caption.density", "low"),
    (r"legenda.*(maior|pequena demais|muito pequena|aument)", "caption.size", 1.2),
    (r"legenda.*(menor|grande demais|muito grande|diminu)", "caption.size", 0.85),
    (r"legenda.*(karaoke|palavra por palavra)", "caption.style", "karaoke"),
    (r"musica.*(mais baixa|muito alta|alta demais|abaix|encobr)", "music.gain_db", -3.0),
    (r"musica.*(mais alta|muito baixa|baixa demais|aument)", "music.gain_db", 3.0),
    (r"\b(muito lento|mais rapido|mais dinamic|arrastad|mais agil)", "pacing", "fast"),
    (r"\b(muito rapido|mais lento|mais calm|corrid[oa] demais|frenetic)", "pacing", "slow"),
    (r"\b(cores?|imagem|visual|tom)\b.*\b(mais quentes?|quentinh)", "color.look", "quente"),
    (r"\b(cores?|imagem|visual|tom)\b.*\b(mais fri[oa]s?)", "color.look", "frio"),
    (r"\b(mais contraste|contrastad)", "color.look", "contrastado"),
    (r"\b(preto e branco)\b", "color.look", "pb"),
    (r"\bzoom\b.*(menos|exager|demais|muito)|\bmenos zoom", "zoom.amount", 0.04),
    (r"\bmais zoom", "zoom.amount", 0.15),
]


def fold(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", str(text).lower())
                   if unicodedata.category(c) != "Mn")


def scope_of(project: str = "", domain: str = "") -> str:
    return f"project:{project}" if project else f"domain:{domain}" if domain else "global"


# ------------------------------------------------------------------------------- registros
def _row(r) -> dict:
    d = {k: r[k] for k in r.keys() if r[k] is not None}
    d["value"] = json.loads(d["value"])
    for k in ("created", "updated"):
        d[k] = time.strftime("%Y-%m-%d %H:%M", time.localtime(d[k]))
    return d


def remember(kind: str, key: str, value: Any, project: str = "", domain: str = "", source: str = "usuário",
             evidence: str = "", confidence: float = 0.6, reason: str = "") -> dict:
    """Grava ou atualiza um registro (a versão anterior fica no histórico)."""
    if kind not in KINDS:
        raise OmniError(f"kind deve ser um de: {', '.join(KINDS)}")
    if not key.strip():
        raise OmniError("key não pode ser vazia.")
    scope, now = scope_of(project, domain), time.time()
    confidence = min(1.0, max(0.0, float(confidence)))
    with db() as con:
        old = con.execute("SELECT * FROM memory WHERE kind=? AND key=? AND scope=?", (kind, key, scope)).fetchone()
        if old and kind not in ("feedback", "error"):  # esses são eventos: sempre um registro novo
            con.execute("INSERT INTO memory_history VALUES(?,?,?,?,?,?)",
                        (old["id"], old["version"], old["value"], old["confidence"], reason, now))
            con.execute("UPDATE memory SET value=?, confidence=?, evidence=?, source=?, version=version+1,"
                        " updated=? WHERE id=?",
                        (dumps(value), confidence, evidence or old["evidence"], source, now, old["id"]))
            mid = old["id"]
        else:
            mid = new_id("mem")
            con.execute("INSERT INTO memory(id,kind,key,value,scope,project,source,evidence,confidence,created,"
                        "updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                        (mid, kind, key, dumps(value), scope, project or None, source, evidence, confidence,
                         now, now))
        return _row(con.execute("SELECT * FROM memory WHERE id=?", (mid,)).fetchone())


def recall(query: str = "", kind: str = "", project: str = "", domain: str = "", limit: int = 20) -> dict:
    """Busca na memória por termos (sem acento), tipo e escopo."""
    where, args = ["1=1"], []
    if kind:
        where.append("kind=?")
        args.append(kind)
    if project or domain:
        where.append("scope=?")
        args.append(scope_of(project, domain))
    with db() as con:
        rows = [_row(r) for r in con.execute(
            f"SELECT * FROM memory WHERE {' AND '.join(where)} ORDER BY updated DESC", args)]
    terms = [t for t in re.findall(r"\w+", fold(query)) if len(t) > 2]
    if terms:
        def score(r):
            text = fold(f"{r['key']} {dumps(r['value'])} {r.get('evidence', '')} {r.get('project', '')}")
            return sum(t in text for t in terms) / len(terms)
        rows = sorted((r for r in rows if score(r) > 0), key=score, reverse=True)
    return {"total": len(rows), "items": rows[:max(1, limit)]}


def forget(memory_id: str = "", key: str = "", project: str = "", domain: str = "") -> dict:
    """Exclui de vez um registro (por id) ou uma preferência (por chave e escopo), com o histórico."""
    if not memory_id and not key:
        raise OmniError("Informe memory_id ou key.")
    with db() as con:
        if memory_id:
            ids = [r["id"] for r in con.execute("SELECT id FROM memory WHERE id=?", (memory_id,))]
        else:
            ids = [r["id"] for r in con.execute(
                "SELECT id FROM memory WHERE kind='preference' AND key=? AND scope=?",
                (key, scope_of(project, domain)))]
        for i in ids:
            con.execute("DELETE FROM memory WHERE id=?", (i,))
            con.execute("DELETE FROM memory_history WHERE memory_id=?", (i,))
    if not ids:
        raise OmniError("Nada encontrado para esquecer nesse escopo.")
    return {"deleted": ids}


# ----------------------------------------------------------------------------- preferências
def learn_preference(key: str, value: Any, project: str = "", domain: str = "", evidence: str = "",
                     explicit: bool = True) -> dict:
    """Aprende uma preferência. Evidências repetidas elevam a confiança; as contrárias a reduzem."""
    if key in LIST_KEYS and not isinstance(value, list):
        value = [value]
    scope = scope_of(project, domain)
    with db() as con:
        old = con.execute("SELECT * FROM memory WHERE kind='preference' AND key=? AND scope=?",
                          (key, scope)).fetchone()
    gain = 0.5 if explicit else 0.3
    if old:
        before = json.loads(old["value"])
        if key in LIST_KEYS:
            merged = before + [v for v in value if v not in before]
            conf, value = old["confidence"] + (1 - old["confidence"]) * gain, merged
        elif before == value:
            conf = old["confidence"] + (1 - old["confidence"]) * gain
        elif isinstance(before, (int, float)) and isinstance(value, (int, float)) and key.endswith("_db"):
            value = max(-9.0, min(9.0, before + value))  # ajustes relativos se somam, com teto
            conf = old["confidence"]
        else:
            conf = gain  # mudou de ideia: vale o mais recente, com confiança recomeçada
    else:
        conf = gain
    return remember("preference", key, value, project, domain, "usuário" if explicit else "inferido",
                    evidence, conf, "nova evidência")


def parse_feedback(text: str) -> list[tuple[str, Any]]:
    """Interpretação simples por regras. O cliente de IA pode passar `preferences` já estruturadas."""
    t = fold(text)
    found: list[tuple[str, Any]] = []
    negative = bool(re.search(NEGATIVE, t))
    if "transic" in t or "efeito" in t or negative:
        names = sorted({v for k, v in TRANSITIONS.items() if k in t})
        if names and ("transic" in t or "efeito" in t or "use" in t or "usa" in t):
            found.append(("transition.avoid" if negative else "transition.prefer", names))
    for pattern, key, value in RULES:
        if re.search(pattern, t) and key not in [k for k, _ in found]:
            found.append((key, value))
    return found


def register_feedback(text: str, project: str = "", domain: str = "", target: str = "", rating: int | None = None,
                      preferences: dict[str, Any] | None = None) -> dict:
    """Registra feedback e aprende preferências. Pontual fica no projeto; termos como 'sempre' ou
    'nos próximos', ou a repetição em outro projeto, ampliam para o domínio/global."""
    if not text.strip() and not preferences:
        raise OmniError("Feedback vazio.")
    pairs = list((preferences or {}).items()) or parse_feedback(text)
    fb = remember("feedback", target or project or "geral", {"text": text, "rating": rating,
                  "preferences": dict(pairs)}, project, domain, "usuário", text, 1.0)
    broad = bool(re.search(BROAD, fold(text)))
    learned = []
    for key, value in pairs:
        if project:
            learned.append(learn_preference(key, value, project=project, evidence=text))
        if not project or broad:
            learned.append(learn_preference(key, value, domain=domain, evidence=text))
        elif _seen_in_other_projects(key, value, project):
            learned.append(learn_preference(key, value, domain=domain, explicit=False,
                                            evidence=f"repetida em mais de um projeto; última: {text}"))
    return {"feedback_id": fb["id"],
            "learned": [{k: p[k] for k in ("id", "key", "value", "scope", "confidence")} for p in learned],
            "note": None if pairs else "Registrado sem preferência extraída; passe `preferences` "
                    f"com chaves como: {', '.join(list(KNOWN_KEYS)[:8])}..."}


def _seen_in_other_projects(key: str, value: Any, project: str) -> bool:
    with db() as con:
        rows = con.execute("SELECT value FROM memory WHERE kind='preference' AND key=? AND scope LIKE 'project:%'"
                           " AND scope<>?", (key, scope_of(project))).fetchall()
    values = [json.loads(r["value"]) for r in rows]
    if isinstance(value, list) or key in LIST_KEYS:
        want = value if isinstance(value, list) else [value]
        return any(set(map(str, want)) & set(map(str, v)) for v in values)
    if isinstance(value, (int, float)):
        return any(isinstance(v, (int, float)) and v * value > 0 for v in values)
    return value in values


def get_profile(project: str = "", domain: str = "", min_confidence: float = 0.3) -> dict:
    """Preferências efetivas: global < domínio < projeto. Domínios nunca se misturam."""
    scopes = ["global"] + ([scope_of("", domain)] if domain else []) + ([scope_of(project)] if project else [])
    prefs: dict[str, dict] = {}
    with db() as con:
        for scope in scopes:
            for r in con.execute("SELECT * FROM memory WHERE kind='preference' AND scope=? AND confidence>=?",
                                 (scope, min_confidence)):
                value = json.loads(r["value"])
                if r["key"] in LIST_KEYS and r["key"] in prefs:
                    value = prefs[r["key"]]["value"] + [v for v in value if v not in prefs[r["key"]]["value"]]
                prefs[r["key"]] = {"value": value, "scope": scope, "confidence": round(r["confidence"], 2)}
    # o que se evita vence o que se prefere
    for base in {k.rsplit(".", 1)[0] for k in prefs if k.endswith(".avoid")}:
        if f"{base}.prefer" in prefs:
            avoid = prefs[f"{base}.avoid"]["value"]
            prefs[f"{base}.prefer"]["value"] = [v for v in prefs[f"{base}.prefer"]["value"] if v not in avoid]
    return {"scopes": scopes, "preferences": prefs}


def pref(profile: dict, key: str, default: Any = None) -> Any:
    item = profile["preferences"].get(key)
    return item["value"] if item else default


def explain_preference(key: str, project: str = "", domain: str = "") -> dict:
    """De onde veio a preferência: valor efetivo, evidência e histórico de mudanças."""
    effective = get_profile(project, domain, 0.0)["preferences"].get(key)
    if not effective:
        raise OmniError(f"Nenhuma preferência registrada para '{key}'.")
    with db() as con:
        rows = con.execute("SELECT * FROM memory WHERE kind='preference' AND key=?", (key,)).fetchall()
        history = {r["id"]: [dict(h) | {"value": json.loads(h["value"])} for h in con.execute(
            "SELECT version, value, confidence, reason FROM memory_history WHERE memory_id=? ORDER BY version",
            (r["id"],))] for r in rows}
    return {"key": key, "meaning": KNOWN_KEYS.get(key), "effective": effective,
            "records": [_row(r) | {"history": history[r["id"]]} for r in rows]}


def judge_result(target: str, approved: bool, reason: str = "", project: str = "", domain: str = "") -> dict:
    """Aprova ou rejeita um resultado (versão, estilo, render)."""
    from . import adaptive
    out = register_feedback(reason or ("aprovado" if approved else "rejeitado"), project, domain, target,
                            5 if approved else 1)
    adaptive.score_target(target, 1.0 if approved else 0.0)
    return out | {"target": target, "approved": approved}


# ------------------------------------------------------------------------ exportar/importar
def export_profile(project: str = "", domain: str = "") -> dict:
    from .core import config, write_atomic
    scope = scope_of(project, domain) if project or domain else None
    with db() as con:
        rows = [dict(r) | {"value": json.loads(r["value"])} for r in con.execute(
            "SELECT kind,key,value,scope,project,source,evidence,confidence FROM memory"
            + (" WHERE scope=?" if scope else ""), (scope,) if scope else ())]
    name = re.sub(r"\W+", "_", scope or "completo")
    out = config().exports_dir / f"perfil_{name}.json"
    write_atomic(out, json.dumps({"format": "omnivision.profile", "version": 1, "items": rows},
                                 ensure_ascii=False, indent=1))
    return {"path": str(out), "items": len(rows)}


def import_profile(path: str) -> dict:
    from .core import safe_path
    p = safe_path(path, {".json"})
    try:
        data = json.loads(p.read_text())
        items = data["items"]
        if data["format"] != "omnivision.profile" or data["version"] != 1:
            raise ValueError("formato")
        for i in items:
            if i["kind"] not in KINDS or not isinstance(i["key"], str) or not re.fullmatch(
                    r"global|(project|domain):.+", i["scope"]):
                raise ValueError("item")
    except (ValueError, KeyError, TypeError) as exc:
        raise OmniError(f"Perfil inválido: {exc}") from exc
    for i in items:
        prefix, _, name = i["scope"].partition(":")
        remember(i["kind"], i["key"], i["value"], name if prefix == "project" else "",
                 name if prefix == "domain" else "", "importado", str(i.get("evidence") or ""),
                 float(i.get("confidence", 0.5)), "importação")
    return {"imported": len(items)}


def reset_profile(confirm: bool = False, project: str = "", domain: str = "") -> dict:
    """Apaga preferências do escopo (ou todas). Faz backup do banco antes."""
    if not confirm:
        raise OmniError("Operação destrutiva: repita com confirm=true.")
    from .store import backup
    saved = backup("antes-de-limpar-perfil")
    scoped = bool(project or domain)
    with db() as con:
        args = (scope_of(project, domain),) if scoped else ()
        cond = "kind='preference'" + (" AND scope=?" if scoped else "")
        ids = [r["id"] for r in con.execute(f"SELECT id FROM memory WHERE {cond}", args)]
        con.executemany("DELETE FROM memory WHERE id=?", [(i,) for i in ids])
        con.executemany("DELETE FROM memory_history WHERE memory_id=?", [(i,) for i in ids])
    return {"deleted": len(ids), "backup": saved["path"]}
