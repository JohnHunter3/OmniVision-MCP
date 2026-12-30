"""Versões em inglês e espanhol: legendas, locução sintética e vídeo a partir de traduções fornecidas.

O motor não traduz. A tradução vem do cliente (ou de um glossário, quando cobre o segmento inteiro); o que
falta fica pendente. Preços, datas, números, unidades, nomes, negações e condições são conferidos, e a versão
com divergência não é construída. Cada idioma é construído à parte, em pasta própria e nunca sobrescrita.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import textwrap
from collections import Counter
from decimal import Decimal
from pathlib import Path

import numpy as np

from . import campaign, projects, quality as qa, render, timeline, voice
from .core import OmniError, content_id, digest, file_lock, report, safe_path, write_atomic
from .media import get_metadata
from .models import path_of
from .transcribe import _stamp

FILE = "localize.json"
TARGETS = ("en", "es")
ORIGINS = ("cliente", "revisada")
MAX_SPEED = 1.2
CPS = 17  # caracteres por segundo acima disso a legenda é apontada como rápida
CLEARABLE = {"negacao", "condicao", "glossario", "identico"}  # uma pessoa pode aprovar; valores não

# ----------------------------------------------------------------------------------------- fatos
_MONTHS = {"pt": "janeiro fevereiro março abril maio junho julho agosto setembro outubro novembro dezembro",
           "en": "january february march april may june july august september october november december",
           "es": "enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre"}
_SMALL = {
    "pt": "zero um dois três quatro cinco seis sete oito nove dez onze doze treze quatorze quinze dezesseis "
          "dezessete dezoito dezenove",
    "en": "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen "
          "seventeen eighteen nineteen",
    "es": "cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis "
          "diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco "
          "veintiséis veintisiete veintiocho veintinueve"}
_TENS = {"pt": "vinte trinta quarenta cinquenta sessenta setenta oitenta noventa",
         "en": "twenty thirty forty fifty sixty seventy eighty ninety",
         "es": "treinta cuarenta cincuenta sesenta setenta ochenta noventa"}
_HUNDREDS = {"pt": "cento duzentos trezentos quatrocentos quinhentos seiscentos setecentos oitocentos novecentos",
             "en": "", "es": "ciento doscientos trescientos cuatrocientos quinientos seiscientos setecientos "
                             "ochocientos novecientos"}
_ONES = {"pt": {"um", "uma"}, "en": {"one"}, "es": {"un", "uno", "una"}}
_UNIT_WORDS = {
    "km": "km quilômetros? kilometers? kilómetros?", "m2": "m² m2", "m": "m metros? meters?",
    "kg": "kg quilos? kilos?", "g": "g gramas? grams? gramos?", "ml": "ml", "l": "l litros? liters? litres?",
    "gb": "gb", "mb": "mb", "h": "h horas? hours?", "min": "min minutos? minutes?", "dia": "dias? days? días?",
    "semana": "semanas? weeks?", "mes": "mês mes meses months?", "ano": "anos? years? años?",
    "parcela": "x parcelas? vezes installments? payments? times cuotas? veces"}
_CURRENCY = {"r$": "BRL", "brl": "BRL", "reais": "BRL", "real": "BRL", "reales": "BRL", "reals": "BRL",
             "us$": "USD", "$": "USD", "usd": "USD", "dollars": "USD", "dollar": "USD", "dólares": "USD",
             "dólar": "USD", "€": "EUR", "eur": "EUR", "euros": "EUR", "euro": "EUR", "£": "GBP", "pounds": "GBP"}
NUM = r"\d+(?:[.,]\d+)*"
_NEGATION = {"pt": r"\b(não|sem|nunca|nem|nenhuma?|jamais)\b",
             "en": r"\b(no|not|never|without|none|nor|neither|cannot)\b|n['’]t\b|-free\b",
             "es": r"\b(no|sin|nunca|ni|ningún|ninguna|jamás)\b"}
_CONDITIONS = {  # só na direção origem -> tradução
    "a partir de": ("a partir de", r"\b(from|starting)\b", r"\b(desde|a partir de)\b"),
    "até": (r"até", r"\b(up to|until|through|by)\b", r"\b(hasta)\b"),
    "grátis": (r"grátis|gratuit[oa]s?", r"\bfree\b", r"\b(gratis|gratuit[oa]s?)\b"),
    "somente": (r"somente|apenas|só", r"\b(only|just)\b", r"\b(solo|sólo|solamente|únicamente)\b"),
    "exceto": (r"exceto|salvo", r"\b(except|excluding|unless)\b", r"\b(excepto|salvo)\b")}


def _value(raw: str, lang: str) -> str:
    """Número canônico. Separador seguido de 1 ou 2 algarismos é decimal; de 3, segue o idioma."""
    parts = re.split(r"([.,])", raw)
    out = parts[0]
    for sep, digits in zip(parts[1::2], parts[2::2]):
        group = "," if lang == "en" else "."
        out += digits if len(digits) == 3 and sep == group and out != "0" else "." + digits
    if out.count(".") > 1:
        return raw
    return format(Decimal(out).normalize(), "f")


def _words_to_digits(text: str, lang: str) -> str:
    """Números por extenso (até 999.999) viram algarismos, para não escapar uma troca escrita em palavras."""
    table = {w: i for i, w in enumerate(_SMALL[lang].split())}
    table |= {w: (i + (3 if lang == "es" else 2)) * 10 for i, w in enumerate(_TENS[lang].split())}
    table |= {w: (i + 1) * 100 for i, w in enumerate(_HUNDREDS[lang].split())}
    table |= {"cem": 100} if lang == "pt" else {"cien": 100} if lang == "es" else {}
    table |= {w: 1 for w in _ONES[lang]}
    scale = {"pt": "mil", "en": "thousand", "es": "mil"}[lang]
    join = {"pt": "e", "en": "and", "es": "y"}[lang]
    unit = re.compile("|".join(f"(?:{u})" for v in _UNIT_WORDS.values() for u in v.split()) + "|reais|real|reales")
    text = re.sub(r"\bpor (cento|ciento)\b", "%", text)
    tokens = re.findall(r"\w+|\W+", text)
    out, i = [], 0
    while i < len(tokens):
        total, current, last, j, used = 0, 0, None, i, []
        while j < len(tokens):
            t = tokens[j]
            if t in table:
                current, last = current + table[t], j
                used.append(t)
            elif lang == "en" and t == "hundred" and used:
                current, last = current * 100, j
            elif t == scale:
                total, current, last = total + (current or 1) * 1000, 0, j
                used.append(t)
            elif not (used and (re.fullmatch(r"[ -]+", t) or t == join)):
                break
            j += 1
        nxt = tokens[last + 2] if last is not None and last + 2 < len(tokens) else ""
        if last is None or (used and len(used) == 1 and used[0] in _ONES[lang] and not unit.fullmatch(nxt)):
            out.append(tokens[i])
            i += 1
        else:
            out.append(str(total + current))
            i = last + 1
    return "".join(out)


def facts(text: str, lang: str) -> Counter:
    """Valores conferíveis do texto, em forma canônica independente de idioma."""
    found: Counter = Counter()
    rest = _words_to_digits(text.lower(), lang)

    def take(pattern: str, make) -> None:
        nonlocal rest

        def sub(m: re.Match) -> str:
            fact = make(m)
            if fact is None:
                return m[0]
            found[fact] += 1
            return " ; "
        rest = re.sub(pattern, sub, rest)

    months = _MONTHS[lang].split()
    name = "|".join(months)
    date = lambda d, m, y: ("data", int(d), int(m), int(y) if y else 0)
    take(rf"\b(\d{{1,2}})(?:º|st|nd|rd|th)?\s+(?:de\s+|of\s+)?({name})\b(?:,?\s+(?:de\s+|del\s+)?(\d{{4}}))?",
         lambda m: date(m[1], months.index(m[2]) + 1, m[3]))
    take(rf"\b({name})\s+(\d{{1,2}})(?:st|nd|rd|th)?\b(?:,?\s+(\d{{4}}))?",
         lambda m: date(m[2], months.index(m[1]) + 1, m[3]))

    def numeric(m: re.Match):
        a, b = int(m[1]), int(m[2])
        if lang == "en" and a <= 12 and b <= 12 and a != b:
            return ("data ambígua em inglês (escreva o mês)", a, b)
        day, month = (b, a) if lang == "en" and b > 12 else (a, b)
        return date(day, month, m[3]) if 1 <= month <= 12 and 1 <= day <= 31 else None
    take(r"(?<![\d.,/])(\d{1,2})/(\d{1,2})(?:/(\d{4}))?(?![\d/])", numeric)

    def clock(hour, minute, half):
        h = int(hour) % 12 + (12 if half.startswith("p") else 0) if half else int(hour)
        return ("hora", h, int(minute or 0))
    half = r"(a\.?m\.?|p\.?m\.?)(?!\w)"
    take(rf"(?<![\d.,])(\d{{1,2}}):([0-5]\d)(?:\s*{half})?", lambda m: clock(m[1], m[2], m[3]))
    take(rf"(?<![\d.,])(\d{{1,2}})\s*{half}", lambda m: clock(m[1], 0, m[2]))
    take(r"(?<![\d.,])([01]?\d|2[0-3])h([0-5]\d)?(?!\w)", lambda m: clock(m[1], m[2], None))

    symbol = r"(r\$|us\$|\$|€|£|\bbrl\b|\busd\b|\beur\b)"
    money = lambda cur, num, cents: ("valor", _CURRENCY[cur], format(
        (Decimal(_value(num, lang)) + Decimal(cents or 0) / 100).normalize(), "f"))
    cents = r"(?:\s+(?:e|and|y|con)\s+(\d{1,2})\s+(?:centavos?|cents?))?"
    take(rf"{symbol}\s*({NUM}){cents}", lambda m: money(m[1], m[2], m[3]))
    words = "|".join(sorted((k for k in _CURRENCY if k.isalpha()), key=len, reverse=True))
    take(rf"({NUM})\s*(?:brazilian\s+)?\b({words})\b{cents}", lambda m: money(m[2], m[1], m[3]))
    take(rf"({NUM})\s*(?:%|percent\b|per cent\b)", lambda m: ("por cento", _value(m[1], lang)))
    for unit, forms in _UNIT_WORDS.items():
        alt = "|".join(forms.split())
        take(rf"({NUM})[\s-]*(?:{alt})(?!\w)", lambda m, u=unit: ("unidade", u, _value(m[1], lang)))
    take(NUM, lambda m: ("número", _value(m[0], lang)))
    return found


def _has(term: str, text: str) -> bool:
    return bool(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I))


def check_text(source: str, translated: str, lang: str, protected: list[str] | None = None,
               glossary: dict | None = None) -> list[dict]:
    """Divergências entre a origem (pt) e a tradução. Lista vazia não atesta a qualidade do idioma."""
    flags = []
    add = lambda code, detail: flags.append({"code": code, "detail": detail})
    want, got = facts(source, "pt"), facts(translated, lang)
    if want != got:
        show = lambda c: ", ".join(" ".join(map(str, k)) for k in c.elements()) or "nada"
        kinds = {k[0] for k in (want - got) + (got - want)}
        code = "valor" if "valor" in kinds else "data" if kinds & {"data", "hora"} else "numero"
        add(code, f"origem tem {show(want - got)}; tradução tem {show(got - want)}")
    for term in protected or []:
        if _has(term, source) and not _has(term, translated):
            add("termo", f"termo protegido ausente: {term}")
    for term, targets in (glossary or {}).items():
        if _has(term, source) and lang in targets and targets[lang].lower() not in translated.lower():
            add("glossario", f"glossário pede “{targets[lang]}” para “{term}”")
    low, out = source.lower(), translated.lower()
    if bool(re.search(_NEGATION["pt"], low)) != bool(re.search(_NEGATION[lang], out)):
        add("negacao", "negação presente em um lado só")
    for label, (pt, en, es) in _CONDITIONS.items():
        if re.search(rf"\b(?:{pt})\b", low) and not re.search(en if lang == "en" else es, out):
            add("condicao", f"condição “{label}” não aparece na tradução")
    if low.strip() == out.strip() and len(low.split()) >= 6:  # frase curta pode ser igual em espanhol
        add("identico", "texto igual ao original")
    return flags


# ------------------------------------------------------------------------------------ fala escrita
def _say(n: int, lang: str) -> str:
    """0 a 999.999 por extenso em inglês ou espanhol."""
    small = _SMALL[lang].split()
    if n < len(small):
        return small[n]
    if n < 100:
        tens = _TENS[lang].split()[n // 10 - (3 if lang == "es" else 2)]
        return tens + (("-" if lang == "en" else " y ") + small[n % 10] if n % 10 else "")
    if n < 1000:
        head = f"{small[n // 100]} hundred" if lang == "en" else (
            "cien" if n == 100 else _HUNDREDS[lang].split()[n // 100 - 1])
        return head + (f" {_say(n % 100, lang)}" if n % 100 else "")
    head, rest = divmod(n, 1000)
    if lang == "en":
        words = f"{_say(head, lang)} thousand"
    else:
        words = "mil" if head == 1 else re.sub(r"uno$", "un", _say(head, lang)) + " mil"
    return words + (f" {_say(rest, lang)}" if rest else "")


def spoken(text: str, lang: str, pronunciation: dict | None = None) -> str:
    """Texto como será lido: o sintetizador erra algarismos e símbolos, então vão por extenso."""
    for term, say in (pronunciation or {}).items():
        text = re.sub(rf"(?<!\w){re.escape(term)}(?!\w)", lambda _: say, text, flags=re.I)
    point = {"en": "point", "es": "coma"}[lang]

    def number(raw: str) -> str:
        whole, _, frac = _value(raw, lang).partition(".")
        if len(whole) > 6:
            return raw
        out = _say(int(whole), lang)
        if frac:
            out += f" {point} " + (_say(int(frac), lang) if frac[0] != "0" else " ".join(_say(int(d), lang) for d in frac))
        return out

    def money(m: re.Match) -> str:
        value = Decimal(_value(m[1], lang))
        whole, cents = int(value), int(value * 100) % 100
        if whole > 999_999:
            return m[0]
        unit = ("real" if whole == 1 else "reais" if lang == "en" else "reales")
        head = _say(whole, lang)
        if lang == "es":
            head = re.sub(r"veintiuno$", "veintiún", re.sub(r"\buno$", "un", head))
        out = f"{head} {unit}"
        if cents:
            out += f" {'and' if lang == 'en' else 'con'} {_say(cents, lang)} centavos"
        return out

    text = re.sub(rf"(?:R\$|BRL)\s?({NUM})", money, text)
    text = re.sub(rf"({NUM})\s?%", lambda m: number(m[1]) + (" percent" if lang == "en" else " por ciento"), text)
    return re.sub(rf"(?<![\w.,]){NUM}(?![\w])", lambda m: number(m[0]), text)


# ------------------------------------------------------------------------------------------ estado
def _load(localization: str) -> tuple[Path, dict]:
    d = projects.folder(localization)
    if not (d / FILE).is_file():
        raise OmniError(f"O projeto {localization} não é uma localização.")
    return d, json.loads((d / FILE).read_text(encoding="utf-8"))


@contextlib.contextmanager
def _edit(localization: str):
    with file_lock(projects.folder(localization) / ".localize.lock"):
        d, s = _load(localization)
        yield d, s
        write_atomic(d / FILE, json.dumps(s, ensure_ascii=False, indent=1))


def _segments(state: dict) -> list[dict]:
    """Segmentos com o texto de origem atual (o de campanha acompanha o registro de dados)."""
    data = campaign._load(state["campaign"])[1]["data"] if state.get("campaign") else {}
    return [s | {"text": campaign._fill(s["template"], data)} if "template" in s else s for s in state["segments"]]


def _check_segments(segments: list[dict]) -> list[dict]:
    out = []
    for i, s in enumerate(segments):
        if extra := set(s) - {"id", "start", "end", "text", "template", "speaker", "kind"}:
            raise OmniError(f"Campos de segmento desconhecidos: {', '.join(sorted(extra))}")
        s = {"id": f"s{i + 1}", "speaker": "S1", "kind": "fala"} | s
        if not str(s.get("text") or s.get("template") or "").strip() or s["kind"] not in ("fala", "tela"):
            raise OmniError(f"Segmento {s['id']}: falta text ou kind não é fala/tela.")
        if not 0 <= float(s.get("start", -1)) < float(s.get("end", -1)):
            raise OmniError(f"Segmento {s['id']}: start e end inválidos.")
        out.append(s | {"start": float(s["start"]), "end": float(s["end"])})
    if not out or len({s["id"] for s in out}) != len(out):
        raise OmniError("Informe segmentos com ids únicos.")
    return sorted(out, key=lambda s: s["start"])


def _from_piece(name: str, piece: str) -> tuple[list[dict], dict]:
    """Segmentos e imagem limpa (sem as legendas em português) de uma peça de campanha já construída."""
    _, c = campaign._load(name)
    found = next((p for p in c["pieces"] if p["id"] == piece and p["kind"] == "video"), None)
    if not found or piece not in c["built"]:
        raise OmniError("piece precisa ser uma peça de vídeo já construída (build_campaign).")
    tl = projects.load_timeline(campaign._piece_project(name, piece))
    segments, at = [], 0.0
    for i, (scene, clip) in enumerate(zip(found["scenes"], tl["video"])):
        length = clip.get("duration") or clip["out"] - clip["in"]
        base = {"start": round(at, 3), "end": round(at + length, 3)}
        segments.append(base | {"id": f"c{i + 1}", "template": scene.get("caption") or scene["text"]})
        if scene.get("title"):
            segments.append(base | {"id": f"t{i + 1}", "template": scene["title"], "kind": "tela"})
        at += length
    return segments, {k: tl[k] for k in ("video", "width", "height", "fps")}


def define_localization(name: str, segments: list[dict] | None = None, video: str = "", subtitles: str = "",
                        campaign_name: str = "", piece: str = "", glossary: dict | None = None,
                        protected: list[str] | None = None, pronunciation: dict | None = None) -> dict:
    """Cria a localização (origem pt) de segments [{id,start,end,text,speaker,kind}], de subtitles ou de uma peça de campanha."""
    picture, sources = None, []
    if campaign_name:
        segments, picture = _from_piece(campaign_name, piece)
    elif subtitles:
        from .analyze import read_captions
        sources.append(str(safe_path(subtitles)))
        segments = [{k: c[k] for k in ("start", "end", "text")} for c in read_captions(sources[-1])]
    segments = _check_segments(segments or [])
    if video:
        p = safe_path(video)
        meta = get_metadata(str(p))
        if not meta.get("video"):
            raise OmniError("video precisa ter trilha de imagem.")
        total, v = meta["duration_s"], meta["video"]
        if segments[-1]["end"] > total + 0.05:
            raise OmniError(f"Há segmento depois do fim do vídeo ({total:.2f} s).")
        sources.append(str(p))
        picture = {"video": [{"src": str(p), "in": 0.0, "out": total}], "width": v["width"], "height": v["height"],
                   "fps": min(60, round(v.get("fps_avg") or v.get("fps_nominal") or 30))}
    made = projects.create_project(name, sources=sources)
    state = {"name": name, "source_language": "pt", "segments": segments, "picture": picture,
             "campaign": campaign_name, "glossary": glossary or {}, "protected": protected or [],
             "pronunciation": pronunciation or {}, "translations": {t: {} for t in TARGETS}, "history": [],
             "built": {}}
    write_atomic(Path(made["path"]) / FILE, json.dumps(state, ensure_ascii=False, indent=1))
    with _edit(made["project"]) as (_, s):  # glossário só preenche o segmento que cobre por inteiro
        for term, targets in s["glossary"].items():
            for seg in _segments(s):
                if seg["text"].strip().lower() == term.strip().lower():
                    for lang in set(targets) & set(TARGETS):
                        s["translations"][lang][seg["id"]] = {"text": targets[lang], "origin": "glossario",
                                                              "source": seg["text"]}
    return {"localization": made["project"], "segments": [s["id"] for s in segments], "next": "set_translations"}


def _language(language: str) -> str:
    if language not in TARGETS:
        raise OmniError(f"language deve ser um de: {', '.join(TARGETS)}")
    return language


def _review(state: dict, lang: str) -> dict:
    pending, stale, flags, open_ = [], [], {}, []
    for seg in _segments(state):
        t = state["translations"][lang].get(seg["id"])
        if not t:
            pending.append(seg["id"])
        elif t["source"] != seg["text"]:
            stale.append(seg["id"])
        elif found := check_text(seg["text"], t["text"], lang, state["protected"], state["glossary"]):
            flags[seg["id"]] = found
            if any(f["code"] not in CLEARABLE for f in found) or not t.get("approved"):
                open_.append(seg["id"])
    return {"pending": pending, "stale": stale, "flags": flags, "ready": not (pending or stale or open_)}


def set_translations(localization: str, language: str, translations: dict[str, str], origin: str = "cliente") -> dict:
    """Grava traduções fornecidas, por id de segmento, em um idioma (en|es). Os outros idiomas não mudam."""
    _language(language)
    if origin not in ORIGINS:
        raise OmniError(f"origin deve ser um de: {', '.join(ORIGINS)}")
    with _edit(localization) as (_, s):
        source = {seg["id"]: seg["text"] for seg in _segments(s)}
        if unknown := set(translations) - set(source):
            raise OmniError(f"Segmentos inexistentes: {', '.join(sorted(unknown))}")
        for key, text in translations.items():
            if not str(text).strip():
                raise OmniError(f"Tradução vazia em {key}.")
            s["translations"][language][key] = {"text": str(text).strip(), "origin": origin, "source": source[key]}
        return {"language": language, **_review(s, language)}


def update_source(localization: str, segments: dict[str, str]) -> dict:
    """Corrige o texto de origem e aponta as traduções que ficaram desatualizadas. O histórico é mantido."""
    with _edit(localization) as (_, s):
        known = {seg["id"]: seg for seg in s["segments"]}
        if unknown := set(segments) - set(known):
            raise OmniError(f"Segmentos inexistentes: {', '.join(sorted(unknown))}")
        if any("template" in known[k] for k in segments):
            raise OmniError("Texto de campanha muda por update_campaign.")
        for key, text in segments.items():
            s["history"].append({"id": key, "old": known[key]["text"], "new": text})
            known[key]["text"] = text
        return {"outdated": {lang: sorted(set(segments) & set(s["translations"][lang])) for lang in TARGETS}}


def approve_translations(localization: str, language: str, by: str, ids: list[str], reason: str) -> dict:
    """Registra revisão humana de avisos de redação (negação, condição, glossário). Valor divergente não se aprova."""
    _language(language)
    if not by.strip() or not reason.strip():
        raise OmniError("Informe quem revisou e o motivo.")
    with _edit(localization) as (_, s):
        review = _review(s, language)
        for key in ids:
            t = s["translations"][language].get(key)
            if not t or key in review["stale"]:
                raise OmniError(f"{key} não tem tradução atual.")
            if hard := [f for f in review["flags"].get(key, []) if f["code"] not in CLEARABLE]:
                raise OmniError(f"{key}: corrija a tradução ({hard[0]['detail']}).")
            t["approved"] = {"by": by, "reason": reason}
        return {"language": language, **_review(s, language)}


def localization_status(localization: str) -> dict:
    """Pendências, desatualizações, divergências e versões construídas de cada idioma."""
    _, s = _load(localization)
    return {"localization": localization, "segments": _segments(s), "history": s["history"],
            "languages": {lang: _review(s, lang) | {"built": s["built"].get(lang)} for lang in TARGETS},
            "language_quality": "não aferida: depende de revisão por pessoa"}


# --------------------------------------------------------------------------------------- construção
def _onset(y: np.ndarray, sr: int) -> float:
    loud = np.flatnonzero(np.abs(y) > np.abs(y).max() * 0.05)
    return loud[0] / sr if len(loud) else 0.0


def _speak(d: Path, text: str, voice_: str, lang: str, speed: float) -> dict:
    cache = d / "assets" / f"fala_{digest([text, voice_, lang, speed])}.wav"
    cache.parent.mkdir(exist_ok=True)
    if not cache.is_file():
        made = voice.narrate(text, voice=voice_, language=lang, speed=speed, enhance=False, pause=0.15)
        shutil.move(made["path"], cache)
    return {"path": str(cache), "duration": get_metadata(str(cache))["duration_s"]}


def _dub(d: Path, s: dict, segs: list[dict], texts: dict, lang: str, voices: dict, end: float) -> tuple[list, dict]:
    """Uma fala por segmento, no início dele. Usa a pausa seguinte e até 1,2x; nunca corta nem sobrepõe."""
    clips, rows, overflow = [], [], []
    speech = [x for x in segs if x["kind"] == "fala"]
    for i, seg in enumerate(speech):
        report(i / len(speech) * 0.6, f"{lang}: fala {i + 1}/{len(speech)}")
        room = (speech[i + 1]["start"] if i + 1 < len(speech) else end) - seg["start"]
        who = voices.get(seg["speaker"], "F1")
        said, speed = spoken(texts[seg["id"]], lang, s["pronunciation"].get(lang)), 1.0
        made = _speak(d, said, who, lang, speed)
        if made["duration"] > room:
            speed = round(min(MAX_SPEED, made["duration"] / room * 1.03), 2)
            made = _speak(d, said, who, lang, speed)
            if made["duration"] > room and speed < MAX_SPEED:  # a velocidade do sintetizador não é linear
                speed = MAX_SPEED
                made = _speak(d, said, who, lang, speed)
        row = {"id": seg["id"], "voice": who, "speed": speed, "speech_s": round(made["duration"], 2),
               "slot_s": round(seg["end"] - seg["start"], 2), "room_s": round(room, 2),
               "over_slot_s": round(max(0.0, made["duration"] - (seg["end"] - seg["start"])), 2)}
        rows.append(row)
        if made["duration"] > room + 0.02:
            overflow.append({"id": seg["id"], "excess_s": round(made["duration"] - room, 2),
                             "shorten_pct": round(100 * (1 - room / made["duration"]))})
        clips.append({"src": made["path"], "role": "voice", "at": seg["start"]})
    overlaps = sum(a["at"] + r["speech_s"] > b["at"] + 0.02 for a, b, r in zip(clips, clips[1:], rows))
    return clips, {"status": "estouro" if overflow else "completa", "segments": rows, "overflow": overflow,
                   "overlaps": int(overlaps)}


def _sync_error_ms(mix: Path, clips: list[dict]) -> int:
    """Diferença entre a entrada planejada e a medida de cada fala na faixa mixada."""
    import soundfile as sf
    y, sr = sf.read(mix, dtype="float32", always_2d=True)
    y, worst = y.mean(axis=1), 0.0
    for c in clips:
        x, rate = sf.read(c["src"], dtype="float32", always_2d=True)
        x = x.mean(axis=1)
        a = max(0, int((c["at"] - 0.1) * sr))
        part = y[a:int(c["at"] * sr) + int(len(x) / rate * sr)]
        worst = max(worst, abs(a / sr + _onset(part, sr) - c["at"] - _onset(x, rate)))
    return round(worst * 1000)


def _cues(segs: list[dict], texts: dict, fmt: str) -> str:
    sep = "," if fmt == "srt" else "."
    cues = [f"{seg['id']}\n{_stamp(seg['start'], sep)} --> {_stamp(seg['end'], sep)}\n"
            + "\n".join(textwrap.wrap(texts[seg["id"]].replace("-->", "→"), 42)) + "\n" for seg in segs]
    return ("WEBVTT\n\n" if fmt == "vtt" else "") + "\n".join(cues)


def _build(d: Path, s: dict, lang: str, out: Path, voices: dict, dub: bool, bed: str, quality: str) -> dict:
    segs = _segments(s)
    texts = {k: v["text"] for k, v in s["translations"][lang].items()}
    pic = s["picture"]
    end = sum(c.get("duration") or c["out"] - c["in"] for c in pic["video"]) if pic else max(x["end"] for x in segs)
    speech = [x for x in segs if x["kind"] == "fala"]
    for fmt in ("srt", "vtt"):
        write_atomic(out / f"legendas.{fmt}", _cues(speech or segs, texts, fmt))
    write_atomic(out / "glossario.json", json.dumps(
        {"glossary": s["glossary"], "protected": s["protected"], "pronunciation": s["pronunciation"].get(lang, {})},
        ensure_ascii=False, indent=1))
    clips, info = [], {"status": "não pedida"}
    if dub and speech:
        if path_of("tts-supertonic") is None or lang not in voice.LANGS:
            info = {"status": "indisponível", "reason": "sem voz local para o idioma; só legendas"}
        else:
            clips, info = _dub(d, s, segs, texts, lang, voices, end)
    dubbed = info["status"] == "completa"
    words = [w for x in speech for w in voice._word_times(texts[x["id"]], x["start"], np.ones(
        max(1, int((x["end"] - x["start"]) * 100)), np.float32), 100)]
    tl = {"name": lang, **(pic or {"width": 1080, "height": 1920, "fps": 30, "video": [
        {"src": "color:#000000", "duration": round(end, 3)}]}), "audio": [], "captions": {"words": words},
        "titles": [{"text": texts[x["id"]], "at": x["start"], "duration": x["end"] - x["start"]}
                   for x in segs if x["kind"] == "tela"]}
    notes = []
    if dubbed:
        tl["video"] = [c | {"mute": True} for c in tl["video"]]
        tl["audio"] = clips
        track = timeline.validate(tl)
        render.mix_audio(track, out / "voz.wav")
        info["max_sync_error_ms"] = _sync_error_ms(out / "voz.wav", clips)
        if bed:
            tl["audio"] = [*clips, {"src": str(safe_path(bed)), "role": "music", "at": 0.0}]
        notes.append("fundo: trilha fornecida em bed" if bed else
                     "o áudio original foi retirado; nenhuma separação de música/efeitos foi feita")
    elif info["status"] != "não pedida":
        notes.append("dublagem parcial: vídeo mantém o áudio original em português")
    cps = {x["id"]: round(len(texts[x["id"]]) / (x["end"] - x["start"]), 1) for x in speech}
    result = {"language": lang, "folder": str(out), "dub": info, "notes": notes,
              "fast_captions": {k: v for k, v in cps.items() if v > CPS}, "lip_sync": "não feito",
              "origins": dict(Counter(v["origin"] for v in s["translations"][lang].values())),
              "validation": {"ok": True, "video": bool(pic)}}
    tl = timeline.validate(tl)
    write_atomic(out / "timeline.json", json.dumps(tl, ensure_ascii=False, indent=1))
    if pic:
        made = render.render(tl, out / "video.mp4", quality=quality)
        w, h = (int(v) for v in made["render_resolution"].split("x"))
        check = qa.validate_media(str(out / "video.mp4"),
                                  {"width": w, "height": h, "duration_s": made["duration_s"], "audio": dubbed})
        if not check["valid"]:
            raise OmniError(f"Validação técnica reprovada: {check['issues']}")
        result["validation"] |= {"resolution": made["render_resolution"], "duration_s": made["duration_s"]}
    result["version"] = projects.save_timeline(d.name, tl, f"versão {lang}")["version"]
    return result


def build_localization(localization: str, languages: list[str] | None = None, voices: dict | None = None,
                       dub: bool = True, bed: str = "", quality: str = "preview") -> dict:
    """Legendas SRT/VTT, locução, vídeo e projeto por idioma. voices: {locutor: F1–F5|M1–M5}. Só refaz o que mudou."""
    if quality not in ("preview", "final"):
        raise OmniError("quality deve ser preview ou final.")
    if bad := set((voices or {}).values()) - set(voice.VOICES):
        raise OmniError(f"Vozes inexistentes: {', '.join(sorted(bad))}")
    langs = [_language(x) for x in languages or TARGETS]
    d, _ = _load(localization)
    built, reused, blocked = {}, [], {}
    with file_lock(d / ".build.lock"):
        for lang in langs:
            _, s = _load(localization)
            review = _review(s, lang)
            if not review["ready"]:
                blocked[lang] = {k: review[k] for k in ("pending", "stale", "flags")}
                continue
            fp = digest([[(x["id"], x["start"], x["end"], x["speaker"], x["kind"], s["translations"][lang][x["id"]]["text"])
                          for x in _segments(s)], s["picture"], s["glossary"], s["protected"], s["pronunciation"].get(lang),
                         voices or {}, dub, content_id(safe_path(bed)) if bed else "", quality])
            final = d / "versions" / lang / fp
            if (final / "done.json").is_file():
                reused.append(lang)
            else:
                part = final.with_name(f".{fp}.part")
                shutil.rmtree(part, ignore_errors=True)
                part.mkdir(parents=True)
                try:
                    info = _build(d, s, lang, part, voices or {}, dub, bed, quality) | {"folder": str(final)}
                    write_atomic(part / "done.json", json.dumps(info, ensure_ascii=False, indent=1))
                    os.rename(part, final)
                finally:
                    shutil.rmtree(part, ignore_errors=True)
                built[lang] = info
            with _edit(localization) as (_, state):
                state["built"][lang] = str(final)
    return {"localization": localization, "built": built, "reused": reused, "blocked": blocked}
