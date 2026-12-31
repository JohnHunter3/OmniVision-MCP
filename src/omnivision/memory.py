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
    "caption.accent": "#RRGGBB", "caption.position": "altura da legenda, 0.05 a 0.95",
    "pacing": "slow|medium|fast", "zoom.amount": "0 a 0.3",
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
    if explicit and key.endswith((".prefer", ".avoid")):
        _retract_opposite(key, value, project, domain, evidence)
    return remember("preference", key, value, project, domain, "usuário" if explicit else "inferido",
                    evidence, conf, "nova evidência")


def undo_preference(key: str, project: str = "", domain: str = "") -> dict:
    """Desfaz a última mudança de uma preferência no escopo: volta ao valor anterior ou, se não havia, remove."""
    scope = scope_of(project, domain)
    with db() as con:
        old = con.execute("SELECT * FROM memory WHERE kind='preference' AND key=? AND scope=?", (key, scope)).fetchone()
        if not old:
            raise OmniError(f"Nenhuma preferência '{key}' nesse escopo.")
        prev = con.execute("SELECT * FROM memory_history WHERE memory_id=? AND version=?",
                           (old["id"], old["version"] - 1)).fetchone()
        if not prev:
            con.execute("DELETE FROM memory WHERE id=?", (old["id"],))
            return {"key": key, "scope": scope, "removed": True}
        con.execute("UPDATE memory SET value=?, confidence=?, version=version-1, updated=? WHERE id=?",
                    (prev["value"], prev["confidence"], time.time(), old["id"]))
        con.execute("DELETE FROM memory_history WHERE memory_id=? AND version=?", (old["id"], old["version"] - 1))
    return {"key": key, "scope": scope, "removed": False, "value": json.loads(prev["value"])}


def suggest_from_versions(project: str, approved: int, proposed: int = 1) -> dict:
    """Compara a versão proposta com a que a pessoa aprovou (número explícito) e sugere preferências. Não grava
    nada: confirme cada uma executando o `apply` dela; desfaça com undo_preference."""
    from .director import SHOT_LENGTH
    from .projects import load_timeline
    if approved < 1 or proposed < 1 or approved == proposed:
        raise OmniError("Informe as versões proposta e aprovada (diferentes). Silêncio não é aprovação.")
    old, new = load_timeline(project, proposed), load_timeline(project, approved)
    suggestions: list[dict] = []
    one_off: list[dict] = []

    def suggest(aspect: str, key: str, before: Any, after: Any, value: Any = None) -> None:
        value = after if value is None else value
        evidence = f"{aspect}: v{proposed} {before}; aprovada v{approved} {after}"
        suggestions.append({"aspect": aspect, "key": key, "value": value, "before": before, "after": after,
                            "apply": {"operation": "learn_preference", "params": {
                                "key": key, "value": value, "project": project, "evidence": evidence}}})

    def lengths(tl: dict) -> list[float]:
        return sorted((c["out"] - c["in"]) / c.get("speed", 1) for c in tl["video"])

    a, b = lengths(old), lengths(new)
    if a and b:
        x, y = round(a[len(a) // 2], 2), round(b[len(b) // 2], 2)
        if abs(y - x) > 0.2 * x:
            suggest("ritmo (plano mediano, s)", "pacing", x, y, min(SHOT_LENGTH, key=lambda k: abs(SHOT_LENGTH[k] - y)))
        if abs(sum(b) - sum(a)) > 0.1 * sum(a):
            suggest("duração (s)", "duration.target_s", round(sum(a), 1), round(sum(b), 1))

    left = list(old["video"])
    for c in new["video"]:
        same = [o for o in left if o["src"] == c["src"] and min(o["out"], c["out"]) > max(o["in"], c["in"])]
        if not same:
            one_off.append({"aspect": "trecho incluído", "after": [c["in"], c["out"]]})
            continue
        o = max(same, key=lambda o: min(o["out"], c["out"]) - max(o["in"], c["in"]))
        left.remove(o)
        if abs(o["in"] - c["in"]) > 0.1 or abs(o["out"] - c["out"]) > 0.1:
            one_off.append({"aspect": "ponto de corte", "before": [o["in"], o["out"]], "after": [c["in"], c["out"]]})
    one_off += [{"aspect": "trecho removido", "before": [o["in"], o["out"]]} for o in left]

    s0, s1 = old["captions"]["style"], new["captions"]["style"]
    labels = {"position": "posição da legenda", "font": "tipografia", "size": "tamanho da legenda",
              "style": "estilo da legenda", "density": "densidade da legenda", "color": "cor da legenda",
              "accent": "cor de destaque"}
    for name, aspect in labels.items():
        if s1.get(name) is not None and s0.get(name) != s1[name]:
            suggest(aspect, f"caption.{name}", s0.get(name), s1[name])
    if (look := new["look"].get("preset")) and look != old["look"].get("preset"):
        suggest("cor", "color.look", old["look"].get("preset"), look)

    def zoom(tl: dict) -> float:
        z = [max(c.get("zoom") or [1.0]) - 1 for c in tl["video"]]
        return round(min(0.3, sum(z) / max(1, len(z))), 2)

    if abs(zoom(new) - zoom(old)) >= 0.03:
        suggest("intensidade do zoom", "zoom.amount", zoom(old), zoom(new))
    kinds = [{c["transition"]["type"] for c in tl["video"] if c.get("transition")} for tl in (old, new)]
    if gone := sorted(kinds[0] - kinds[1]):
        suggest("transições", "transition.avoid", sorted(kinds[0]), sorted(kinds[1]), gone)

    def music(tl: dict) -> float | None:
        return next((t["gain_db"] for t in tl["audio"] if t["role"] == "music"), None)

    for aspect, key, x, y in (("volume da música (dB)", "music.gain_db", music(old), music(new)),
                              ("grave (dB)", "bass.gain_db", old["mix"].get("bass_db", 0), new["mix"].get("bass_db", 0))):
        if x is not None and y is not None and abs(y - x) >= 1:
            suggest(aspect, key, x, y, round(y - x, 1))  # preferência em dB é ajuste relativo e se soma
    if old["mix"].get("target_lufs") != new["mix"].get("target_lufs"):
        one_off.append({"aspect": "sonoridade (LUFS)", "before": old["mix"].get("target_lufs"),
                        "after": new["mix"].get("target_lufs")})
    return {"project": project, "proposed": proposed, "approved": approved, "suggestions": suggestions,
            "one_off": one_off, "saved": False,
            "note": "Nada foi gravado. Uma mudança isolada pode ser só correção: confirme apenas o que for preferência."}


def _retract_opposite(key: str, value: list, project: str, domain: str, evidence: str) -> None:
    """Mudou de ideia: o valor sai da lista contrária do mesmo escopo (o histórico guarda o que havia)."""
    base, side = key.rsplit(".", 1)
    other = f"{base}.{'avoid' if side == 'prefer' else 'prefer'}"
    with db() as con:
        old = con.execute("SELECT * FROM memory WHERE kind='preference' AND key=? AND scope=?",
                          (other, scope_of(project, domain))).fetchone()
    if old and set(map(str, value)) & set(map(str, before := json.loads(old["value"]))):
        remember("preference", other, [v for v in before if v not in value], project, domain, old["source"],
                 evidence, old["confidence"], "opinião contrária")


def _domain_of(project: str) -> str:
    """Domínio do projeto registrado; vazio se o projeto não existir."""
    from .projects import manifest
    try:
        return manifest(project).get("domain", "")
    except OmniError:
        return ""


# palavras que descrevem o que a pessoa quer; recusadas, não viram preferência ("não quero legenda discreta")
_WANTED = r"discret|limpa|simples|karaoke|palavra por palavra|quente|\bfri[oa]|contrastad|mais contraste|preto e branco"
_REFUSAL = r"\b(nao (quero|use|usa|usar|faca|coloque|deixe)|nunca|sem|evite|evitar|pare de)\b"


def _refused(t: str, value_match: str) -> bool:
    """A recusa vale na mesma oração em que aparece a palavra."""
    return any(re.search(rf"{_REFUSAL}[^.;,]*?({value_match})", clause) for clause in re.split(r"[.;,]| mas ", t))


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
        if (m := re.search(pattern, t)) and key not in [k for k, _ in found]:
            wanted = list(re.finditer(_WANTED, m[0]))  # a última é a que a regra casou (o ".*" é guloso)
            if wanted and _refused(t, re.escape(wanted[-1][0])):
                continue
            found.append((key, value))
    return found


def register_feedback(text: str, project: str = "", domain: str = "", target: str = "", rating: int | None = None,
                      preferences: dict[str, Any] | None = None) -> dict:
    """Registra feedback e aprende preferências. Pontual fica no projeto; termos como 'sempre' ou
    'nos próximos', ou a repetição em outro projeto, ampliam para o domínio/global."""
    if not text.strip() and not preferences:
        raise OmniError("Feedback vazio.")
    if project and not domain:
        domain = _domain_of(project)  # sem isto, "sempre" num projeto profissional valeria também no pessoal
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
        elif _seen_in_other_projects(key, value, project, domain):
            learned.append(learn_preference(key, value, domain=domain, explicit=False,
                                            evidence=f"repetida em mais de um projeto; última: {text}"))
    return {"feedback_id": fb["id"],
            "learned": [{k: p[k] for k in ("id", "key", "value", "scope", "confidence")} for p in learned],
            "note": None if pairs else "Registrado sem preferência extraída; passe `preferences` "
                    f"com chaves como: {', '.join(list(KNOWN_KEYS)[:8])}..."}


def _seen_in_other_projects(key: str, value: Any, project: str, domain: str) -> bool:
    with db() as con:
        rows = con.execute("SELECT value, project FROM memory WHERE kind='preference' AND key=?"
                           " AND scope LIKE 'project:%' AND scope<>?", (key, scope_of(project))).fetchall()
    # projeto de outro domínio não conta como repetição
    values = [json.loads(r["value"]) for r in rows if _domain_of(r["project"]) in ("", domain)]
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
        for scope in scopes:  # DESC: ".prefer" antes de ".avoid", então no mesmo escopo evitar vence
            for r in con.execute("SELECT * FROM memory WHERE kind='preference' AND scope=? AND confidence>=?"
                                 " ORDER BY key DESC",
                                 (scope, min_confidence)):
                value, key = json.loads(r["value"]), r["key"]
                if key.endswith((".prefer", ".avoid")):  # o escopo mais específico desfaz o contrário do mais amplo
                    base, side = key.rsplit(".", 1)
                    if other := prefs.get(f"{base}.{'avoid' if side == 'prefer' else 'prefer'}"):
                        other["value"] = [v for v in other["value"] if v not in value]
                if key in LIST_KEYS and key in prefs:
                    value = prefs[key]["value"] + [v for v in value if v not in prefs[key]["value"]]
                prefs[key] = {"value": value, "scope": scope, "confidence": round(r["confidence"], 2)}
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
        data = json.loads(p.read_text(encoding="utf-8"))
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
