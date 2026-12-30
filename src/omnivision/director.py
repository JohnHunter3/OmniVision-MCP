"""Diretor criativo: do pedido à timeline editável.

As regras aqui são determinísticas: estruturam, cortam, enquadram e aplicam preferências. O texto criativo
final (frases, argumento) vem do cliente de IA ou do usuário, nos campos `points` e `script`.
"""

from __future__ import annotations

import copy
import re
from collections import Counter
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np

from . import projects
from .core import IMAGE_EXT, OmniError, digest, heavy_slot, report, safe_path
from .media import get_metadata, load_frame
from .memory import fold, get_profile, pref
from .timeline import FORMATS, duration, layout, summary, to_timeline_time, validate

GOALS = {"vender": r"vend|venda|oferta|promo|desconto|compr", "captar contatos": r"lead|contato|whats|direct|simul|cadastr",
         "educar": r"ensin|explic|tutorial|dica|aula|aprend|educa", "engajar": r"engaj|viral|coment|compartilh|divert|humor",
         "institucional": r"institucional|marca|empresa|apresenta"}
TONES = {"energético": r"energ|animad|dinamic|rapid|agressiv", "elegante": r"elegan|premium|luxo|sofistic|minimal",
         "emocional": r"emoc|inspira|histor|sentim", "sério": r"seri|profission|corporativ|credibil",
         "divertido": r"divert|engrac|humor|leve"}
SHOT_LENGTH = {"fast": 1.4, "medium": 2.4, "slow": 4.0}
FILLERS = {"hum", "ahn", "ahm", "hã", "ãh", "ããh", "éé", "ééé", "uhm", "hmm", "ãã", "eh"}
# Palavras (já sem acento) que mudam o sentido da frase: negação, condição, número e unidade.
NEGATIONS = set("nao nem nunca jamais sem nenhum nenhuma".split())
CONDITIONS = set("se so somente apenas exceto salvo menos mas porem caso desde ate".split())
NUMBERS = set("dois duas tres quatro cinco seis sete oito nove dez onze doze treze quatorze catorze quinze dezesseis "
              "dezessete dezoito dezenove vinte trinta quarenta cinquenta sessenta setenta oitenta noventa cem cento "
              "duzentos trezentos quinhentos mil milhao milhoes meio meia".split())
UNITS = set("real reais centavo centavos dolar dolares euro euros por porcento mil milhao milhoes grama gramas kg quilo "
            "quilos litro litros ml metro metros cm km dia dias semana semanas mes meses ano anos hora horas minuto "
            "minutos segundo segundos vez vezes parcela parcelas".split())
# Frase que começa assim ressalva a anterior: o corte para encurtar não as separa.
CAVEATS = set("mas porem contudo entretanto exceto salvo so somente apenas desde se caso menos nao nem consulte "
              "valido sujeito ate".split())
# "Até logo." é despedida, não prazo.
FAREWELL = re.compile(r"ate (logo|mais( tarde)?|breve|ja|la|amanha|entao|a proxima|o proximo( video)?)( pessoal| gente)?")
# "Não vale...", "Não é cumulativo": restrição da frase anterior, mesmo quando pedida como obrigatória.
RESTRICTS = re.compile(r"nao (se aplica|vale|valid|inclu|cumulativ|acumula|abrange|cobre|contempla|aceit|substitu|serve|"
                       r"e |sao |esta |estao )")


def _token(word: str) -> str:
    return re.sub(r"[^\w$%]+", "", fold(word))


def _meaning(tokens: list[str]) -> Counter:
    return Counter(t for t in tokens if t in NEGATIONS | CONDITIONS | NUMBERS | UNITS or any(c.isdigit() for c in t))


# Condição comercial, direito de mídia e afirmação factual não se presumem.
PENDING = {"condição comercial": r"r\$|\breais\b|%|parcel|descont|gratis|de graca|garanti|promoc|frete|a partir de",
           "direitos de mídia": r"\bmusica|\btrilha|depoimento|\blogo(tipo)?\b|imagens? de terceir",
           "afirmação factual": r"\bo melhor\b|\ba melhor\b|\bmaior\b|\bunic[oa]\b|comprovad|cientific|lider|numero 1|\d+\s*(anos|clientes|vezes)"}
APPROACHES = {"demonstração": r"\b(veja|vejam|olha|olhem|mostr\w*|aqui|na pratica|passo|clique|abra|aperte|teste|exemplo)\b",
              "explicação": r"\b(porque|por que|porques?|motivo|significa|ou seja|entenda|diferenca|importa|vantagem|como funciona)\b"}


def _norm(word: str) -> str:
    """Palavra para comparar termos: mantém a pontuação interna (49,90 não é 4.990)."""
    return fold(word).strip(".,!?…:;\"'()[]«»“”-")


def _tokens(text: str) -> list[str]:
    return [t for t in map(_norm, str(text).split()) if t]


def _hits(stream: list[str], phrase: list[str]) -> list[range]:
    n = len(phrase)
    return [range(i, i + n) for i in range(len(stream) - n + 1) if n and stream[i:i + n] == phrase]


def _pending(text: str) -> list[dict]:
    t = fold(text)
    return [{"kind": k, "found": m.group(0), "action": "confirme antes de publicar"}
            for k, rx in PENDING.items() if (m := re.search(rx, t))]


# ------------------------------------------------------------------------------- briefing
def create_brief(request: str, project: str = "", domain: str = "", **fields) -> dict:
    """Interpreta um pedido em linguagem natural e completa com as preferências. Campos podem ser informados
    diretamente (format, duration_s, goal, audience, tone, cta, points, music, palette, required, forbidden,
    preserve, materials). Padrões voltam em `assumptions` (trocáveis) e o que não se presume em `pending`."""
    if len(request.strip()) < 3:
        raise OmniError("Descreva o pedido.")
    allowed = {"format", "duration_s", "goal", "audience", "tone", "cta", "points", "music", "palette", "title",
               "required", "forbidden", "preserve", "materials"}
    if extra := set(fields) - allowed:
        raise OmniError(f"Campos desconhecidos no briefing: {', '.join(sorted(extra))}. Use: {', '.join(sorted(allowed))}")
    text, profile = fold(request), get_profile(project, domain)
    fmt = next((k for k in FORMATS if re.search(rf"\b{k[:5]}", text)), "")
    if not fmt:
        fmt = "youtube" if re.search(r"horizontal|16.?9|paisagem", text) else "reels"
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(s\b|seg|min)", text)
    seconds = float(m.group(1).replace(",", ".")) * (60 if m.group(2) == "min" else 1) if m else None
    find = lambda table: next((k for k, rx in table.items() if re.search(rx, text)), "")
    aud = re.search(r"(?:p[uú]blico(?:-alvo)?|para)\s*:?\s+((?:jovens|empres|cliente|famil|mulher|homen|investid|profission|adult|estud)[^.,;\n]*)",
                    request, re.I)
    brief = {"request": request.strip(), "title": "", "format": fmt, "duration_s": seconds or pref(profile, "duration.target_s", 30.0),
             "goal": find(GOALS), "tone": find(TONES), "audience": aud.group(1).strip() if aud else "", "cta": "", "points": [],
             "music": pref(profile, "music.genre", ""), "palette": pref(profile, "color.palette", []),
             "required": [], "forbidden": [], "preserve": [], "materials": []}
    brief |= {k: v for k, v in fields.items() if v not in (None, "")}
    if brief["format"] not in FORMATS:
        raise OmniError(f"format deve ser um de: {', '.join(FORMATS)}")
    brief["duration_s"] = float(np.clip(float(brief["duration_s"]), 3, 3600))
    brief["title"] = brief["title"] or " ".join(request.split()[:7])
    brief["resolution"] = list(FORMATS[brief["format"]])
    for k in ("required", "forbidden", "preserve", "materials"):
        brief[k] = [brief[k]] if isinstance(brief[k], (str, dict)) else list(brief[k])
    if both := [r for r in brief["required"] if any(_hits(_tokens(r), _tokens(f)) for f in brief["forbidden"])]:
        raise OmniError(f"Termo obrigatório contém termo proibido: {', '.join(both)}")
    missing = [k for k in ("goal", "audience", "cta", "points") if not brief[k]]
    used = {k: v["value"] for k, v in profile["preferences"].items()}
    assumed = []
    if not fields.get("format") and not re.search(r"reels|story|stories|shorts|tiktok|youtube|feed|quadrad|horizontal|vertical|16.?9|paisagem", text):
        assumed.append({"field": "format", "value": brief["format"]})
    if not fields.get("duration_s") and not m:
        assumed.append({"field": "duration_s", "value": brief["duration_s"],
                        "basis": "preferência" if "duration.target_s" in used else "padrão"})
    assumptions = [{"basis": "padrão"} | a | {"undo": f"informe `{a['field']}` para trocar"} for a in assumed]
    said = " ".join([request, brief["cta"], brief["music"], *map(str, brief["points"]), *map(str, brief["required"])])
    return {"brief": brief, "missing": missing, "preferences_applied": used,
            "assumptions": assumptions, "pending": _pending(said),
            "next": "Complete `points` (ideias em ordem) e `cta`, depois chame generate_script."}


SECTIONS = {
    "curto": [("gancho", .12, "Pergunta, número ou contraste que prende em até 3 s"),
              ("contexto", .18, "Por que isso importa para o público"),
              ("desenvolvimento", .52, "Um ponto por bloco, do mais forte ao mais simples"),
              ("chamada", .18, "Uma única ação, clara e verificável")],
    "longo": [("gancho", .05, "Promessa do vídeo em até 10 s"), ("introdução", .10, "Quem fala e o que será visto"),
              ("desenvolvimento", .65, "Pontos em ordem lógica, com exemplo"), ("resumo", .12, "Reforço das ideias"),
              ("chamada", .08, "Próximo passo")]}


def generate_script(brief: dict, points: list[str] | None = None) -> dict:
    """Roteiro por blocos com tempo, objetivo e limite de palavras. Usa os `points`; o que falta fica marcado."""
    banned = [_tokens(f) for f in brief.get("forbidden") or []]
    points = [str(p).strip() for p in points or brief.get("points") or []
              if str(p).strip() and not any(_hits(_tokens(str(p)), f) for f in banned)]
    total = float(brief.get("duration_s", 30))
    blocks, t = [], 0.0
    for name, share, guide in SECTIONS["curto" if total <= 90 else "longo"]:
        length = total * share
        closing = [brief["cta"]] if brief.get("cta") else points[-1:] if len(points) > 2 else []
        body = points[1:-1] if closing and not brief.get("cta") else points[1:]
        lines = {"gancho": points[:1], "contexto": body[:1] if len(body) > 2 else [], "introdução": [],
                 "desenvolvimento": body[1:] if len(body) > 2 else body, "resumo": [],
                 "chamada": closing}[name]
        for i, line in enumerate(lines or [""]):
            d = length / max(1, len(lines))
            words = round(d * 2.5)
            blocks.append({"section": name, "start": round(t, 1), "end": round(t + d, 1), "text": line, "guide": guide,
                           "max_words": words, "status": "a escrever" if not line else
                           "longo demais" if len(line.split()) > words * 1.15 else "ok"})
            t += d
    return {"title": brief.get("title", ""), "duration_s": total, "blocks": blocks,
            "pending": sum(b["status"] != "ok" for b in blocks), "pace": "150 palavras por minuto"}


FRAMING = ["plano médio", "close", "detalhe", "plano aberto"]
MOVES = ["câmera fixa", "aproximação lenta", "movimento lateral suave", "câmera na mão estabilizada"]


def generate_storyboard(script: dict, style: dict | None = None) -> dict:
    """Quadros com enquadramento, movimento e texto por bloco, alternando para não repetir."""
    target = (style or {}).get("pacing", {}).get("shot_median_s") or 2.8
    shots, k = [], 0
    for b in script["blocks"]:
        n = max(1, round((b["end"] - b["start"]) / max(1.0, target)))
        for i in range(n):
            a = b["start"] + (b["end"] - b["start"]) * i / n
            frame = "close" if b["section"] == "gancho" and not i else FRAMING[k % 4]
            shots.append({"shot": len(shots) + 1, "section": b["section"], "start": round(a, 1),
                          "end": round(b["start"] + (b["end"] - b["start"]) * (i + 1) / n, 1), "framing": frame,
                          "movement": MOVES[(k // 2) % 4], "text": b["text"] if not i else "",
                          "visual": "" if i else b["guide"]})
            k += 1
    return {"title": script["title"], "shots": shots, "note": "`visual` é a intenção; descreva a imagem de cada quadro."}


def production_plan(brief: dict, script: dict | None = None, storyboard: dict | None = None) -> dict:
    """Pré-produção: equipe mínima, câmera, luz, arte, música, edição, recursos, cronograma e checklist."""
    script = script or generate_script(brief)
    storyboard = storyboard or generate_storyboard(script)
    shots, w, h = storyboard["shots"], *brief.get("resolution", (1080, 1920))
    setups: dict[str, list[int]] = {}
    for s in shots:
        setups.setdefault(s["framing"], []).append(s["shot"])
    tone = brief.get("tone") or "sério"
    light = {"elegante": "luz lateral suave com contraste e fundo escuro", "energético": "luz frontal ampla e cor de fundo viva",
             "emocional": "luz quente de janela, contraste baixo", "divertido": "luz difusa clara, cores saturadas"}.get(
        tone, "luz principal a 45°, preenchimento suave e recorte no fundo")
    minutes = len(shots) * 6 + 40
    return {"concept": {"title": brief.get("title"), "goal": brief.get("goal") or "a definir", "tone": tone,
                        "audience": brief.get("audience") or "a definir"},
            "shot_list": [{"setup": f, "shots": n} for f, n in setups.items()],
            "camera": {"resolution": f"{w}x{h}", "fps": 30, "shutter": "1/60", "note": "Gravar em 4K permite reenquadrar sem perda."},
            "lighting": light, "art": {"palette": brief.get("palette") or [], "wardrobe": "cores lisas, sem listras finas"},
            "music": {"genre": brief.get("music") or "a definir", "role": "apoio, 10 dB abaixo da voz"},
            "edit": {"shots": len(shots), "average_shot_s": round(brief["duration_s"] / max(1, len(shots)), 1), "captions": True},
            "resources": ["câmera ou celular", "microfone de lapela", "tripé", "luz principal", "cartão com espaço livre"],
            "schedule_min": {"montagem": 40, "gravação": len(shots) * 6, "edição": round(brief["duration_s"] * 4), "total_set": minutes},
            "checklist": ["Bateria e cartão conferidos", "Som testado com fone", "Balanço de branco travado", "Foco travado no rosto",
                          "3 s de folga antes e depois de cada fala", "Uma tomada extra do gancho e da chamada",
                          "Texto dentro da área segura do aplicativo"]}


# ------------------------------------------------------------------------- corte inteligente
def _words(path: str, language: str | None) -> list[dict]:
    from .captions import words_from
    try:
        return words_from(path, language)
    except OmniError:
        return []


def _audible(path: str, spans: list[tuple[float, float]], keep_silent: bool = False) -> list[tuple[float, float]]:
    """Encolhe cada trecho até onde há som: os tempos do transcritor incluem silêncio nas pontas.
    Trecho sem som sai da lista; com keep_silent volta como veio (um resultado por trecho)."""
    from .media import audio_samples
    if not spans:
        return []
    sr, hop = 16000, 320
    y = audio_samples(Path(path), sr)
    rms = np.sqrt((y[:len(y) // hop * hop].reshape(-1, hop) ** 2).mean(axis=1))
    loud, out = rms > max(np.percentile(rms, 95) * 0.06, 1e-4), []
    for a, b in spans:
        i = np.where(loud[int(a * sr / hop):int(b * sr / hop) + 1])[0]
        if keep_silent and len(i) >= 3:  # fala: resto curtíssimo da linha vizinha, separado por pausa longa
            islands = np.split(i, np.where(np.diff(i) > 0.5 * sr / hop)[0] + 1)
            kept = [k for n, k in enumerate(islands) if len(k) * hop / sr >= 0.3 or n not in (0, len(islands) - 1)]
            i = np.concatenate(kept) if kept else i
        if len(i) >= 3:
            base = int(a * sr / hop)
            out.append(((base + i[0]) * hop / sr, (base + i[-1] + 1) * hop / sr))
        elif keep_silent:
            out.append((a, b))
    return out


def talk_ranges(path: str, max_pause: float = 0.45, pad: float = 0.09, language: str | None = None,
                drop_repeats: bool = True) -> dict:
    """Trechos de fala a manter: sem pausas longas, hesitações nem tomadas repetidas (fica a última)."""
    from .audio import detect_speech
    p = str(safe_path(path))
    total = get_metadata(p)["duration_s"]
    segs = [(s["start"], s["end"]) for s in detect_speech(p)["segments"]]
    words, removed = _words(p, language), []
    # o detector de voz perde palavras curtas isoladas ("Olá!"): o que foi transcrito também conta como fala
    lost = [(w["start"], w["end"]) for w in words if not any(a - pad <= w["start"] and w["end"] <= b + pad for a, b in segs)]
    segs = sorted(segs + _audible(p, lost))
    if drop_repeats and words:
        sentences, cur = [], []
        for w in words:
            cur.append(w)
            if re.search(r"[.!?…]$", w["w"]):
                sentences.append(cur)
                cur = []
        if cur:
            sentences.append(cur)
        text = lambda s: re.sub(r"\W+", " ", fold(" ".join(w["w"] for w in s))).strip()
        for a, b in zip(sentences, sentences[1:]):
            x, y = text(a), text(b)
            # parecida não basta: "não", preço ou condição diferente é outra informação, não outra tomada
            similar = SequenceMatcher(None, x, y).ratio() > 0.82 and _meaning(x.split()) == _meaning(y.split())
            if len(x.split()) >= 3 and (similar or (len(x.split()) >= 4 and (y + " ").startswith(x + " "))):
                removed.append({"start": a[0]["start"], "end": b[0]["start"], "reason": "tomada repetida", "text": " ".join(w["w"] for w in a)})
    for w in words:
        if fold(w["w"]).strip(".,!?… ") in {fold(f) for f in FILLERS}:
            removed.append({"start": w["start"], "end": w["end"], "reason": "hesitação", "text": w["w"]})
    keep: list[list[float]] = []
    for a, b in segs:
        a, b = max(0.0, a - pad), min(total, b + pad)
        if keep and a - keep[-1][1] < max(0.02, max_pause - 2 * pad):
            keep[-1][1] = max(b, keep[-1][1])
        else:
            keep.append([a, b])
    def speaks(a: float, b: float) -> bool:  # sobra curta ainda pode ser uma palavra inteira ("não")
        return any(a <= (w["start"] + w["end"]) / 2 < b and fold(w["w"]).strip(".,!?… ") not in {fold(f) for f in FILLERS}
                   for w in words)

    for r in removed:
        out = []
        for a, b in keep:
            if r["end"] <= a or r["start"] >= b:
                out.append([a, b])
                continue
            if r["start"] - a > 0.25 or speaks(a, r["start"]):
                out.append([a, r["start"]])
            if b - r["end"] > 0.25 or speaks(r["end"], b):
                out.append([max(a, r["end"] - 0.02), b])
        keep = out
    kept = sum(b - a for a, b in keep)
    return {"ranges": [[round(a, 3), round(b, 3)] for a, b in keep], "duration_s": total, "kept_s": round(kept, 2),
            "removed_s": round(total - kept, 2), "removed": removed, "words": words}


def subject_focus(path: str, start: float, end: float, w: int, h: int, zoom: float = 1.0) -> dict:
    """Posição do corte que mantém rostos (ou o assunto principal) e textos dentro do quadro de destino.
    Quando não cabem, devolve fit="blur" (margens). range: focos que continuam mostrando tudo."""
    from .ocr import read_image
    from .semantics import faces_in, subject_mask
    meta = get_metadata(path)
    v = meta["video"]
    k = max(w / v["width"], h / v["height"])
    rel = (w / (v["width"] * k), h / (v["height"] * k))  # parte visível em cada eixo
    free = [[0.0, 1.0], [0.0, 1.0]]
    if min(rel) > 0.97:
        return {"focus": [0.5, 0.5], "found": "sem corte", "fit": "cover", "zoom": True, "range": free}
    times = [0.0] if meta["type"] == "image" else [start + (end - start) * q for q in (0.2, 0.5, 0.8)]
    pts, found, faces_box, subject_box, text_box = [], "centro", [], [], []
    for t in times:
        img, _ = load_frame(path, t, 640)
        with heavy_slot():
            # texto miúdo (placa ao fundo, estampa) não obriga a pôr margens
            text_box += [(x, y, x + bw, y + bh, 0.0) for x, y, bw, bh in (i["bbox"] for i in read_image(img, fast=True))
                         if bh >= 0.025]
        try:
            if faces := faces_in(img):
                x, y, bw, bh = faces[0]["bbox"]
                pts.append((x + bw / 2, y + bh / 2 + 0.12 * rel[1], 3))
                faces_box += [(a, b, a + c, b + d, 0.0) for a, b, c, d in (f["bbox"] for f in faces) if c >= 0.4 * bw]
                found = "rosto"
                continue
        except OmniError:
            pass
        if found != "rosto":
            try:
                m = subject_mask(img)
                if (m > 0.5).mean() > 0.01:
                    ys, xs = np.where(m > 0.5)
                    pts.append((xs.mean() / m.shape[1], ys.mean() / m.shape[0], 1))
                    x0, x1 = np.percentile(xs, (1, 99)) / m.shape[1]
                    y0, y1 = np.percentile(ys, (1, 99)) / m.shape[0]
                    subject_box.append((x0, y0, x1, y1, 0.05))  # a borda da máscara é imprecisa
                    found = "assunto"
            except OmniError:
                pass
    boxes = (faces_box if found == "rosto" else subject_box) + text_box
    if text_box and found == "centro":
        found = "texto"
    wanted = [0.5, 0.5]
    if pts:
        best = max(p[2] for p in pts)
        center = np.median([p[:2] for p in pts if p[2] == best], axis=0)
        wanted = [0.5 if r > 0.97 else float(np.clip((c - r / 2) / (1 - r), 0, 1)) for c, r in zip(center, rel)]

    def limits(z: float) -> list | None:
        out = []
        for axis, r in enumerate(rel):
            if r > 0.97 or not boxes:
                out.append([0.0, 1.0])
                continue
            seen = r / z  # início do corte entre: fim de cada caixa - visível, e começo de cada caixa
            trim = [(b[axis + 2] - b[axis]) * b[4] for b in boxes]
            lo = max(0.0, max(b[axis + 2] - t for b, t in zip(boxes, trim)) - seen)
            hi = min(1 - seen, min(b[axis] + t for b, t in zip(boxes, trim)))
            if hi < lo - 0.005:
                return None
            out.append([float(lo / (1 - seen)), float(max(lo, hi) / (1 - seen))])
        return out

    keep_zoom = (ok := limits(zoom)) is not None
    ok = ok or limits(1.0)
    fit = "cover" if ok else "blur"
    ok = ok or free
    focus = [round(float(np.clip(c, lo, hi)), 3) for c, (lo, hi) in zip(wanted, ok)]
    return {"focus": focus, "found": found, "fit": fit, "zoom": keep_zoom, "range": ok}


def auto_reframe(timeline: dict, format: str = "reels") -> dict:
    """Muda o formato da timeline e ajusta o corte de cada clipe a rostos, assunto e texto; usa margens quando
    o corte esconderia algum deles."""
    if format not in FORMATS:
        raise OmniError(f"format deve ser um de: {', '.join(FORMATS)}")
    tl = copy.deepcopy(timeline)
    tl["width"], tl["height"] = FORMATS[format]
    tl, seen, found, prev = validate(tl), {}, {}, None
    for i, c in enumerate(tl["video"]):
        if c["src"].startswith("color:"):
            prev = None
            continue
        key = (c["src"], c["in"], c["out"], max(c.get("zoom", [1.0])))
        if key not in seen:
            seen[key] = subject_focus(c["src"], c["in"], c["out"], tl["width"], tl["height"], key[3])
        r = seen[key]
        c["focus"], found[c["id"]] = r["focus"], r["found"]
        if c["fit"] == "cover":
            c["fit"] = r["fit"]
        if not r["zoom"]:
            c.pop("zoom", None)
        # tomada contínua: repete o enquadramento anterior se ele ainda mostra tudo, sem salto no corte
        if prev and prev["src"] == c["src"] and abs(c["in"] - prev["out"]) < 0.05 and prev["fit"] == c["fit"] == "cover":
            if all(lo - 0.005 <= f <= hi + 0.005 for f, (lo, hi) in zip(prev["focus"], r["range"])):
                c["focus"] = prev["focus"]
        prev = c
        report((i + 1) / len(tl["video"]), "reenquadrando")
    return {"timeline": tl, "clips": [{"id": c["id"], "focus": c["focus"], "fit": c["fit"], "found": found.get(c["id"])}
                                      for c in tl["video"]]}


def _map_words(tl: dict, src: str, words: list[dict]) -> list[dict]:
    """Leva as palavras do tempo da mídia para o tempo da timeline, descartando o que foi cortado."""
    out = []
    for w in words:
        mid = (w["start"] + w["end"]) / 2
        at = to_timeline_time(tl, src, mid)
        if at is not None:
            half = (w["end"] - w["start"]) / 2
            out.append({"w": w["w"], "start": max(0.0, at - half), "end": at + half})
    out.sort(key=lambda w: w["start"])
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], max(a["start"] + 0.04, b["start"]))
    return out


def remove_silence(path: str, max_pause: float = 0.45, captions: bool = False, language: str = "") -> dict:
    """Timeline sem pausas, hesitações e repetições. A mídia original não muda."""
    r = talk_ranges(path, max_pause, language=language or None)
    if not r["ranges"]:
        raise OmniError("Nenhuma fala encontrada; nada foi cortado.")
    v = get_metadata(path).get("video")
    if not v:
        raise OmniError("remove_silence monta uma timeline de vídeo; o arquivo só tem áudio.")
    p = str(safe_path(path))
    tl = validate({"name": Path(p).stem, "width": min(v["width"], 4096), "height": min(v["height"], 4096),
                   "fps": min(60, round(v.get("fps_avg") or 30, 3)), "video": [{"src": p, "in": a, "out": b} for a, b in r["ranges"]]})
    if captions:
        tl["captions"] = {"style": {}, "words": _map_words(tl, p, r["words"])}
        tl = validate(tl)
    return {"timeline": tl, "removed_s": r["removed_s"], "removed": r["removed"][:20], "summary": summary(tl)}


def synchronize_music(timeline: dict, music: str, tolerance: float = 0.35, every: int = 1, gain_db: float = -6) -> dict:
    """Coloca a música e move os cortes para a batida mais próxima (só apara ou estende dentro da mídia).
    every: 1 = toda batida, 2 = a cada duas, 4 = compasso."""
    from .music import analyze_music
    m = analyze_music(music)
    beats = np.array(m["beats_s"][:: max(1, every)])
    if len(beats) < 3:
        raise OmniError("A música não tem pulso rítmico detectável.")
    tl = validate(copy.deepcopy(timeline))
    tl["audio"] = [a for a in tl["audio"] if a["role"] != "music"]
    p = str(safe_path(music))
    tl["audio"].append({"src": p, "at": 0, "role": "music", "gain_db": gain_db, "fade_out": 1.0,
                        "loop": get_metadata(p)["duration_s"] < duration(tl)})
    period = float(np.median(np.diff(beats)))
    while beats[-1] < duration(tl) + 2:
        beats = np.append(beats, beats[-1] + period)
    fps, before, moved = tl["fps"], [], 0
    speech = bool(tl["captions"]["words"])
    for i in range(len(tl["video"]) - 1):
        lay = layout(tl)
        cut = lay[i + 1]["start"] / fps + tl["video"][i + 1].get("transition", {}).get("duration", 0) / 2
        near = float(beats[np.abs(beats - cut).argmin()])
        before.append(abs(near - cut))
        c, delta = tl["video"][i], near - cut
        still = c["src"].startswith("color:") or Path(c["src"]).suffix.lower() in IMAGE_EXT
        top = 3600 if still else get_metadata(c["src"])["duration_s"]
        new = c["out"] + delta * c["speed"]
        # com fala, só estende: aparar cortaria a última sílaba
        if abs(delta) <= tolerance and (delta >= 0 or not speech) and new <= top and new - c["in"] > 0.3:
            c["out"] = round(new, 4)
            moved += abs(delta) > 0.5 / fps
    old = timeline
    tl = validate(tl)
    if speech:
        tl["captions"]["words"] = _shift_words(validate(copy.deepcopy(old)), tl)
    lay = layout(tl)
    after = [float(np.abs(beats - (lay[i + 1]["start"] / fps + tl["video"][i + 1].get("transition", {}).get("duration", 0) / 2)).min())
             for i in range(len(lay) - 1)]
    tl["markers"] = [{"t": round(float(b), 3), "name": "batida"} for b in beats if b < duration(tl)][:400]
    return {"timeline": tl, "bpm": m["tempo"]["bpm"], "cuts_moved": moved,
            "on_beat_before": sum(x < 0.05 for x in before), "on_beat_after": sum(x < 0.05 for x in after), "cuts": len(after)}


def _shift_words(old: dict, new: dict) -> list[dict]:
    a, b, out = layout(old), layout(new), []
    for w in old["captions"]["words"]:
        i = max((k for k, p in enumerate(a) if p["start"] / old["fps"] <= w["start"] + 1e-3), default=0)
        d = (b[i]["start"] - a[i]["start"]) / old["fps"]
        out.append(w | {"start": round(w["start"] + d, 3), "end": round(w["end"] + d, 3)})
    return out


# ---------------------------------------------------------------------- seleção de fala
def _units(talk: list, required: list = (), forbidden: list = ()) -> list[dict]:
    """Frases completas do que sobrou da fala; a ressalva fica na mesma unidade da afirmação.

    Exceção: frase com "Não" pedida como obrigatória, que não é restrição, se solta de uma anterior proibida. A
    afirmação proibida sai inteira, então nada fica no corte sem a sua ressalva."""
    def has(words: list, phrases: list) -> bool:
        return any(_hits([_norm(w["w"]) for _, w in words], _tokens(str(p))) for p in phrases)

    units: list[dict] = []
    for p, r in talk:
        raw = sorted(r["words"], key=lambda w: w["start"])
        kept = [(i, w) for i, w in enumerate(raw) if any(a <= (w["start"] + w["end"]) / 2 <= b for a, b in r["ranges"])]
        sentences: list[list] = [[]]
        for i, w in kept:
            if sentences[-1] and (re.search(r"[.!?…]$", sentences[-1][-1][1]["w"]) or w["start"] - sentences[-1][-1][1]["end"] > 1.0):
                sentences.append([])
            sentences[-1].append((i, w))
        groups: list[list] = []
        for s in filter(None, sentences):
            opening = [_token(w["w"]) for _, w in s[:2]]
            said = " ".join(_token(w["w"]) for _, w in s)
            own = (opening[0] == "nao" and groups and has(s, required) and has(groups[-1], forbidden)
                   and not RESTRICTS.match(said))
            caveat = opening[0] in CAVEATS and not FAREWELL.fullmatch(said) or opening == ["a", "partir"]
            if groups and caveat and not own:
                groups[-1] += s
            else:
                groups.append(list(s))
        for g in groups:
            first, last = g[0][0], g[-1][0]
            start, end = g[0][1]["start"], g[-1][1]["end"]
            # a folga nas pontas nunca entra na palavra vizinha, que pode ser proibida
            lo = min(start, max(start - 0.09, raw[first - 1]["end"] if first else 0.0))
            hi = max(end, min(end + 0.12, raw[last + 1]["start"] if last + 1 < len(raw) else end + 0.12))
            spans = [(round(max(a, lo), 3), round(min(b, hi), 3)) for a, b in r["ranges"] if min(b, hi) - max(a, lo) > 0.05]
            units.append({"n": len(units), "src": p, "start": start, "end": end, "spans": spans,
                          "words": [w for _, w in g], "text": " ".join(w["w"] for _, w in g),
                          "seconds": sum(b - a for a, b in spans)})
    return units


def _select(talk: list, brief: dict, target: float, approach: str = "") -> dict:
    """Escolhe unidades de fala: proibido fora, obrigatório e preservado sempre dentro, resto por prioridade até o
    alvo. A ordem original é mantida."""
    if approach and approach not in APPROACHES:
        raise OmniError(f"approach deve ser um de: {', '.join(APPROACHES)}")
    units = _units(talk, brief.get("required") or [], brief.get("forbidden") or [])
    flat = [(u["n"], _norm(w["w"]), u["src"]) for u in units for w in u["words"]]
    stream = [t for _, t, _ in flat]

    def holders(phrase: str) -> list[set]:
        return [{flat[i][0] for i in hit} for hit in _hits(stream, _tokens(phrase)) if len({flat[i][2] for i in hit}) == 1]

    banned = {n for f in brief.get("forbidden") or [] for held in holders(f) for n in held}
    must: dict[int, str] = {}
    for phrase in brief.get("required") or []:
        found = holders(phrase)
        usable = [h for h in found if not h & banned]
        if not usable:
            why = "só aparece junto de um termo proibido (mesma frase ou ressalva)" if found else "não está na fala transcrita"
            raise OmniError(f"Termo obrigatório '{phrase}' {why}.")
        for n in next((h for h in usable if h <= must.keys()), usable[0]):
            must.setdefault(n, f"obrigatório: {phrase}")
    for span in brief.get("preserve") or []:
        try:
            a, b, src = float(span["start"]), float(span["end"]), str(span.get("source") or "")
        except (KeyError, TypeError, ValueError) as exc:
            raise OmniError("preserve: use [{\"source\": arquivo, \"start\": s, \"end\": s}].") from exc
        hit = [u for u in units if (not src or src in (u["src"], Path(u["src"]).name)) and u["start"] < b and u["end"] > a]
        if not hit or any(u["n"] in banned for u in hit):
            raise OmniError(f"Trecho a preservar {a:g}–{b:g} s " + ("contém termo proibido." if hit else "não tem fala."))
        for u in hit:
            must.setdefault(u["n"], "trecho preservado")

    wanted = {t for text in [brief.get("cta") or "", *(brief.get("points") or [])] for t in _tokens(str(text)) if len(t) > 3}

    def rank(u: dict) -> tuple[float, str]:
        cues = [m.group(0) for m in re.finditer(APPROACHES[approach], fold(u["text"]))] if approach else []
        shared = len(wanted & set(_tokens(u["text"])))
        score = 3 * min(len(cues), 3) + min(shared, 3) + (1 if not u["n"] else 0)
        return score, (f"marca de {approach}: {', '.join(cues)}" if cues else "cita um ponto ou a chamada do briefing" if shared
                       else "abertura da fala" if not u["n"] else "completa a duração")

    chosen = dict(must)
    used = sum(units[n]["seconds"] for n in chosen)
    for u in sorted((u for u in units if u["n"] not in banned and u["n"] not in chosen), key=lambda u: (-rank(u)[0], u["n"])):
        if not target or used + u["seconds"] <= target * 1.08:
            chosen[u["n"]] = rank(u)[1]
            used += u["seconds"]
    if not chosen:
        raise OmniError("Nenhuma frase cabe na duração pedida sem violar o briefing; aumente duration_s.")
    decisions = [f"{len(chosen)} de {len(units)} unidades de fala, em frases inteiras e na ordem original"]
    if banned:
        decisions.append(f"{len(banned)} unidade(s) excluída(s) por termo proibido")
    if target and used > target * 1.08:
        decisions.append(f"obrigatório e preservado somam {used:.1f} s, o que passa do alvo de {target:.0f} s")
    return {"units": [units[n] | {"reason": chosen[n]} for n in sorted(chosen)], "total": len(units), "seconds": used,
            "banned": len(banned), "mandatory": len(must), "decisions": decisions}


def _unit_clips(units: list[dict]) -> list[dict]:
    clips: list[dict] = []
    prev = None
    for u in units:
        for k, (a, b) in enumerate(u["spans"]):
            if k == 0 and prev == u["n"] - 1 and clips and clips[-1]["src"] == u["src"] and 0 <= a - clips[-1]["out"] < 0.02:
                clips[-1]["out"] = b
            else:
                clips.append({"src": u["src"], "in": a, "out": b})
        prev = u["n"]
    return clips


def _verify(tl: dict, talk: list, brief: dict) -> None:
    """Confere o resultado montado, não a intenção: obrigatório dentro, proibido fora."""
    words = {p: r["words"] for p, r in talk}
    said = [_norm(w["w"]) for c in tl["video"] for w in words.get(c["src"], [])
            if c["in"] <= (w["start"] + w["end"]) / 2 <= c["out"]]
    if lost := [r for r in brief.get("required") or [] if not _hits(said, _tokens(r))]:
        raise OmniError(f"A montagem perderia termo obrigatório: {', '.join(lost)}")
    for p, ws in words.items():
        for f in brief.get("forbidden") or []:
            for hit in _hits([_norm(w["w"]) for w in ws], _tokens(f)):
                if any(c["src"] == p and min(c["out"], ws[i]["end"]) - max(c["in"], ws[i]["start"]) > 0.05
                       for c in tl["video"] for i in hit):
                    raise OmniError(f"A montagem incluiria o termo proibido '{f}'.")


def _allowed(sources: list[str], brief: dict) -> tuple[list[str], list[str]]:
    """Fontes permitidas pelo briefing (materials vazio = todas as informadas)."""
    paths = [str(safe_path(s)) for s in sources]
    if not (materials := brief.get("materials")):
        return paths, []
    ok = {str(safe_path(m)) for m in materials}
    if not (kept := [p for p in paths if p in ok]):
        raise OmniError("Nenhuma das mídias está entre os materiais permitidos.")
    return kept, [Path(p).name for p in paths if p not in ok]


def propose_cuts(sources: list[str], brief: dict, language: str = "") -> dict:
    """Duas propostas com a mesma mídia (guiada por demonstração e por explicação), com intervalos e motivos.
    Nada é renderizado nem salvo; aplique uma passando proposta.apply em options de start_edit."""
    paths, _ = _allowed(sources, brief)
    talk = []
    for p in paths:
        meta = get_metadata(p)
        if meta["type"] == "video" and meta["audio_tracks"] and (r := talk_ranges(p, language=language or None))["words"]:
            talk.append((p, r))
    if not talk:
        raise OmniError("Propostas de corte precisam de fala transcrita.")
    target, out, sets = float(brief.get("duration_s") or 0), [], []
    for approach, rx in APPROACHES.items():
        s = _select(talk, brief, target, approach)
        units, at, intervals = s["units"], 0.0, []
        for u in units:
            intervals.append({"source": Path(u["src"]).name, "start": u["spans"][0][0], "end": u["spans"][-1][1],
                              "timeline_at": round(at, 2), "text": u["text"], "reason": u["reason"]})
            at += u["seconds"]
        cued = sum(bool(re.search(rx, fold(u["text"]))) for u in units)
        risks = ["a transcrição pode errar: confira a fala e a legenda antes de aprovar"]
        if len(units) < s["total"]:
            risks.append("frases omitidas podem tirar contexto das que ficaram")
        if not cued:
            risks.append(f"a fala não tem marcas claras de {approach}: o tom precisa do julgamento do cliente")
        if target and at > target * 1.08:
            risks.append(f"passa do alvo ({at:.1f} s de {target:.0f} s) para manter o obrigatório")
        out.append({"approach": approach, "duration_s": round(at, 2), "intervals": intervals, "risks": risks,
                    "reasons": [f"{cued} de {len(units)} trechos têm marcas de {approach}",
                                f"{s['mandatory']} unidade(s) obrigatória(s) ou preservada(s) dentro; {s['banned']} proibida(s) fora",
                                f"{at:.1f} s " + (f"para alvo de {target:.0f} s" if target else "sem alvo")
                                + ", frases inteiras, ressalvas juntas e ordem original"],
                    "pending": _pending(" ".join(u["text"] for u in units)), "apply": {"approach": approach}})
        sets.append({u["n"]: u["seconds"] for u in units})
    a, b = sets
    union = sum((a | b).values())
    overlap = round(sum(a[n] for n in a.keys() & b.keys()) / union, 2) if union else 1.0
    note = ("Propostas diferentes na escolha dos trechos." if overlap < 0.7 else
            "Propostas iguais ou quase iguais: a fala ou a duração não dão variedade; grave mais material ou reduza duration_s.")
    return {"proposals": out, "overlap": overlap, "materially_different": overlap < 0.7,
            "note": note + " Não há previsão de retenção ou venda; o tom é julgamento do cliente."}


# ------------------------------------------------------------------------------ montagem
def _choose_transition(options: list[str], avoid: list[str], i: int) -> str:
    usable = [o for o in options if o not in avoid] or ["cut"]
    return usable[i % len(usable)]


def _best_shots(path: str, length: float, count: int) -> list[tuple[float, float]]:
    """Janelas mais nítidas e com mais movimento útil, espalhadas pela mídia, sem cruzar cortes."""
    from .video import detect_scenes
    from .vision import measure_image
    d = detect_scenes(path)
    cands = []
    for s in d["scenes"]:
        room, a = s["end"] - s["start"], s["start"] + min(0.1, s["duration"] / 10)
        n = max(1, int(room // max(length, 0.5)))
        for k in range(min(n, 12)):
            t0 = a + k * length
            t1 = min(s["end"] - 0.05, t0 + length)
            if t1 - t0 >= min(length, 0.8) * 0.8:
                cands.append((t0, t1))
    if not cands:  # mídia sem plano contínuo do tamanho pedido: usa janelas corridas em vez de descartar a mídia
        total = get_metadata(path)["duration_s"]
        n = max(1, min(12, int(total // length)))
        cands = [(k * total / n, min(total, k * total / n + length)) for k in range(n)]
    if len(cands) > 40:
        cands = [cands[i] for i in np.linspace(0, len(cands) - 1, 40).astype(int)]
    scored = []
    for a, b in cands:
        q = measure_image(load_frame(path, (a + b) / 2, 480)[0])
        light = 1 - min(1, abs(q["brightness"] - 120) / 120)
        motion = np.mean([v for t, v in d["motion_series"] if a <= t <= b] or [0])
        scored.append((min(q["sharpness_laplacian"], 600) / 600 + light + min(1.0, motion / 3) * 0.5, a, b))
    return [(a, b) for _, a, b in sorted(sorted(scored, reverse=True)[:count], key=lambda x: x[1])]


def _montage(media: list[tuple[str, dict]], shot: float, need: int, zoom: float, mute: bool) -> list[dict]:
    """Distribui os planos entre as mídias e as intercala; o que falta numa é compensado pelas outras."""
    pools: list[list[dict]] = []
    for p, meta in media:
        if meta["type"] == "image":
            pools.append([{"src": p, "duration": max(shot, 2.0), "zoom": [1.0, 1 + max(zoom, 0.05)]}])
        else:
            pools.append([{"src": p, "in": a, "out": b, "mute": mute} for a, b in _best_shots(p, shot, need)])
    take = [0] * len(pools)
    while sum(take) < need and any(t < len(q) for t, q in zip(take, pools)):
        for i, q in enumerate(pools):
            if take[i] < len(q) and sum(take) < need:
                take[i] += 1
    queues = []
    for n, q in zip(take, pools):  # espalha a escolha pela mídia, em ordem de tempo
        queues.append([q[round(i * (len(q) - 1) / max(1, n - 1))] for i in range(n)] if n < len(q) else list(q))
    clips: list[dict] = []
    while any(queues):  # quem tem mais planos sobrando entra primeiro, sem repetir a mídia anterior se der
        order = sorted((q for q in queues if q), key=lambda q: -len(q))
        q = next((q for q in order if not clips or q[0]["src"] != clips[-1]["src"]), order[0])
        clips.append(q.pop(0))
    for i, c in enumerate(clips):
        joined = i and c["src"] == clips[i - 1]["src"] and "in" in c and abs(c["in"] - clips[i - 1]["out"]) < 0.25
        if joined and "zoom" not in clips[i - 1]:  # trecho contínuo: sem reenquadrar, o corte não existiria
            c["zoom"] = [1 + max(zoom, 0.12)] * 2
        elif zoom > 0 and i % 3 == 1 and "zoom" not in c:
            c["zoom"] = [1.0, 1 + zoom]
    return clips


def caption_preferences(profile: dict) -> dict:
    """Preferências de legenda no formato das opções de `captions`."""
    names = ("style", "density", "size", "font", "color", "accent", "position")
    return {n: v for n in names if (v := pref(profile, f"caption.{n}")) is not None}


def generate_timeline(sources: list[str], brief: dict | None = None, style: dict | None = None, music: str = "",
                      project: str = "", domain: str = "", options: dict | None = None) -> dict:
    """Primeira montagem completa: melhores trechos, cortes, enquadramento, zoom, transições, legendas, música e
    cor, conforme briefing, estilo e preferências. options (pedido atual, vence a preferência): pacing, zoom,
    transitions, captions (false desliga; objeto troca style, density, size...), max_pause, seed, approach
    (demonstração|explicação). Com required/forbidden/preserve no briefing, o corte é por frase inteira."""
    if not sources:
        raise OmniError("Informe ao menos uma mídia.")
    profile, st, opt = get_profile(project, domain), style or {}, options or {}
    brief = brief or {"format": "reels", "duration_s": 0}
    w, h = FORMATS[brief.get("format", "reels")]
    target = float(brief.get("duration_s") or 0)
    decisions: list[str] = []

    pacing = opt.get("pacing") or pref(profile, "pacing")
    shot = SHOT_LENGTH[pacing] if pacing else st.get("pacing", {}).get("shot_median_s") or SHOT_LENGTH["medium"]
    decisions.append(f"plano típico de {shot:.1f} s ({'preferência' if pacing else 'estilo' if st.get('pacing') else 'padrão'})")
    avoid = [t for t in pref(profile, "transition.avoid", []) if t not in (opt.get("transitions") or [])]
    trans = opt.get("transitions") or pref(profile, "transition.prefer") or st.get("transitions", {}).get("types") or ["cut", "cut", "dissolve"]
    share = st.get("transitions", {}).get("ratio", 0.25 if len(set(trans)) > 1 else 0.0)
    if opt.get("transitions") or pref(profile, "transition.prefer"):
        share = max(share, 0.3)
    if hit := [t for t in trans if t in avoid]:
        decisions.append(f"transições evitadas por preferência: {', '.join(hit)}")
    zoom = float(opt.get("zoom", pref(profile, "zoom.amount", st.get("zoom", {}).get("amount", 0.08))))

    info = []
    allowed, left_out = _allowed(sources, brief)
    if left_out:
        decisions.append(f"fora dos materiais permitidos: {', '.join(left_out)}")
    if music and brief.get("materials") and str(safe_path(music)) not in {str(safe_path(x)) for x in brief["materials"]}:
        raise OmniError("A música não está entre os materiais permitidos.")
    guided = bool(opt.get("approach") or any(brief.get(k) for k in ("required", "forbidden", "preserve")))
    for p in allowed:
        meta = get_metadata(p)
        if meta["type"] not in ("video", "image"):
            raise OmniError(f"{Path(p).name}: use vídeo ou imagem em sources; música vai em `music`.")
        info.append((p, meta))
    talk, broll = [], []
    for i, (p, meta) in enumerate(info):
        report(0.05 + 0.4 * i / len(info), f"analisando {Path(p).name}")
        r = None
        if meta["type"] == "video" and meta["audio_tracks"]:
            try:
                r = talk_ranges(p, float(opt.get("max_pause", 0.45)))
            except OmniError:
                r = None
        # com restrições, toda fala conta: é nela que se confere o obrigatório e o proibido
        if r and (r["words"] if guided else r["kept_s"] > max(2.0, meta["duration_s"] * 0.25)):
            talk.append((p, r))
        else:
            broll.append((p, meta))

    clips: list[dict] = []
    if guided and not talk and (brief.get("required") or brief.get("preserve")):
        raise OmniError("Sem transcrição não há como garantir o conteúdo obrigatório.")
    if talk:
        for p, r in talk:
            for a, b in r["ranges"]:
                clips.append({"src": p, "in": a, "out": b})
        if guided:
            picked = _select(talk, brief, target, opt.get("approach", ""))
            clips = _unit_clips(picked["units"])
            decisions += picked["decisions"]
        elif target and sum(c["out"] - c["in"] for c in clips) > target * 1.08:
            clips = _fit_speech(clips, talk, target)
            decisions.append(f"fala reduzida ao alvo de {target:.0f} s, em fim de frase")
        cut = []  # quebra trechos longos em pontos de palavra para manter o ritmo
        for c in clips:
            words = next(r["words"] for p, r in talk if p == c["src"])
            cut += _split_on_words(c, words, max(2.0, shot * 1.6))
        clips = cut
        for i, c in enumerate(clips):
            if i % 2 and zoom > 0:
                c["zoom"] = [1 + zoom, 1 + zoom]
            elif zoom > 0 and c["out"] - c["in"] > 2.5:
                c["zoom"] = [1.0, 1 + zoom / 2]
        decisions.append(f"{len(talk)} mídia(s) com fala: pausas e repetições removidas, zoom alternado de {zoom:.0%}")
    else:
        goal = target or min(30.0, sum(m.get("duration_s", 3) for _, m in broll))
        need = max(1, round(goal / shot))
        clips = _montage(broll, shot, need, zoom, bool(music or brief.get("forbidden")))
        if len({c["src"] for c in clips}) < len(broll):
            decisions.append(f"{len(broll) - len({c['src'] for c in clips})} mídia(s) sem espaço na duração pedida")
        decisions.append(f"montagem de {len(clips)} planos escolhidos por nitidez, luz e movimento")
    if not clips:
        raise OmniError("Nenhum trecho aproveitável nas mídias.")
    every = max(1, round(1 / share)) if share > 0 else 0
    kinds = [t for t in trans if t != "cut"]
    for i, c in enumerate(clips):
        if i and every and kinds and i % every == 0 and (not talk or clips[i - 1]["src"] != c["src"]):
            k = _choose_transition(kinds, avoid, i // every)
            if k != "cut":
                c["transition"] = {"type": k, "duration": 0.35}

    lut = {k: v for k, v in {"preset": pref(profile, "color.look") or st.get("color", {}).get("look"),
                             "lut": st.get("color", {}).get("lut")}.items() if v}
    lut_p = lut.get("preset")
    tl: dict = {"name": brief.get("title") or "montagem", "width": w, "height": h, "fps": 30, "video": clips, "look": lut,
                "mix": {"target_lufs": -14, "bass_db": float(pref(profile, "bass.gain_db", 0))},
                "meta": {"style": st.get("name"), "seed": opt.get("seed", 1)}}
    tl = validate(tl)
    report(0.6, "enquadramento")
    tl = auto_reframe(tl, brief.get("format", "reels"))["timeline"]
    if talk and opt.get("captions", True):
        words = [x for p, r in talk for x in _map_words(tl, p, r["words"])]
        cap = dict(st.get("captions") or {}) | caption_preferences(profile)
        if isinstance(opt.get("captions"), dict):
            cap |= opt["captions"]
        tl["captions"] = {"style": cap, "words": words}
        if not words:
            decisions.append("sem legendas: a transcrição não encontrou palavras")
    if talk and broll:  # imagens de apoio cobrem emendas da fala
        lay = layout(tl)
        spots = [pos["start"] / 30 for pos in lay[1:]][:: max(1, (len(lay) - 1) // max(1, len(broll)))]
        for (p, meta), at in zip(broll, spots):
            d = min(shot, meta.get("duration_s", shot) or shot)
            tl["overlays"].append({"src": p, "at": at, "rect": [0, 0, 1, 1], "fade": 0.12,
                                   **({"duration": d} if meta["type"] == "image" else {"in": 0, "out": d})})
        decisions.append(f"{min(len(broll), len(spots))} imagem(ns) de apoio sobre emendas")
    tl = validate(tl)
    if music:
        gain = -6 + float(pref(profile, "music.gain_db", 0))
        try:
            if brief.get("forbidden") and talk:  # acertar na batida estende cortes, até sobre o que foi excluído
                raise OmniError("sem ajuste")
            r = synchronize_music(tl, music, every=1 if shot < 2 else 2, gain_db=gain)
            tl = r["timeline"]
            decisions.append(f"cortes na batida: {r['on_beat_after']}/{r['cuts']} ({r['bpm']} BPM)")
        except OmniError:
            p = str(safe_path(music))
            tl["audio"].append({"src": p, "role": "music", "gain_db": gain, "fade_out": 1.0,
                                "loop": get_metadata(p)["duration_s"] < duration(tl)})
            decisions.append("cortes não sincronizados com a música (sem pulso claro ou há termo proibido)")
    if lut_p:
        decisions.append(f"cor: {lut_p}")
    tl = validate(tl)
    if guided:
        _verify(tl, talk, brief)
    report(1.0, "montagem pronta")
    return {"timeline": tl, "summary": summary(tl), "decisions": decisions,
            "preferences_used": {k: v["value"] for k, v in profile["preferences"].items()}}


def _split_on_words(c: dict, words: list[dict], limit: float) -> list[dict]:
    out, a = [], c["in"]
    inside = [w for w in words if w["start"] >= c["in"] and w["end"] <= c["out"]]
    while c["out"] - a > limit * 1.4:
        cands = [(x["end"] + y["start"]) / 2 for x, y in zip(inside, inside[1:])
                 if a + limit * 0.6 < x["end"] < a + limit * 1.4 and not _bound(x["w"], y["w"])]
        if not cands:
            break
        t = min(cands, key=lambda v: abs(v - a - limit))
        if c["out"] - t < 0.8:
            break
        out.append(c | {"in": round(a, 3), "out": round(t, 3)})
        a = t
    return out + [c | {"in": round(a, 3)}]


def _bound(left: str, right: str) -> bool:
    """Par que não se separa: negação ou condição e o que ela rege, número e unidade."""
    a, b = _token(left), _token(right)
    if re.search(r"[.!?…]$", left):
        return False
    return a in NEGATIONS | CONDITIONS | NUMBERS | {"r$"} or any(c.isdigit() for c in a) or b in UNITS


def _fit_speech(clips: list[dict], talk: list, target: float) -> list[dict]:
    """Mantém a ordem e para no último fim de frase que cabe no alvo, sem separar a frase da ressalva seguinte."""
    words = {p: r["words"] for p, r in talk}
    used, sentence, word = 0.0, None, None
    for i, c in enumerate(clips):
        ws = words[c["src"]]
        for j, w in enumerate(ws):
            if not c["in"] <= (w["start"] + w["end"]) / 2 <= c["out"]:
                continue
            after = ws[j + 1] if j + 1 < len(ws) else None
            out = min(c["out"], w["end"] + 0.12, max(w["end"], after["start"]) if after else c["out"])
            if used + w["end"] - c["in"] > target:
                continue
            word = (i, out)
            if re.search(r"[.!?…]$", w["w"]) and used + w["end"] - c["in"] > 0.5 \
                    and not (after and _token(after["w"]) in CAVEATS):
                sentence = (i, out)
        used += c["out"] - c["in"]
    if stop := sentence or word:  # sem frase que caiba, para no fim de uma palavra inteira
        return clips[: stop[0]] + [clips[stop[0]] | {"out": stop[1]}]
    return [clips[0] | {"out": clips[0]["in"] + target}]


# ------------------------------------------------------------------------------ variações
VARIATIONS = {"conservadora": {"pacing": "slow", "zoom": 0.03, "transitions": ["cut", "dissolve"], "look": "natural"},
              "equilibrada": {"pacing": "medium", "zoom": 0.08, "transitions": ["cut", "dissolve", "slide"], "look": ""},
              "experimental": {"pacing": "fast", "zoom": 0.16, "transitions": ["whip", "zoom", "push", "flash"], "look": "contrastado"}}


def create_variations(project: str, names: list[str] | None = None, custom: dict | None = None, music: str = "") -> dict:
    """Gera versões alternativas da montagem do projeto (cada uma vira uma versão salva da timeline)."""
    m = projects.manifest(project)
    sources = [s["path"] for s in m["sources"] if get_metadata(s["path"])["type"] in ("video", "image")]
    music = music or next((s["path"] for s in m["sources"] if get_metadata(s["path"])["type"] == "audio"), "")
    d = projects.folder(project)
    brief = projects._read(d / "brief.json") if (d / "brief.json").is_file() else None
    table = VARIATIONS | ({"personalizada": custom} if custom else {})
    names = names or list(table)
    if bad := [n for n in names if n not in table]:
        raise OmniError(f"Variações desconhecidas: {', '.join(bad)}. Opções: {', '.join(table)}")
    out, prints = [], {}
    for n in names:
        o = dict(table[n])
        look = o.pop("look", "")
        if n != "personalizada":  # os presets não são pedido do usuário: o que ele evita continua fora
            avoid = pref(get_profile(project, m.get("domain", "")), "transition.avoid", [])
            o["transitions"] = [t for t in o["transitions"] if t not in avoid] or ["cut"]
        r = generate_timeline(sources, brief, None, music, project, m.get("domain", ""), o)
        tl = r["timeline"]
        if look:
            tl["look"] = {"preset": look}
        key = digest([tl["video"], tl["look"]])
        v = projects.save_timeline(project, tl, f"variação {n}")
        out.append({"variation": n, "version": v["version"], **summary(tl), "decisions": r["decisions"],
                    "same_as": prints.get(key)})
        prints.setdefault(key, n)
    return {"project": project, "variations": out}


def repurpose(path: str, count: int = 3, target_s: float = 30, format: str = "reels", style: dict | None = None,
              domain: str = "", language: str = "", name: str = "") -> dict:
    """Vídeo longo → cortes curtos, cada um num projeto editável próprio com legenda, título e enquadramento."""
    from .social import suggest_clips, suggest_thumbnail
    p = str(safe_path(path))
    clips = suggest_clips(p, target_s, count)["clips"]
    if not clips:
        raise OmniError("Nenhum corte viável encontrado.")
    talk, out = talk_ranges(p, language=language or None), []
    base = name or Path(p).stem
    for i, c in enumerate(clips):
        ranges = [[max(a, c["start"] - 0.1), min(b, c["end"] + 0.15)] for a, b in talk["ranges"] if b > c["start"] and a < c["end"]]
        ranges = [r for r in ranges if r[1] - r[0] > 0.25] or [[c["start"], c["end"]]]
        tl = {"name": f"{base} corte {i + 1}", "width": FORMATS[format][0], "height": FORMATS[format][1], "fps": 30,
              "video": [{"src": p, "in": a, "out": b, **({"zoom": [1.08, 1.08]} if k % 2 else {})} for k, (a, b) in enumerate(ranges)]}
        tl = auto_reframe(tl, format)["timeline"]
        cap = ((style or {}).get("captions") or {}) | caption_preferences(get_profile("", domain))
        tl["captions"] = {"style": cap, "words": _map_words(tl, p, talk["words"])}
        tl = validate(tl)
        if style:
            from .styles import apply_style
            tl = apply_style(tl, style, domain=domain)["timeline"]
        pid = projects.create_numbered(f"{base} corte {i + 1} {digest([p, c, format])[:4]}", domain, [p])["project"]
        v = projects.save_timeline(pid, tl, f"corte {c['start']}–{c['end']} s")
        first = " ".join(w["w"] for w in tl["captions"]["words"])[:300]
        out.append({"project": pid, "version": v["version"], "from": c["start"], "to": c["end"], "score": c["score"],
                    "duration_s": summary(tl)["duration_s"], "title_ideas": _titles(first), "transcript": first})
        report((i + 1) / len(clips), f"corte {i + 1}")
    thumb = suggest_thumbnail(p, 3)["candidates"]
    return {"cuts": out, "thumbnail_frames": thumb, "note": "Títulos vêm da própria fala; reescreva se quiser. Nada é publicado."}


def _titles(text: str) -> list[str]:
    parts = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", text) if len(s.split()) >= 3]
    parts.sort(key=lambda s: (-bool(re.search(r"\?|\d", s)), len(s)))
    return [s[:70] for s in parts[:3]]
