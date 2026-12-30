"""Legendas dinâmicas: agrupamento, estilos (karaokê, destaque, pop) e SRT/VTT/ASS/JSON/SVG."""

from __future__ import annotations

import json
import math
import re
import shutil
import subprocess
from html import escape
from pathlib import Path

from .ass_fit import line_width
from .brl import protect_prices
from .core import SUB_EXT, OmniError, safe_path

STYLES = ("clean", "karaoke", "highlight", "pop", "box")
FORMATS = ("srt", "vtt", "ass", "json", "svg")
DEFAULT = {"style": "highlight", "font": "Roboto", "size": 1.0, "color": "#FFFFFF", "accent": "#FFD400",
           "outline": "#000000", "position": 0.70, "density": "normal", "uppercase": False, "bold": True,
           "fade_ms": 80}
DENSITY = {"low": (14, 1), "normal": (18, 2), "high": (24, 2)}  # caracteres por linha (9:16), linhas
CONNECT = {"r$", "o", "a", "os", "as", "um", "uma", "de", "da", "do", "das", "dos", "em", "no", "na", "nos", "nas", "e",
           "ou", "que", "com", "por", "para", "pra", "se", "ao", "à", "seu", "sua", "meu", "minha", "não", "the", "of", "to"}


def style_of(style: dict | None) -> dict:
    s = DEFAULT | {k: v for k, v in (style or {}).items() if v is not None}
    if extra := set(s) - set(DEFAULT):
        raise OmniError(f"Opções de legenda desconhecidas: {', '.join(sorted(extra))}. Use: {', '.join(DEFAULT)}")
    if s["style"] not in STYLES:
        raise OmniError(f"style deve ser um de: {', '.join(STYLES)}")
    if s["density"] not in DENSITY:
        raise OmniError(f"density deve ser um de: {', '.join(DENSITY)}")
    for k in ("color", "accent", "outline"):
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(s[k])):
            raise OmniError(f"{k} deve ser #RRGGBB.")
    s["size"] = min(3.0, max(0.4, float(s["size"])))
    s["position"] = min(0.95, max(0.05, float(s["position"])))
    s["font"] = re.sub(r"[,\n\\{}]", "", str(s["font"]))[:60]
    return s


def available_fonts(filter_text: str = "") -> list[str]:
    r = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=30)
    names = {line.split(",")[0].strip() for line in r.stdout.splitlines()}
    return sorted(n for n in names if filter_text.lower() in n.lower())


def group(words: list[dict], aspect: float = 9 / 16, density: str = "normal", max_gap: float = 0.6,
          max_s: float = 4.0) -> list[dict]:
    """Junta palavras em blocos por pontuação, pausa e tamanho, sem deixar artigo solto no fim."""
    per_line, lines = DENSITY[density]
    if aspect > 1:
        per_line = int(per_line * 2.1)
    limit = per_line * lines
    blocks, cur = [], []

    def flush():
        nonlocal cur
        if cur:
            blocks.append(cur)
            cur = []

    for w in words:
        text = " ".join(x["w"] for x in cur + [w])
        if cur and (w["start"] - cur[-1]["end"] > max_gap or w["end"] - cur[0]["start"] > max_s):
            flush()
        elif cur and len(text) > limit:
            hold = []
            while len(cur) > 1 and cur[-1]["w"].lower() in CONNECT:  # leva "de", "a"... para o próximo bloco
                hold.insert(0, cur.pop())
            flush()
            cur = hold
        cur.append(w)
        if re.search(r"[.!?…]$", w["w"]) or (re.search(r"[,;:]$", w["w"]) and len(cur) >= 3):
            flush()
    flush()
    out = []
    for i, b in enumerate(blocks):
        end = b[-1]["end"]
        nxt = blocks[i + 1][0]["start"] if i + 1 < len(blocks) else end + 0.5
        end = min(max(end, b[0]["start"] + 0.7), nxt) if nxt > b[0]["start"] else end  # tempo mínimo de leitura
        if 0 < nxt - end < 0.25:
            end = nxt  # evita piscar entre blocos próximos
        out.append({"start": b[0]["start"], "end": round(end, 3), "words": b, "text": " ".join(x["w"] for x in b),
                    "lines": _break(b, per_line, lines)})
    return out


CURRENCY = ("$", "€", "£")


def _break(b: list[dict], per_line: int, lines: int) -> list[int]:
    """Índices das palavras que iniciam uma nova linha (quebra equilibrada)."""
    total = len(" ".join(x["w"] for x in b))
    if lines == 1 or total <= per_line or len(b) < 2:
        return []
    best, run = (10**9, 1), 0
    for i in range(1, len(b)):
        run += len(b[i - 1]["w"]) + 1
        penalty = abs(total / 2 - run) + (8 if b[i - 1]["w"].lower() in CONNECT else 0)
        penalty += 10**6 if b[i - 1]["w"].endswith(CURRENCY) else 0  # "R$" nunca fica sem o valor
        best = min(best, (penalty, i))
    return [best[1]]


# --------------------------------------------------------------------------------------- ASS
def _ass_color(hex_: str, alpha: int = 0) -> str:
    r, g, b = hex_[1:3], hex_[3:5], hex_[5:7]
    return f"&H{alpha:02X}{b}{g}{r}".upper()


def _ass_time(t: float) -> str:
    cs = max(0, round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _ass_text(text: str) -> str:
    return text.replace("\\", "＼").replace("{", "(").replace("}", ")").replace("\n", r"\N")


def to_ass(words: list[dict], width: int, height: int, style: dict | None = None,
           titles: list[dict] | None = None) -> str:
    s = style_of(style)
    size = round(min(width, height) * 0.074 * s["size"])
    outline, box = max(2, round(size * 0.075)), s["style"] == "box"
    x, y = width // 2, round(height * s["position"])
    margin = round(width * 0.08)
    fmt = lambda name, fs, color, second, border: (
        f"Style: {name},{s['font']},{fs},{_ass_color(color)},{_ass_color(second)},{_ass_color(s['outline'])},"
        f"{_ass_color(s['outline'], 0x50)},{-1 if s['bold'] else 0},0,0,0,100,100,0,0,{border},{outline if border == 1 else round(size * .28)},"
        f"{max(1, outline // 3) if border == 1 else 0},5,{margin},{margin},0,1")
    head = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {width}", f"PlayResY: {height}", "WrapStyle: 2",
            "ScaledBorderAndShadow: yes", "YCbCr Matrix: TV.709", "", "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding",
            fmt("Legenda", size, s["accent"] if s["style"] == "karaoke" else s["color"], s["color"], 3 if box else 1),
            fmt("Titulo", round(size * 1.25), s["color"], s["color"], 1), "", "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
    ev = lambda layer, a, b, name, text: head.append(
        f"Dialogue: {layer},{_ass_time(a)},{_ass_time(b)},{name},,0,0,0,,{text}")
    word = lambda w: _ass_text(w["w"].upper() if s["uppercase"] else w["w"])
    base, accent = _ass_color(s["color"])[:2] + _ass_color(s["color"])[4:] + "&", ""
    accent = _ass_color(s["accent"])[:2] + _ass_color(s["accent"])[4:] + "&"
    for b in group(words, width / height, s["density"]):
        edges = [0, *b["lines"], len(b["words"])]
        rows = [" ".join(word(w) for w in b["words"][i:j]) for i, j in zip(edges, edges[1:])]
        pad = round(size * .28) if box else outline
        span = line_width(rows, s["font"], s["bold"], 1.18 if s["style"] == "pop" else 1.0)
        fit = max(1, min(size, int((width - 2 * (margin + pad)) / span)))
        pos = rf"{{\an5\pos({x},{y})\fs{fit}\fad({s['fade_ms']},{s['fade_ms'] // 2})}}"
        nopop = rf"{{\an5\pos({x},{y})\fs{fit}}}"
        ws = b["words"]

        def joined(render) -> str:
            text = ""
            for i, w in enumerate(ws):
                text += (r"\N" if i in b["lines"] else " " if i else "") + render(i, w)
            return text

        if s["style"] in ("clean", "box"):
            ev(0, b["start"], b["end"], "Legenda", pos + joined(lambda i, w: word(w)))
        elif s["style"] == "karaoke":
            def kara(i, w):
                stop = ws[i + 1]["start"] if i + 1 < len(ws) else b["end"]
                return rf"{{\kf{max(1, round((stop - w['start']) * 100))}}}" + word(w)
            ev(0, b["start"], b["end"], "Legenda", pos + joined(kara))
        else:  # um evento por palavra ativa
            for i, w in enumerate(ws):
                a = b["start"] if i == 0 else w["start"]
                z = ws[i + 1]["start"] if i + 1 < len(ws) else b["end"]
                if z - a < 0.01:
                    continue
                if s["style"] == "highlight":
                    text = joined(lambda j, v: rf"{{\c{accent}}}{word(v)}{{\c{base}}}" if j == i else word(v))
                else:  # pop: as palavras entram uma a uma, a atual com salto de escala
                    text = joined(lambda j, v: rf"{{\alpha&HFF&}}{word(v)}{{\alpha&H00&}}" if j > i else
                                  rf"{{\c{accent}\fscx118\fscy118\t(0,110,\fscx100\fscy100)}}{word(v)}{{\c{base}\fscx100\fscy100}}"
                                  if j == i else word(v))
                ev(0, a, z, "Legenda", nopop + text)
    for t in titles or []:
        o = t.get("style", {})
        fs = round(size * 1.25 * float(o.get("size", 1)))
        ty = round(height * float(o.get("y", 0.22)))
        tx = round(width * float(o.get("x", 0.5)))
        color = o.get("color", s["color"])
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", str(color)):
            raise OmniError("Cor de título deve ser #RRGGBB.")
        value = t["text"].upper() if o.get("uppercase") else t["text"]
        lines = _wrap(protect_prices(value), max(6, int((width - 2 * margin) / (max(fs, 1) * 0.56))))
        scale = 1.04 if o.get("animation") == "pop" else 1.0
        room = width - 2 * (margin + outline)
        span = line_width(lines, s["font"], s["bold"], scale)
        fs = max(1, min(fs, int(room / span)))
        inset = margin + outline + math.ceil(span * fs / 2)
        tx = min(width - inset, max(inset, tx))
        anim = {"rise": rf"\move({tx},{ty + fs},{tx},{ty},0,280)", "none": rf"\pos({tx},{ty})",
                "pop": rf"\pos({tx},{ty})\fscx70\fscy70\t(0,180,\fscx104\fscy104)\t(180,260,\fscx100\fscy100)"}.get(
                    o.get("animation", "rise"), rf"\pos({tx},{ty})")
        c = _ass_color(color)
        ev(1, t["at"], t["at"] + t["duration"], "Titulo",
           rf"{{\an5{anim}\fs{fs}\c{c[:2] + c[4:]}&\fad(180,150)}}" + r"\N".join(map(_ass_text, lines)))
    return "\n".join(head) + "\n"


def _wrap(text: str, width: int) -> list[str]:
    import textwrap
    text = protect_prices(re.sub(r"(\$|€|£) +(?=\d)", "\\1\xa0", text))  # moeda e valor não se separam
    return [x for part in text.split("\n")  # o NBSP fica: o libass também não quebra ali
            for x in (textwrap.wrap(part, width, break_long_words=False, break_on_hyphens=False) or [""])]


# ----------------------------------------------------------------------------- outros formatos
def render(words: list[dict], fmt: str, width: int = 1080, height: int = 1920, style: dict | None = None,
           titles: list[dict] | None = None) -> str:
    if fmt not in FORMATS:
        raise OmniError(f"Formato deve ser um de: {', '.join(FORMATS)}")
    if fmt == "ass":
        return to_ass(words, width, height, style, titles)
    s = style_of(style)
    blocks = group(words, width / height, s["density"])
    if fmt == "json":
        return json.dumps({"format": "omnivision.captions", "version": 1, "style": s, "blocks": [
            {k: b[k] for k in ("start", "end", "text", "words")} for b in blocks]}, ensure_ascii=False, indent=1)

    def text(b):
        return "".join(("\n" if i in b["lines"] else " " if i else "") + w["w"] for i, w in enumerate(b["words"]))

    if fmt == "svg":
        size = round(min(width, height) * 0.074 * s["size"])
        body = []
        for i, b in enumerate(blocks):
            rows = "".join(f'<tspan x="50%" dy="{0 if k == 0 else 1.2}em">{escape(line)}</tspan>'
                           for k, line in enumerate(text(b).split("\n")))
            body.append(f'<text id="b{i}" x="50%" y="{s["position"] * 100:.1f}%" visibility="hidden">{rows}'
                        f'<set attributeName="visibility" to="visible" begin="{b["start"]:.3f}s" '
                        f'dur="{b["end"] - b["start"]:.3f}s"/></text>')
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" font-family="{escape(s["font"])}" '
                f'font-size="{size}" font-weight="{700 if s["bold"] else 400}" fill="{s["color"]}" '
                f'stroke="{s["outline"]}" stroke-width="{size * .08:.1f}" paint-order="stroke" text-anchor="middle">\n'
                + "\n".join(body) + "\n</svg>\n")
    from .transcribe import _stamp
    sep = "," if fmt == "srt" else "."
    cues = [(f"{i}\n" if fmt == "srt" else "") + f"{_stamp(b['start'], sep)} --> {_stamp(b['end'], sep)}\n"
            f"{text(b).replace('-->', '→')}\n" for i, b in enumerate(blocks, 1)]
    return ("WEBVTT\n\n" if fmt == "vtt" else "") + "\n".join(cues)


def words_from(path: str, language: str | None = None) -> list[dict]:
    """Palavras com tempo: de uma legenda pronta (tempo dividido por palavra) ou da transcrição."""
    p = safe_path(path)
    if p.suffix.lower() in SUB_EXT:
        from .analyze import read_captions
        out = []
        for c in read_captions(str(p)):
            ws = c["text"].split()
            total, t = sum(len(w) + 1 for w in ws), c["start"]
            for w in ws:
                d = (c["end"] - c["start"]) * (len(w) + 1) / total
                out.append({"w": w, "start": round(t, 3), "end": round(t + d, 3)})
                t += d
        return out
    from .transcribe import transcribe
    return [{"w": w["w"], "start": w["start"], "end": w["end"]}
            for s in transcribe(str(p), language)["segments"] for w in s["words"]]


def generate(path: str, fmt: str = "ass", style: dict | None = None, language: str | None = None,
             corrections: dict[str, str] | None = None) -> dict:
    """Legenda dinâmica de um vídeo/áudio ou de uma legenda existente. style: clean|karaoke|highlight|pop|box."""
    from .audio import export_dir
    from .media import get_metadata
    p = safe_path(path)
    words = apply_corrections(words_from(str(p), language), corrections)
    if not words:
        raise OmniError("Nenhuma fala encontrada para legendar.")
    v = {} if p.suffix.lower() in SUB_EXT else get_metadata(str(p)).get("video") or {}
    out = export_dir(p) / f"legenda_{style_of(style)['style']}.{fmt}"
    out.write_text(render(words, fmt, v.get("width", 1080), v.get("height", 1920), style), encoding="utf-8")
    return {"path": str(out), "format": fmt, "words": len(words), "spelling": check_spelling(words)["suspects"][:15],
            "note": "Revise os nomes próprios; correções entram por `corrections` ({errado: certo})."}


# --------------------------------------------------------------------------------- ortografia
def apply_corrections(words: list[dict], corrections: dict[str, str] | None) -> list[dict]:
    """Troca apenas as palavras indicadas, mantendo tempo, pontuação e caixa inicial."""
    if not corrections:
        return words
    table = {k.lower(): v for k, v in corrections.items()}
    out = []
    for w in words:
        m = re.fullmatch(r"(\W*)(.*?)(\W*)", w["w"], re.S)
        new = table.get(m.group(2).lower())
        if new is not None:
            if m.group(2)[:1].isupper():
                new = new[:1].upper() + new[1:]
            w = w | {"w": m.group(1) + new + m.group(3)}
        out.append(w)
    return out


def _dictionary() -> tuple[str, str] | None:
    """(argumento -d do hunspell, descrição) do primeiro dicionário pt_BR encontrado."""
    flatpak = sorted(Path("/var/lib/flatpak/runtime").glob("org.freedesktop.Platform/x86_64/*/*/files/share/hunspell"))
    for d in (Path("/usr/share/hunspell"), Path("/usr/share/myspell/dicts"), *flatpak):
        if (d / "pt_BR.dic").is_file() and (d / "pt_BR.aff").is_file():
            return str(d / "pt_BR"), str(d)
    return None


def check_spelling(words: list[dict]) -> dict:
    """Sugere correções em pt-BR sem alterar o texto: quem decide é o usuário ou o cliente de IA."""
    found = _dictionary()
    if not shutil.which("hunspell") or not found:
        return {"available": False, "suspects": [], "note": "Dicionário pt_BR do hunspell não encontrado."}
    unique = {re.sub(r"^\W+|\W+$", "", w["w"]): w["start"] for w in reversed(words)}
    unique = {k: v for k, v in unique.items() if len(k) > 2 and k.isalpha()}
    if not unique:
        return {"available": True, "suspects": []}
    r = subprocess.run(["hunspell", "-d", found[0], "-i", "UTF-8", "-a"], input="\n".join("^" + u for u in unique),
                       capture_output=True, text=True, timeout=60)
    out = []
    for line in r.stdout.splitlines():
        if m := re.match(r"[&#] (\S+) \d+(?: \d+)?:? ?(.*)", line):
            out.append({"word": m.group(1), "t": unique.get(m.group(1)), "suggestions": m.group(2).split(", ")[:4] if m.group(2) else []})
    return {"available": True, "suspects": sorted(out, key=lambda x: x["t"] or 0)}
