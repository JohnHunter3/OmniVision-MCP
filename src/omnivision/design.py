"""Design gráfico: peças em SVG editável (camadas do Inkscape), render em PNG e validação medida no resultado."""

from __future__ import annotations

import base64
import colorsys
import copy
import functools
import io
import math
import os
import re
import shutil
import tempfile
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

import numpy as np
from PIL import Image, ImageColor, ImageFont, ImageOps

from . import host, projects
from .captions import available_fonts
from .core import IMAGE_EXT, OmniError, config, heavy_slot, run, safe_output, safe_path, tool
from .typography import SAFE, contrast_ratio

KINDS = {"thumbnail": (1280, 720), "youtube_cover": (2560, 1440), "story": (1080, 1920), "post": (1080, 1350),
         "square": (1080, 1080), "carousel": (1080, 1350), "banner": (1920, 600), "infographic": (1080, 1350),
         "lower_third": (1920, 1080), "logo": (1600, 1800), "identity": (1600, 2300)}
LAYOUTS = {"carousel": ("left", "centered", "band"), "infographic": ("bars", "columns"),
           "lower_third": ("bar", "pill", "line"), "logo": ("sheet",), "identity": ("sheet",)}
IMAGE_LAYOUTS = ("split", "overlay", "bottom", "centered")
TITLE_SIZE = {"thumbnail": .185, "youtube_cover": .12, "story": .125, "post": .112, "square": .11, "banner": .19}
NS = {"svg": "http://www.w3.org/2000/svg", "inkscape": "http://www.inkscape.org/namespaces/inkscape",
      "xlink": "http://www.w3.org/1999/xlink"}
DEFAULT_BASE = "#3B5BDB"
LAYER_ORDER = ("Fundo", "Arte", "Imagem", "Véu", "Sombra", "Painel", "Quadros", "Gráfico", "Formas", "Marca", "Textos")


# ------------------------------------------------------------------------------------ cores
def _rgb(color: str) -> tuple[int, int, int]:
    try:
        return ImageColor.getrgb(str(color).strip())[:3]
    except ValueError as exc:
        raise OmniError(f"Cor inválida: {color!r}. Use #RRGGBB.") from exc


def _hex(rgb) -> str:
    return "#{:02X}{:02X}{:02X}".format(*(int(min(255, max(0, round(v)))) for v in rgb))


def _ratio(a: str, b: str) -> float:
    return contrast_ratio(_rgb(a)[::-1], _rgb(b)[::-1])


def _mix(a: str, b: str, t: float) -> str:
    return _hex(np.array(_rgb(a)) * (1 - t) + np.array(_rgb(b)) * t)


def _readable(color: str, bg: str, minimum: float = 4.5) -> str:
    """Mantém o matiz e clareia/escurece até atingir o contraste pedido."""
    if _ratio(color, bg) >= minimum:
        return _hex(_rgb(color))
    ends = sorted(("#FFFFFF", "#0B0B0F"), key=lambda e: -_ratio(e, bg))
    for step in range(1, 21):
        c = _mix(color, ends[0], step / 20)
        if _ratio(c, bg) >= minimum:
            return c
    return ends[0]


def _hls(h: float, light: float, s: float) -> str:
    return _hex(np.array(colorsys.hls_to_rgb(h % 1, light, s)) * 255)


def _saturation_score(color: str) -> float:
    _, light, s = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(color)))
    return s * (1 - abs(light - .55))


def _image_colors(img: Image.Image) -> tuple[str, str]:
    """Cor mais expressiva (frequente e saturada) e cor escura dominante da imagem."""
    small = img.convert("RGB").resize((80, 80)).quantize(8).convert("RGB")
    colors = small.getcolors(6400) or []
    best = max(colors, key=lambda c: math.sqrt(c[0]) * (_saturation_score(_hex(c[1])) + .02))
    deep = max(colors, key=lambda c: math.sqrt(c[0]) * (1 - sum(c[1]) / 765) ** 3)
    return _hex(best[1]), _hex(deep[1])


def _palette(base: str, scheme: int = 0, given: list[str] | None = None, ground: str = "") -> dict:
    """Paleta harmônica: fundo, superfície, texto, apoio, destaque e texto sobre o destaque."""
    if given:
        colors = [_hex(_rgb(c)) for c in given]
        if len(colors) > 1:
            lum = sorted(colors, key=lambda c: _ratio(c, "#000000"))
            bg, light = (lum[0], lum[-1]) if scheme % 2 == 0 else (lum[-1], lum[0])
            rest = [c for c in colors if c not in (bg, light)] or [light]
            accent = max(rest, key=_saturation_score)
            text = _readable(light, bg, 7)
            return _finish_palette(bg, text, accent)
        base = colors[0]
    h, _, s = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(base)))
    s = max(s, .35) if s > .08 else .08
    shift = (.5, .42, .083, .333, .58)[scheme % 5]
    if scheme % 5 == 3:  # tema claro
        bg, text = _hls(h, .95, min(s, .45)), _hls(h, .11, min(s, .5))
        accent = _hls(h, .42, max(s, .65))
    elif ground and scheme % 5 == 0:  # fundo na cor escura da foto, destaque na cor viva dela
        gh, _, gs = colorsys.rgb_to_hls(*(v / 255 for v in _rgb(ground)))
        bg, text = _hls(gh, .10, min(gs, .5)), _hls(h, .97, .3)
        accent = _hls(h, .66, max(s, .82))
    else:
        bg, text = _hls(h, .10, min(s, .55)), _hls(h, .97, .25)
        accent = _hls(h + shift, .62, max(s, .82) if s > .08 else .75)
    return _finish_palette(bg, text, accent)


def _finish_palette(bg: str, text: str, accent: str) -> dict:
    accent = _readable(accent, bg, 4.5)
    on_accent = max(("#FFFFFF", bg, "#0B0B0F"), key=lambda c: _ratio(c, accent))
    return {"bg": bg, "surface": _mix(bg, text, .09), "text": text, "muted": _readable(_mix(text, bg, .22), bg, 5.5),
            "accent": accent, "on_accent": _readable(on_accent, accent, 4.5)}


# ------------------------------------------------------------------------------------ fontes
@functools.lru_cache(maxsize=128)
def _font_file(family: str, weight: int) -> str:
    if path := host.font_file(family, weight):
        return path
    raise OmniError("Nenhuma fonte encontrada no sistema.")


@functools.lru_cache(maxsize=512)
def _face(family: str, weight: int, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(_font_file(family, weight), size)


def _pick_font(font: str) -> str:
    names = {n.lower(): n for n in available_fonts()}
    if font:
        if font.lower() not in names:
            raise OmniError(f"Fonte não instalada: {font}.")
        return names[font.lower()]
    return next((names[n] for n in ("roboto", "noto sans", "dejavu sans", "segoe ui", "arial", "helvetica neue") if n in names), "sans-serif")


def _width(text: str, family: str, weight: int, size: float, spacing: float = 0.0) -> float:
    return _face(family, weight, max(1, round(size))).getlength(text) + spacing * max(0, len(text) - 1)


def _greedy(words: list[str], limit: float, measure) -> list[str] | None:
    lines: list[str] = []
    for w in words:
        if measure(w) > limit:
            return None
        if lines and measure(f"{lines[-1]} {w}") <= limit:
            lines[-1] += f" {w}"
        else:
            lines.append(w)
    return lines


def _wrap(text: str, family: str, weight: int, size: float, limit: float, spacing: float = 0.0,
          max_lines: int = 99) -> list[str] | None:
    """Quebra por medição real e equilibra as linhas; None se uma palavra não couber ou passar de `max_lines`."""
    measure = functools.partial(_width, family=family, weight=weight, size=size, spacing=spacing)
    out: list[str] = []
    for para in text.split("\n"):
        words = []
        for token in para.split():  # número e palavra de uma letra não ficam soltos no fim da linha
            if words and (words[-1].isdigit() or words[-1].endswith(("$", "€", "£")) or len(words[-1]) == 1 and words[-1].isalpha()):
                words[-1] += f" {token}"
            else:
                words.append(token)
        lines = _greedy(words, limit, measure)
        if lines is None or len(out) + len(lines) > max_lines:
            return None
        lo, hi = 0.0, limit
        for _ in range(9):
            mid = (lo + hi) / 2
            t = _greedy(words, mid, measure)
            if t is not None and len(t) <= len(lines):
                hi = mid
            else:
                lo = mid
        out += _greedy(words, hi, measure) or lines
    return out


def _clean(text) -> str:
    return re.sub(r"[^\x09\x0a\x20-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]", "", str(text or "")).strip()


# ------------------------------------------------------------------------------------ canvas
class Canvas:
    """Documento SVG em camadas nomeadas; cada elemento tem id para edição posterior."""

    def __init__(self, kind: str, w: int, h: int, safe: tuple[float, float, float, float], font: str):
        self.kind, self.w, self.h, self.safe, self.font = kind, w, h, safe, font
        self.layers: dict[str, list[str]] = {}
        self.defs: list[str] = []
        self.ids: set[str] = set()

    @property
    def unit(self) -> int:
        return min(self.w, self.h)

    @property
    def min_size(self) -> float:
        return max(18.0, self.unit * .025)

    def uid(self, base: str) -> str:
        name, i = base, 2
        while name in self.ids:
            name, i = f"{base}{i}", i + 1
        self.ids.add(name)
        return name

    def add(self, layer: str, element: str) -> None:
        self.layers.setdefault(layer, []).append(element)

    def rect(self, layer, x, y, w, h, fill, rx=0.0, opacity=1.0, id="forma", extra=""):
        self.add(layer, f'<rect id="{self.uid(id)}" x="{x:.2f}" y="{y:.2f}" width="{max(0, w):.2f}" height="{max(0, h):.2f}" '
                        f'rx="{rx:.2f}" fill="{fill}" fill-opacity="{opacity:.3f}" {extra}/>')

    def circle(self, layer, cx, cy, r, fill, opacity=1.0, stroke="none", sw=0.0):
        self.add(layer, f'<circle id="{self.uid("circulo")}" cx="{cx:.1f}" cy="{cy:.1f}" r="{r:.1f}" fill="{fill}" '
                        f'fill-opacity="{opacity:.3f}" stroke="{stroke}" stroke-width="{sw:.1f}"/>')

    def path(self, layer, d, fill="none", stroke="none", sw=0.0, opacity=1.0):
        self.add(layer, f'<path id="{self.uid("traco")}" d="{d}" fill="{fill}" fill-opacity="{opacity:.3f}" stroke="{stroke}" '
                        f'stroke-width="{sw:.1f}" stroke-linecap="round" stroke-linejoin="round"/>')

    def gradient(self, stops: list[tuple[float, str, float]], x2=1.0, y2=0.0, x1=0.0, y1=0.0) -> str:
        gid = self.uid("grad")
        inner = "".join(f'<stop offset="{o:.3f}" stop-color="{c}" stop-opacity="{a:.3f}"/>' for o, c, a in stops)
        self.defs.append(f'<linearGradient id="{gid}" x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}">{inner}</linearGradient>')
        return f"url(#{gid})"

    def image(self, layer, img: Image.Image, x, y, w, h, id="imagem"):
        buf = io.BytesIO()
        alpha = img.mode in ("RGBA", "LA", "P")
        (img.convert("RGBA") if alpha else img.convert("RGB")).save(buf, "PNG" if alpha else "JPEG", quality=92)
        data = base64.b64encode(buf.getvalue()).decode()
        self.add(layer, f'<image id="{self.uid(id)}" x="{x:.2f}" y="{y:.2f}" width="{w:.2f}" height="{h:.2f}" '
                        f'preserveAspectRatio="xMidYMid meet" xlink:href="data:image/{"png" if alpha else "jpeg"};base64,{data}"/>')

    def text(self, id, lines, x, y, size, fill, weight=400, anchor="start", lh=1.2, maxw=0.0, ax=None, role="", spacing=0.0,
             line_fills=None, font="", layer="Textos"):
        tid = self.uid(id)
        spans = []
        for i, line in enumerate(lines):
            extra = f' fill="{line_fills[i]}"' if line_fills and line_fills[i] != fill else ""
            spans.append(f'<tspan id="{self.uid(f"{tid}_{i}")}" x="{x:.2f}" y="{y + i * size * lh:.2f}"{extra}>{escape(line)}</tspan>')
        style = f"font-family:'{font or self.font}';font-weight:{weight};font-size:{size:.2f}px;letter-spacing:{spacing:.2f}px"
        self.add(layer, f'<text id="{tid}" data-role="{role or id}" data-lh="{lh}" data-maxw="{maxw:.1f}" '
                        f'data-ax="{x if ax is None else ax:.1f}" text-anchor="{anchor}" fill="{fill}" style={quoteattr(style)}>'
                        + "".join(spans) + "</text>")

    def svg(self) -> str:
        out = [f'<svg xmlns="{NS["svg"]}" xmlns:inkscape="{NS["inkscape"]}" xmlns:xlink="{NS["xlink"]}" id="raiz" '
               f'width="{self.w}" height="{self.h}" viewBox="0 0 {self.w} {self.h}" data-kind="{self.kind}" '
               f'data-safe="{" ".join(f"{v:.0f}" for v in self.safe)}">', f"<defs>{''.join(self.defs)}</defs>"]
        ordered = sorted(self.layers.items(), key=lambda kv: LAYER_ORDER.index(kv[0]))
        for i, (name, items) in enumerate(ordered):
            out.append(f'<g inkscape:groupmode="layer" inkscape:label={quoteattr(name)} id="camada_{i}">' + "\n".join(items) + "</g>")
        return "\n".join(out) + "\n</svg>\n"


def _safe_rect(kind: str, w: int, h: int) -> tuple[float, float, float, float]:
    if kind == "youtube_cover":
        sw, sh = w * 1546 / 2560, h * 423 / 1440
        return (w - sw) / 2, (h - sh) / 2, (w + sw) / 2, (h + sh) / 2
    if kind == "story":
        return w * .08, h * SAFE["top"], w * .92, h * (1 - SAFE["bottom"])
    m = min(w, h) * (.075 if kind in ("thumbnail", "banner", "logo", "identity") else .08)
    if kind == "lower_third":
        return w * SAFE["left"], h * .08, w * .94, h * .92
    return m, m, w - m, h - m


# ------------------------------------------------------------------------------------ pilha de texto
def _item(id, text, size, fill, weight=400, lh=1.28, max_lines=4, pill=None, spacing=0.0, upper=False, accent_last=None,
          font=""):
    return {"id": id, "text": text.upper() if upper else text, "size": size, "fill": fill, "weight": weight, "lh": lh,
            "max_lines": max_lines, "pill": pill, "spacing": spacing, "accent_last": accent_last, "font": font}


def _fit(cv: Canvas, items: list[dict], width: float, height: float) -> tuple[list[dict], float]:
    """Reduz a escala até a pilha caber na caixa, sem passar do tamanho mínimo legível."""
    items = [i for i in items if i["text"]]
    scale = 1.0
    while True:
        out, total, ok, floor = [], 0.0, True, True
        for n, it in enumerate(items):
            size = max(cv.min_size, it["size"] * scale)
            floor &= size <= cv.min_size + .01
            family = it["font"] or cv.font
            inner = width - (size * 2.2 if it["pill"] else 0)
            lines = _wrap(it["text"], family, it["weight"], size, inner * .98, it["spacing"] * size,
                          1 if it["pill"] else it["max_lines"])
            if lines is None:
                ok = False
                break
            high = size * 2.2 if it["pill"] else size * (.95 + .24) + (len(lines) - 1) * size * it["lh"]
            gap = 0 if not n else max(cv.unit * .022, size * (.75 if it["pill"] else .38))
            tw = max(_width(line, family, it["weight"], size, it["spacing"] * size) for line in lines)
            out.append(it | {"size": size, "lines": lines, "h": high, "gap": gap, "tw": tw})
            total += high + gap
        if ok and total <= height:
            return out, total
        if floor or scale < .08:
            raise OmniError("Texto longo demais para a peça mesmo no menor tamanho legível. Encurte o texto ou use outro formato.")
        scale *= .94


def _draw(cv: Canvas, fitted: list[dict], x: float, y: float, width: float, align: str = "start", pal: dict | None = None):
    """Desenha a pilha a partir do topo `y`; `x` é a borda esquerda da caixa."""
    for it in fitted:
        y += it["gap"]
        size, spacing = it["size"], it["spacing"] * it["size"]
        ax = x if align == "start" else x + width / 2
        anchor = "start" if align == "start" else "middle"
        if it["pill"]:
            pw = it["tw"] + size * 2.2
            px = x if align == "start" else ax - pw / 2
            cv.rect("Formas", px, y, pw, it["h"], it["pill"], rx=it["h"] / 2, id=f"{it['id']}_fundo")
            cv.text(it["id"], it["lines"], px + size * 1.1 if align == "start" else ax, y + size * 1.45, size, it["fill"],
                    it["weight"], anchor, ax=ax, maxw=pw, spacing=spacing, font=it["font"])
        else:
            fills = None
            if it["accent_last"] and len(it["lines"]) > 1:
                fills = [it["fill"]] * (len(it["lines"]) - 1) + [it["accent_last"]]
            cv.text(it["id"], it["lines"], ax, y + size * .95, size, it["fill"], it["weight"], anchor, it["lh"], width,
                    ax=ax, spacing=spacing, line_fills=fills, font=it["font"], role=it.get("role", ""))
        y += it["h"]


# ------------------------------------------------------------------------------------ imagens
def _load_image(path: str) -> Image.Image:
    p = safe_path(path, IMAGE_EXT)
    try:
        img = ImageOps.exif_transpose(Image.open(p))
        img.load()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise OmniError(f"Imagem ilegível: {p.name}") from exc
    alpha = img.mode in ("RGBA", "LA") or "transparency" in img.info
    return img.convert("RGBA" if alpha else "RGB")


def _focus(img: Image.Image) -> tuple[float, float]:
    """Centro de interesse (0..1): rosto, assunto segmentado ou, sem modelos, a área com mais detalhe."""
    small = img.convert("RGB")
    small.thumbnail((480, 480))
    bgr = np.ascontiguousarray(np.asarray(small)[..., ::-1])
    try:
        from .semantics import faces_in, subject_mask
        with heavy_slot():
            faces = faces_in(bgr)
            if faces:
                x, y, w, h = faces[0]["bbox"]
                return x + w / 2, y + h / 2
            weight = np.where(subject_mask(bgr) > .5, 1.0, 0.0)
    except OmniError:
        weight = np.zeros(bgr.shape[:2])
    if not weight.sum():
        gy, gx = np.gradient(bgr.astype(float).mean(axis=2))
        weight = np.hypot(gx, gy)
    if not weight.sum():
        return .5, .5
    ys, xs = np.indices(weight.shape)
    return float((xs * weight).sum() / weight.sum() / weight.shape[1]), float((ys * weight).sum() / weight.sum() / weight.shape[0])


def _cover(img: Image.Image, w: float, h: float, focus: tuple[float, float], at: tuple[float, float] = (.5, .5)) -> Image.Image:
    """Recorte que preenche w×h levando o foco para a posição `at` do quadro, quando há folga."""
    w, h = max(1, round(w)), max(1, round(h))
    k = max(w / img.width, h / img.height)
    big = img.convert("RGB").resize((max(w, round(img.width * k)), max(h, round(img.height * k))), Image.LANCZOS)
    x = int(min(max(0, focus[0] * big.width - w * at[0]), big.width - w))
    y = int(min(max(0, focus[1] * big.height - h * at[1]), big.height - h))
    return big.crop((x, y, x + w, y + h))


def _art(cv: Canvas, pal: dict, x: float, y: float, w: float, h: float, scheme: int = 0):
    """Composição abstrata para peças sem foto."""
    cv.rect("Arte", x, y, w, h, cv.gradient([(0, _mix(pal["bg"], pal["accent"], .34), 1), (1, _mix(pal["bg"], pal["accent"], .06), 1)],
                                             x2=1, y2=1), id="arte_fundo")
    r = min(w, h)
    flip = scheme % 2
    cx, cy = x + w * (.34 if flip else .66), y + h * .42
    cv.circle("Arte", cx, cy, r * .30, pal["accent"], .92)
    cv.circle("Arte", cx + r * .13, cy + r * .13, r * .30, pal["bg"], .35)
    for i, k in enumerate((.40, .50)):
        cv.circle("Arte", cx, cy, r * k, "none", 0, _mix(pal["accent"], pal["bg"], .35 + i * .2), r * .004)
    for row in range(4):
        for col in range(5):
            cv.circle("Arte", x + w * .08 + col * r * .04, y + h * .84 + row * r * .03, r * .005, pal["text"], .35)


def _scrim_alpha(img: Image.Image, box: tuple, pal: dict, colors: list[str]) -> float:
    """Menor opacidade do véu (cor de fundo) que garante contraste sobre os pixels da região do texto."""
    px = np.asarray(img.crop(tuple(int(v) for v in box)).resize((60, 60)), float).reshape(-1, 3)
    lum = px @ [.2126, .7152, .0722]
    dark = _ratio(pal["bg"], "#000000") < _ratio(pal["bg"], "#FFFFFF")
    worst = px[np.argsort(lum)[int(len(lum) * (.99 if dark else .01))]]
    for a in np.arange(.55, .96, .02):
        blend = _hex(np.array(_rgb(pal["bg"])) * a + worst * (1 - a))
        if all(_ratio(c, blend) >= 5.0 for c in colors):
            return float(a)
    return .96


# ------------------------------------------------------------------------------------ peças com imagem
def _compose(cv: Canvas, pal: dict, layout: str, spec: dict, scheme: int = 0):
    """Capas, posts e banners: split, overlay, bottom ou centered."""
    w, h, u, kind = cv.w, cv.h, cv.unit, cv.kind
    sl, st, sr, sb = cv.safe
    wide, cover = w > h * 1.15, kind == "youtube_cover"
    img = spec["image"]
    focus = _focus(img) if img else (.5, .5)
    big = TITLE_SIZE[kind] * u
    thumb = kind == "thumbnail"
    sub = max(cv.min_size, big * (.30 if thumb else .40 if cover else .36))

    def items():
        accent_last = pal["accent"] if thumb and layout != "bottom" else None
        return [_item("title", spec["title"], big, pal["text"], 900, 1.06, 3 if wide else 4, upper=thumb, accent_last=accent_last),
                _item("subtitle", spec["subtitle"], sub, pal["muted"], 400, 1.3, 3),
                _item("body", spec["body"], sub * .8, pal["muted"], 400, 1.4, 6),
                _item("cta", spec["cta"], max(cv.min_size, sub * .78), pal["on_accent"], 700, pill=pal["accent"])]

    logo, lw, lh = spec["logo"], 0.0, 0.0
    if logo:
        k = min(u * .085 / logo.height, w * .24 / logo.width)
        lw, lh = logo.width * k, logo.height * k
    reserve = lh + u * .035 if logo else 0.0
    cv.rect("Fundo", 0, 0, w, h, pal["bg"], id="fundo")
    bar_w, bar_h = u * .11, max(4.0, u * .012)
    bar_space = bar_h + u * .035

    def bar(x, y):
        cv.rect("Formas", x, y, bar_w, bar_h, pal["accent"], rx=bar_h / 2, id="destaque")

    def place_logo(x, y):
        if logo:
            cv.image("Marca", logo, x, y, lw, lh, id="logo")

    def photo(x, y, pw, ph, at=(.5, .45)):
        if img:
            cv.image("Imagem", _cover(img, pw, ph, focus, at), x, y, pw, ph)
        else:
            _art(cv, pal, x, y, pw, ph, scheme)

    if layout == "split":
        if wide:
            px = w * (.55 if cover else .54)
            photo(px, 0, w - px, h)
            cv.rect("Formas", px - u * .006, 0, u * .012, h, pal["accent"], id="divisor")
            x, width, top, bottom = sl, px - sl - u * .06, st, sb
        else:
            py = h * (.46 if kind == "story" else .50 if kind != "square" else .46)
            photo(0, 0, w, py)
            cv.rect("Formas", 0, py - u * .006, w, u * .012, pal["accent"], id="divisor")
            x, width, top, bottom = sl, sr - sl, py + u * .055, sb
        fitted, total = _fit(cv, items(), width, bottom - top - reserve - (bar_space if not cover else 0))
        extra = reserve + (bar_space if not cover else 0)
        y = top + (bottom - top - total - extra) / 2
        place_logo(x, y)
        y += reserve
        if not cover:
            bar(x, y)
            y += bar_space
        _draw(cv, fitted, x, y, width)
    elif layout == "overlay":
        full = _cover(img, w, h, focus, (.70, .45) if wide else (.5, .32)) if img else None
        if full:
            cv.image("Imagem", full, 0, 0, w, h)
        else:
            _art(cv, pal, 0, 0, w, h, 0)
        if wide:
            x, width, top, bottom = sl, (sr - sl) * .60, st, sb
        else:
            x, width, top, bottom = sl, sr - sl, st + (sb - st) * .40, sb
        fitted, total = _fit(cv, items(), width, bottom - top - reserve)
        y = top + (bottom - top - total - reserve) / 2 if wide else bottom - total - reserve
        if full:
            a = _scrim_alpha(full, (x, y, x + width, y + total + reserve), pal, [pal["text"], pal["muted"], pal["accent"]])
        else:
            a = .82
        if wide:
            end = min(.9, (x + width) / w)
            fill = cv.gradient([(0, pal["bg"], min(.97, a + .05)), (end, pal["bg"], a), (min(1, end + .25), pal["bg"], 0)])
        else:
            start = max(0.0, y / h - .02)
            fill = cv.gradient([(max(0.0, start - .22), pal["bg"], 0), (start, pal["bg"], a), (1, pal["bg"], min(.97, a + .05))],
                               x2=0, y2=1)
        cv.rect("Véu", 0, 0, w, h, fill, id="veu")
        place_logo(x, y)
        _draw(cv, fitted, x, y + reserve, width)
    elif layout == "bottom":
        pad = u * (.035 if cover else .055)
        width = sr - sl
        low = sb
        high = (sb - st) - pad if cover else h * (.34 if wide else .36)
        fitted, total = _fit(cv, items(), width, high)
        band = low - total - pad if not cover else min(st, low - total - pad)
        photo(0, 0, w, band + u * .02, (.5, .5))
        cv.rect("Formas", 0, band, w, h - band, pal["bg"], id="faixa")
        cv.rect("Formas", sl, band - u * .007, bar_w * 1.6, u * .014, pal["accent"], id="destaque")
        if logo:
            cv.rect("Marca", sl, st if not cover else 40, lw + u * .04, lh + u * .03, pal["bg"], rx=u * .012, opacity=.9)
            place_logo(sl + u * .02, (st if not cover else 40) + u * .015)
        y = band + pad if not cover else band + (low - band - total) / 2 + u * .01
        _draw(cv, fitted, sl, y, width)
    else:  # centered
        full = _cover(img, w, h, focus) if img else None
        if full:
            cv.image("Imagem", full, 0, 0, w, h)
        else:
            _art(cv, pal, 0, 0, w, h, scheme)
        width = (sr - sl) * (.84 if wide else .94)
        x = (w - width) / 2
        fitted, total = _fit(cv, items(), width, sb - st - reserve - (0 if cover else bar_space) - u * .02)
        a = max(.62, _scrim_alpha(full, (x, st, x + width, sb), pal, [pal["text"], pal["muted"], pal["accent"]])) if full else .80
        card = a > .85  # véu quase opaco apagaria a foto: melhor um cartão sólido só atrás do texto
        cv.rect("Véu", 0, 0, w, h, pal["bg"], opacity=.3 if card else a, id="veu")
        if card:
            pad, high = u * .05, total + reserve + (0 if cover else bar_space)
            cv.rect("Painel", x - pad / 2, st + (sb - st - high) / 2 - pad, width + pad, high + 2 * pad, pal["bg"],
                    rx=u * .02, opacity=.97, id="cartao")
        inset = u * .032
        cv.rect("Formas", inset, inset, w - 2 * inset, h - 2 * inset, "none", id="moldura",
                extra=f'stroke="{pal["accent"]}" stroke-width="{max(2, u * .004):.1f}"')
        extra = reserve + (0 if cover else bar_space)
        y = st + (sb - st - total - extra) / 2
        place_logo((w - lw) / 2, y)
        y += reserve
        if not cover:
            bar((w - bar_w) / 2, y)
            y += bar_space
        _draw(cv, fitted, x, y, width, "middle")


# ------------------------------------------------------------------------------------ carrossel
def _slide_data(body, title: str, subtitle: str, cta: str) -> list[dict]:
    if not isinstance(body, list) or not body:
        raise OmniError("O carrossel precisa de `body` como lista de slides (textos ou {title, text}).")
    slides = [{"title": title, "text": subtitle, "cover": True}] if title else []
    for item in body:
        d = item if isinstance(item, dict) else {"title": item}
        slides.append({"title": _clean(d.get("title")), "text": _clean(d.get("text") or d.get("subtitle")), "cover": False})
    if len(slides) > 20:
        raise OmniError("Máximo de 20 slides por carrossel.")
    if cta:
        slides[-1]["cta"] = cta
    return slides


def _slide(cv: Canvas, pal: dict, layout: str, data: dict, n: int, total: int, spec: dict, offset: int):
    w, h, u = cv.w, cv.h, cv.unit
    sl, st, sr, sb = cv.safe
    cover = data.get("cover")
    centered = layout == "centered"
    cv.rect("Fundo", 0, 0, w, h, pal["bg"], id="fundo")
    if layout == "band":
        cv.rect("Formas", 0, 0, w, h * .022, pal["accent"], id="faixa")
    cv.circle("Arte", w * .98, h * .80, u * .30, pal["accent"], .10)
    cv.circle("Arte", w * .98, h * .80, u * .42, "none", 0, pal["surface"], u * .006)
    counter = f"{n} / {total}"
    cv.text("numero", [counter], sr, st + u * .03, max(cv.min_size, u * .028), pal["muted"], 700, "end", ax=sr)
    if spec["logo"]:
        lg = spec["logo"]
        k = min(u * .07 / lg.height, w * .22 / lg.width)
        cv.image("Marca", lg, sl, st, lg.width * k, lg.height * k, id="logo")
    step = n - offset
    big = u * (.11 if cover else .078)
    items = []
    if not cover:
        items.append(_item("indice", f"{step:02d}", u * .15, pal["accent"], 900, max_lines=1))
    items += [_item("title", data["title"], big, pal["text"], 900, 1.1, 5),
              _item("subtitle", data["text"], u * .040, pal["muted"], 400, 1.45, 8),
              _item("cta", data.get("cta", ""), u * .034, pal["on_accent"], 700, pill=pal["accent"])]
    top, bottom = st + u * .11, sb - u * .09
    width = sr - sl
    fitted, high = _fit(cv, items, width, bottom - top)
    y = top + (bottom - top - high) / 2
    if layout == "band" and not cover:
        cv.rect("Formas", sl - u * .03, y, u * .010, high, pal["accent"], id="destaque")
    _draw(cv, fitted, sl, y, width, "middle" if centered else "start")
    dot, gap = u * .012, u * .03
    x0 = (w - gap * (total - 1)) / 2 if centered else sl + dot / 2
    for i in range(total):
        cv.circle("Formas", x0 + i * gap, sb - dot, dot / 2 * (1.5 if i == n - 1 else 1), pal["accent"] if i == n - 1 else pal["muted"],
                  1 if i == n - 1 else .5)
    if n < total:
        cv.path("Formas", f"M {sr - u * .09} {sb - dot} h {u * .08} m {-u * .022} {-u * .018} l {u * .022} {u * .018} "
                          f"l {-u * .022} {u * .018}", stroke=pal["accent"], sw=u * .006)


# ------------------------------------------------------------------------------------ infográfico
def _data(body) -> list[tuple[str, float]]:
    if not isinstance(body, list) or not body:
        raise OmniError("O infográfico precisa de `body` como lista de {label, value}.")
    out = []
    for item in body:
        try:
            label, value = _clean(item["label"]), float(item["value"])
        except (KeyError, TypeError, ValueError) as exc:
            raise OmniError(f"Item de gráfico inválido: {item!r}. Use {{'label': ..., 'value': número}}.") from exc
        if not math.isfinite(value) or value < 0:
            raise OmniError("Valores do gráfico devem ser números finitos e não negativos.")
        out.append((label, value))
    if len(out) > 12:
        raise OmniError("Máximo de 12 itens por infográfico.")
    if not max(v for _, v in out):
        raise OmniError("Todos os valores são zero; não há o que comparar.")
    return out


def _number(v: float) -> str:
    s = f"{v:,.0f}" if v == int(v) else f"{v:,.2f}".rstrip("0")
    return s.replace(",", "_").replace(".", ",").replace("_", ".")


def _infographic(cv: Canvas, pal: dict, layout: str, spec: dict):
    w, h, u = cv.w, cv.h, cv.unit
    sl, st, sr, sb = cv.safe
    data = _data(spec["body"])
    cv.rect("Fundo", 0, 0, w, h, pal["bg"], id="fundo")
    cv.rect("Formas", sl, st, u * .11, u * .012, pal["accent"], rx=u * .006, id="destaque")
    head, high = _fit(cv, [_item("title", spec["title"], u * .072, pal["text"], 900, 1.1, 3),
                           _item("subtitle", spec["subtitle"], u * .033, pal["muted"], 400, 1.35, 3)], sr - sl, h * .25)
    _draw(cv, head, sl, st + u * .045, sr - sl)
    top = st + u * .045 + high + u * .06
    bottom = sb
    if spec["cta"]:
        foot, fh = _fit(cv, [_item("cta", spec["cta"], u * .028, pal["muted"], 400, 1.3, 2)], sr - sl, u * .1)
        _draw(cv, foot, sl, sb - fh, sr - sl)
        bottom = sb - fh - u * .04
    top_value = max(v for _, v in data)
    size = max(cv.min_size, u * .032)
    weak = _mix(pal["bg"], pal["text"], .38)
    if layout == "columns":
        slot = (sr - sl) / len(data)
        size = cv.min_size if len(data) > 5 else size
        labels = []
        for label, _ in data:
            lines = _wrap(label, cv.font, 400, size, slot * .92)
            if lines is None or len(lines) > 3:
                raise OmniError("Rótulos longos demais para colunas; use layout='bars'.")
            labels.append(lines)
        base = bottom - max(len(x) for x in labels) * size * 1.25 - size
        room = base - top - size * 1.8
        for i, ((_, value), lines) in enumerate(zip(data, labels)):
            cx = sl + slot * (i + .5)
            bh = room * value / top_value
            cv.rect("Gráfico", cx - slot * .31, base - bh, slot * .62, bh, pal["accent"] if value == top_value else weak,
                    rx=0, id=f"bar_{i}", extra=f'data-value="{value}" data-axis="height"')
            vs = size if _width(_number(value), cv.font, 700, size) <= slot * .95 else cv.min_size
            cv.text(f"valor_{i}", [_number(value)], cx, base - bh - size * .5, vs, pal["text"], 700, "middle", ax=cx, role="value")
            cv.text(f"rotulo_{i}", lines, cx, base + size * 1.5, size, pal["muted"], 400, "middle", 1.25, slot, ax=cx, role="label")
        cv.rect("Gráfico", sl, base, sr - sl, max(2, u * .003), pal["muted"], id="eixo")
    else:
        row = min((bottom - top) / len(data), u * .15)
        size = min(size, row * .34)
        if size < cv.min_size - .01:
            size = cv.min_size
        value_w = max(_width(_number(v), cv.font, 900, size * 1.15) for _, v in data) + u * .03
        track = sr - sl - value_w
        thick = min(row - size * 1.75, u * .042)
        if thick < 4:
            raise OmniError("Itens demais para o tamanho da peça.")
        for i, (label, value) in enumerate(data):
            y = top + i * row
            text = label
            while _width(text, cv.font, 500, size) > track and len(text) > 4:
                text = text[:-2].rstrip() + "…"
            cv.text(f"rotulo_{i}", [text], sl, y + size * .95, size, pal["text"], 500, maxw=track, role="label")
            by = y + size * 1.4
            cv.rect("Gráfico", sl, by, track, thick, pal["surface"], rx=thick * .2, id=f"trilho_{i}")
            cv.rect("Gráfico", sl, by, track * value / top_value, thick, pal["accent"] if value == top_value else weak,
                    rx=0, id=f"bar_{i}", extra=f'data-value="{value}" data-axis="width"')
            cv.text(f"valor_{i}", [_number(value)], sr, by + thick / 2 + size * .41, size * 1.15,
                    pal["accent"] if value == top_value else pal["text"], 900, "end", ax=sr, role="value")


# ------------------------------------------------------------------------------------ lower third
def _lower_third(cv: Canvas, pal: dict, layout: str, spec: dict):
    w, h, u = cv.w, cv.h, cv.unit
    sl, _, _, sb = cv.safe
    fitted, high = _fit(cv, [_item("title", spec["title"], u * .056, pal["text"], 900, 1.1, 2),
                             _item("subtitle", spec["subtitle"], u * .032, pal["accent"], 500, 1.3, 2)], w * .46, h * .22)
    if not fitted:
        raise OmniError("O lower third precisa de `title` (e opcionalmente `subtitle`).")
    pad = u * .030
    tw = max(i["tw"] for i in fitted)
    bar = u * .012
    left = bar + pad if layout == "bar" else pad * 1.6 if layout == "pill" else pad
    pw, ph = tw + left + pad * 1.7, high + pad * 1.6
    y = sb - ph - u * .03
    rx = ph / 2 if layout == "pill" else u * .008
    cv.rect("Sombra", sl + u * .006, y + u * .008, pw, ph, "#000000", rx=rx, opacity=.28, id="sombra")
    cv.rect("Painel", sl, y, pw, ph, pal["bg"], rx=rx, opacity=.96, id="painel")
    if layout == "bar":
        cv.rect("Painel", sl, y, bar, ph, pal["accent"], id="destaque")
    elif layout == "line":
        cv.rect("Painel", sl, y + ph - bar * .7, pw, bar * .7, pal["accent"], id="destaque")
    else:
        cv.circle("Painel", sl + pad * .85, y + ph / 2, pad * .22, pal["accent"])
    _draw(cv, fitted, sl + left, y + pad * .8, pw - left - pad)


# ------------------------------------------------------------------------------------ logo e identidade
def _initials(name: str) -> str:
    words = [x for x in name.split() if x.lower() not in {"de", "da", "do", "das", "dos", "e"} and x[0].isalnum()]
    return "".join(x[0] for x in words[:2]).upper() or name[:1].upper()


CONCEPTS = ("Monograma", "Símbolo geométrico", "Logotipo tipográfico")


def _logo(cv: Canvas, concept: int, name: str, cx: float, cy: float, width: float, height: float, fg: str, accent: str,
          on_accent: str, prefix: str):
    """Um conceito de marca, centralizado em (cx, cy) dentro de width×height."""
    family = cv.font
    weight, text, spacing = ((900, name, 0.0), (500, name, .04), (900, name.upper(), .12))[concept]
    mark = height * .78 if concept < 2 else 0.0
    gap = mark * .28
    size = height * (.44 if concept < 2 else .50)
    avail = width - mark - gap
    lines = [text]
    while True:
        lines = _wrap(text, family, weight, size, avail, spacing * size)
        if lines and len(lines) <= 2 and len(lines) * size * 1.08 <= height:
            break
        size *= .93
        if size < 8:
            raise OmniError("Nome longo demais para um logotipo.")
    tw = max(_width(x, family, weight, size, spacing * size) for x in lines)
    x = cx - (mark + gap + tw) / 2
    top = cy - mark / 2
    if concept == 0:
        cv.rect("Marca", x, top, mark, mark, accent, rx=mark * .24, id=f"{prefix}_selo")
        ini = _initials(name)
        s = mark * (.50 if len(ini) > 1 else .62)
        cv.text(f"{prefix}_iniciais", [ini], x + mark / 2, cy + s * .36, s, on_accent, 900, "middle", role="logo", layer="Marca")
    elif concept == 1:
        mx, r = x + mark / 2, mark / 2
        petal = f"M {mx} {cy} L {mx} {cy - r} A {r} {r} 0 0 1 {mx + r} {cy} Z"
        cv.path("Marca", petal, fill=accent)
        cv.path("Marca", f"M {mx} {cy} L {mx} {cy + r} A {r} {r} 0 0 1 {mx - r} {cy} Z", fill=accent)
        cv.circle("Marca", mx - r * .48, cy - r * .48, r * .40, fg)
        cv.circle("Marca", mx + r * .48, cy + r * .48, r * .40, fg)
    first = cy + size * .36 - (len(lines) - 1) * size * .54
    lx = x + mark + gap
    cv.text(f"{prefix}_nome", lines, lx if concept < 2 else cx, first, size, fg, weight, "start" if concept < 2 else "middle",
            1.08, avail, spacing=spacing * size, role="logo", layer="Marca")
    if concept == 2:
        under = first + (len(lines) - 1) * size * 1.08 + size * .34
        cv.rect("Marca", cx - tw / 2, under, tw * .62, size * .10, fg, id=f"{prefix}_linha")
        cv.circle("Marca", cx + tw / 2 - size * .10, under + size * .05, size * .10, accent)


def _on_light(accent: str, light: str, dark: str) -> str:
    """Destaque de marca sobre fundo claro: mantém a cor se ela aparecer; senão usa a escura (sem virar tom sujo)."""
    return accent if _ratio(accent, light) >= 2 else dark


def _logo_sheet(cv: Canvas, pal: dict, name: str):
    w, u = cv.w, cv.unit
    light = _mix(pal["text"], "#FFFFFF", .6)
    looks = [(pal["bg"], pal["text"], pal["accent"], pal["on_accent"]),
             (light, pal["bg"], _on_light(pal["accent"], light, pal["bg"]), None),
             (pal["surface"], pal["text"], pal["accent"], pal["on_accent"])]
    each = cv.h / 3
    for i, (bg, fg, accent, on) in enumerate(looks):
        cv.rect("Fundo", 0, i * each, w, each, bg, id=f"cartao_{i}")
        on = on or max(("#FFFFFF", fg), key=lambda c: _ratio(c, accent))
        cv.text(f"rotulo_{i}", [f"Conceito {i + 1} · {CONCEPTS[i]}"], u * .075, i * each + u * .11, u * .028,
                _readable(_mix(fg, bg, .3), bg, 4.5), 500, role="label")
        _logo(cv, i, name, w / 2, i * each + each * .53, w * .76, each * .40, fg, accent, on, f"c{i + 1}")


def _identity(cv: Canvas, pal: dict, spec: dict):
    w, h = cv.w, cv.h
    name = spec["title"]
    sl, st, sr, _ = cv.safe
    width = sr - sl
    light = _mix(pal["text"], "#FFFFFF", .6)
    dark_bg = pal["bg"] if _ratio(pal["bg"], "#FFFFFF") > _ratio(pal["bg"], "#000000") else pal["text"]
    ink = _on_light(pal["accent"], light, dark_bg)
    label_color = _readable(_mix(dark_bg, light, .28), light, 4.5)
    cv.rect("Fundo", 0, 0, w, h, light, id="fundo")

    def section(id, title, y):
        cv.text(id, [title.upper()], sl, y, 36, label_color, 700, spacing=4, role="label")
        cv.rect("Formas", sl, y + 18, width, 2, _mix(light, dark_bg, .18), id=f"{id}_regua")

    head, high = _fit(cv, [_item("title", name, 96, dark_bg, 900, 1.05, 2),
                           _item("subtitle", spec["subtitle"] or "Manual de identidade visual", 40, label_color, 400, 1.3, 2)],
                      width, 250)
    _draw(cv, head, sl, st, width)
    y = st + 290
    section("sec_logo", "Logotipo", y)
    half = (width - 32) / 2
    for i, (bg, fg, accent) in enumerate(((dark_bg, light, _readable(pal["accent"], dark_bg, 3)),
                                        (_mix(light, dark_bg, .07), dark_bg, _on_light(pal["accent"], light, dark_bg)))):
        x = sl + i * (half + 32)
        cv.rect("Formas", x, y + 44, half, 280, bg, rx=20, id=f"logo_cartao_{i}")
        on = max(("#FFFFFF", pal["accent"], "#0B0B0F"), key=lambda c: _ratio(c, accent))
        _logo(cv, 0, name, x + half / 2, y + 184, half * .84, 150, fg, accent, on, f"logo{i}")
    y += 410
    section("sec_cores", "Paleta", y)
    swatches = [("Fundo", dark_bg), ("Destaque", pal["accent"]), ("Apoio", _mix(dark_bg, pal["accent"], .45)),
                ("Neutro", _mix(dark_bg, light, .55)), ("Claro", light)]
    sw = (width - 4 * 20) / 5
    for i, (role, color) in enumerate(swatches):
        x = sl + i * (sw + 20)
        cv.rect("Formas", x, y + 44, sw, 180, color, rx=16, id=f"cor_{i}",
                extra=f'stroke="{_mix(light, dark_bg, .2)}" stroke-width="2"')
        cv.text(f"cor_{i}_papel", [role], x, y + 272, 36, dark_bg, 700, role="label")
        cv.text(f"cor_{i}_hex", [color], x, y + 318, 36, label_color, 400, role="label")
    y += 420
    section("sec_fonte", "Tipografia", y)
    cv.text("amostra", ["Aa"], sl, y + 230, 200, dark_bg, 900)
    for i, (weight, label, size) in enumerate(((900, "Black — títulos", 54), (700, "Bold — chamadas", 44), (400, "Regular — texto corrido", 40))):
        cv.text(f"peso_{i}", [f"{cv.font} {label}"], sl + 340, y + 100 + i * 66, size, dark_bg, weight, role="label")
    cv.text("alfabeto", ["ABCDEFGHIJKLMNOPQRSTUVWXYZ ÁÂÃÇÉÊÍÓÔÕÚ 0123456789"], sl, y + 312, 36, label_color, 400, role="label")
    y += 390
    section("sec_uso", "Aplicações", y)
    y += 44
    card = (width - 2 * 32) / 3
    tall = min(h - st - y, card)
    r = min(card, tall)
    # publicação
    cv.rect("Formas", sl, y, card, tall, dark_bg, rx=20, id="app_post")
    cv.circle("Formas", sl + card * .76, y + r * .24, r * .14, pal["accent"])
    post, ph = _fit(cv, [_item("app_titulo", name, 56, light, 900, 1.08, 3)], card - 72, tall * .45)
    _draw(cv, [i | {"role": "logo"} for i in post], sl + 36, y + tall - 44 - ph, card - 72)
    # cartão de visita
    x = sl + card + 32
    cv.rect("Formas", x, y, card, tall, _mix(light, dark_bg, .07), rx=20, id="app_fundo_cartao")
    cv.rect("Formas", x + 36, y + tall * .25, card - 72, (card - 72) * .58, "#FFFFFF", rx=10, id="app_cartao")
    _logo(cv, 2, name, x + card / 2, y + tall * .25 + (card - 72) * .27, card - 130, 90, dark_bg, ink, "#FFFFFF", "cartao")
    # avatar
    x += card + 32
    cv.rect("Formas", x, y, card, tall, _mix(dark_bg, pal["accent"], .45), rx=20, id="app_avatar_fundo")
    cv.circle("Formas", x + card / 2, y + tall / 2, r * .34, pal["accent"])
    cv.text("app_iniciais", [_initials(name)], x + card / 2, y + tall / 2 + r * .085, r * .24, pal["on_accent"], 900, "middle", role="logo")


# ------------------------------------------------------------------------------------ SVG: leitura segura
def _tag(el: ET.Element) -> str:
    return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""


RASTER = r"data:image/(?:png|jpe?g|webp|gif);base64,"  # só imagem pronta: SVG embutido escaparia da conferência


def _load_svg(path: str | os.PathLike) -> tuple[Path, ET.Element]:
    """Lê um SVG recusando scripts, entidades e referências externas não autorizadas."""
    p = safe_path(path, {".svg"})
    raw = p.read_text(encoding="utf-8", errors="replace")
    if re.search(r"<!DOCTYPE|<!ENTITY|<\?xml-stylesheet", raw, re.I):
        raise OmniError("SVG com DOCTYPE, entidades ou folha externa não é aceito.")
    try:
        root = ET.fromstring(raw)
    except ET.ParseError as exc:
        raise OmniError(f"SVG inválido: {exc}") from exc
    if _tag(root) != "svg":
        raise OmniError("O arquivo não é um SVG.")
    for el in root.iter():
        if _tag(el) in ("script", "foreignObject", "include", "handler", "set", "animate"):
            raise OmniError(f"SVG com elemento não permitido: <{_tag(el)}>.")
        if _tag(el) == "style" and re.search(rf"://|@import|url\(\s*['\"]?(?!#|{RASTER})", el.text or ""):
            raise OmniError("SVG com estilo que carrega recurso externo.")
        for key, value in list(el.attrib.items()):
            name = key.rsplit("}", 1)[-1]
            if name.startswith("on") or (name != "href" and re.search(rf"url\(\s*['\"]?(?!#|{RASTER})", value)):
                raise OmniError("SVG com manipulador de evento ou referência externa.")
            if name in ("href", "absref") and value and not re.match(rf"#|{RASTER}", value):
                if value.lstrip().lower().startswith("data:"):  # um SVG embutido pode apontar para arquivos desta máquina
                    raise OmniError("SVG com imagem embutida que não é PNG, JPEG, WebP ou GIF.")
                if name == "absref":
                    del el.attrib[key]
                    continue
                target = Path(value)
                el.set(key, str(safe_path(target if target.is_absolute() else p.parent / target, IMAGE_EXT)))
    return p, root


def _to_text(root: ET.Element) -> str:
    for prefix, uri in NS.items():
        ET.register_namespace("" if prefix == "svg" else prefix, uri)
    return ET.tostring(root, encoding="unicode")


def _style(el: ET.Element) -> dict:
    out = {}
    for part in el.get("style", "").split(";"):
        if ":" in part:
            k, v = part.split(":", 1)
            out[k.strip()] = v.strip().strip("'\"")
    return out


def _prop(chain: list[ET.Element], name: str, default: str = "") -> str:
    for el in reversed(chain):
        if v := _style(el).get(name) or el.get(name):
            return v.strip("'\"")
    return default


def _set_prop(el: ET.Element, name: str, value: str | None) -> None:
    style = _style(el)
    style.pop(name, None)
    el.attrib.pop(name, None)
    if value is not None:
        style[name] = f"'{value}'" if name == "font-family" else value
    if "font-family" in style and not style["font-family"].startswith("'"):
        style["font-family"] = f"'{style['font-family']}'"
    el.set("style", ";".join(f"{k}:{v}" for k, v in style.items()))


def _layers(root: ET.Element) -> list[ET.Element]:
    return [g for g in root if g.get(f"{{{NS['inkscape']}}}groupmode") == "layer"]


# ------------------------------------------------------------------------------------ render
def _inkscape(jobs: list[dict]) -> list[dict]:
    """Uma execução do Inkscape para vários documentos. job: {svg, out?, type?, width?, query?} → caixas por consulta."""
    with tempfile.TemporaryDirectory(dir=config().cache_dir, prefix="design-") as tmp:
        t = Path(tmp)
        actions, outputs = [], []
        for i, job in enumerate(jobs):
            (t / f"{i}.svg").write_text(job["svg"], encoding="utf-8")
            actions.append(f"file-open:{i}.svg")
            if job.get("out"):
                kind = job.get("type", "png")
                actions += [f"export-filename:{i}.{kind}", f"export-type:{kind}"]
                if job.get("width"):
                    actions.append(f"export-width:{int(job['width'])}")
                actions.append("export-do")
                outputs.append((t / f"{i}.{kind}", Path(job["out"])))
            if job.get("query"):
                actions.append("query-all")
            actions.append("file-close")
        with heavy_slot():
            # nomes relativos: o caminho completo do Windows tem ":" e "\\", que são separadores nas ações do Inkscape
            r = run([tool("inkscape"), f"--actions={';'.join(actions)}"], timeout=180, cwd=t)
        for made, dest in outputs:
            if not made.is_file():
                said = " | ".join((r.stderr or r.stdout).decode(errors="replace").strip().splitlines()[-3:])[-400:]
                raise OmniError(f"O Inkscape não gerou o arquivo esperado. {said}".strip())
            shutil.move(made, dest)
    boxes: list[dict] = []
    root_id = None
    for line in r.stdout.decode(errors="replace").splitlines():
        parts = line.rsplit(",", 4)
        if len(parts) != 5:
            continue
        try:
            box = tuple(float(v) for v in parts[1:])
        except ValueError:
            continue
        root_id = root_id or parts[0]
        if parts[0] == root_id:
            boxes.append({})
        boxes[-1][parts[0]] = box
    return boxes


def _size_of(root: ET.Element) -> tuple[float, float]:
    vb = (root.get("viewBox") or "").replace(",", " ").split()
    if len(vb) == 4:
        return float(vb[2]), float(vb[3])
    try:
        return tuple(float(re.match(r"[\d.]+", root.get(k, ""))[0]) for k in ("width", "height"))
    except TypeError as exc:
        raise OmniError("SVG sem viewBox nem largura/altura em pixels.") from exc


def _prepare(root: ET.Element) -> tuple[str, str]:
    """Documento com ids em todos os textos e a mesma peça com os textos ocultos (para medir o fundo)."""
    for n, el in enumerate(e for e in root.iter() if _tag(e) in ("text", "tspan")):
        if not el.get("id"):
            el.set("id", f"_medida{n}")
    if not root.get("id"):
        root.set("id", "raiz")
    hidden = copy.deepcopy(root)
    for el in hidden.iter():
        if _tag(el) == "text":
            _set_prop(el, "display", "none")
    return _to_text(root), _to_text(hidden)


def _luma(rgb: np.ndarray) -> np.ndarray:
    c = rgb / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    return c @ [.2126, .7152, .0722]


def _overlap(a, b) -> float:
    ix = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    iy = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return ix * iy / max(1e-9, min(a[2] * a[3], b[2] * b[3]))


def _measure(root: ET.Element, boxes: dict, background: Path, full: Path) -> dict:
    """Aplica as regras sobre as caixas do Inkscape e os pixels do fundo renderizado."""
    w, h = _size_of(root)
    unit = min(w, h)
    safe = [float(v) for v in root.get("data-safe", "").split()] or [w * .03, h * .03, w * .97, h * .97]
    kind = root.get("data-kind", "")
    bg = Image.open(background).convert("RGBA")
    k = bg.width / w
    pixels = np.asarray(bg, float)
    changed = np.abs(pixels - np.asarray(Image.open(full).convert("RGBA"), float)).max(axis=2)
    parents = {c: p for p in root.iter() for c in p}
    issues: list[dict] = []
    texts: list[dict] = []
    families: set[str] = set()

    def issue(code, element, message, fix, severity="erro"):
        issues.append({"code": code, "severity": severity, "element": element, "message": message, "fix": fix})

    for el in (e for e in root.iter() if _tag(e) == "text"):
        chain = [el]
        while chain[0] in parents:
            chain.insert(0, parents[chain[0]])
        content = " ".join(t.strip() for t in el.itertext() if t.strip())
        box = boxes.get(el.get("id"))
        if not content or not box or any(_prop([c], "display") == "none" for c in chain):
            continue
        x, y, bw, bh = box
        tid = el.get("id")
        size = float((re.match(r"[\d.]+", _prop(chain, "font-size", "16")) or ["16"])[0])
        families.add(_prop(chain, "font-family", "sans-serif").split(",")[0].strip("'\" ").lower())
        spans = [s for s in el if _tag(s) == "tspan" and "".join(s.itertext()).strip()] or [el]
        worst = None
        large = size >= max(32.0, unit * .045)
        for s in spans:
            sbox = boxes.get(s.get("id")) or box
            sx, sy, sww, shh = (v * k for v in sbox)
            region = pixels[max(0, int(sy)):max(0, int(sy + shh) + 1), max(0, int(sx)):max(0, int(sx + sww) + 1)].reshape(-1, 4)
            region = region[region[:, 3] > 250]
            if not len(region):
                continue
            fill = _prop(chain + ([s] if s is not el else []), "fill", "#000000")
            try:
                rgb = np.array(_rgb(fill), float)
            except OmniError:
                continue  # gradiente ou padrão como cor de texto: não há uma cor única para medir
            alpha = float(_prop(chain, "fill-opacity", "1")) * float(_prop(chain, "opacity", "1"))
            colors = region[:, :3]
            shown = rgb * alpha + colors * (1 - alpha)
            a, b = _luma(shown), _luma(colors)
            ratios = (np.maximum(a, b) + .05) / (np.minimum(a, b) + .05)
            value = round(float(np.percentile(ratios, 10)), 2)
            if worst is None or value < worst:
                worst = value
        need = 3.0 if large else 4.5
        bx, by, bww, bhh = (v * k for v in box)
        seen = changed[max(0, int(by)):max(0, int(by + bhh) + 1), max(0, int(bx)):max(0, int(bx + bww) + 1)]
        if seen.size and seen.max() < 12:
            issue("texto_oculto", tid, f"'{content[:40]}' não aparece no render (coberto ou da cor do fundo).",
                  "Traga o texto para a camada de cima ou troque a cor.")
        texts.append({"id": tid, "role": el.get("data-role", ""), "text": content, "bbox": [round(v, 1) for v in box],
                      "size": round(size, 1), "contrast": worst, "required_contrast": need})
        if x < -1 or y < -1 or x + bw > w + 1 or y + bh > h + 1:
            issue("texto_fora_da_tela", tid, f"'{content[:40]}' ultrapassa a borda da peça.",
                  f"Mova para dentro de x {safe[0]:.0f}–{safe[2]:.0f}, y {safe[1]:.0f}–{safe[3]:.0f} ou reduza o tamanho.")
        elif x < safe[0] - 3 or y < safe[1] - 3 or x + bw > safe[2] + 3 or y + bh > safe[3] + 3:
            issue("fora_da_area_segura", tid, f"'{content[:40]}' sai da margem segura.",
                  f"Recolha para x {safe[0]:.0f}–{safe[2]:.0f}, y {safe[1]:.0f}–{safe[3]:.0f}.",
                  "erro" if kind in ("youtube_cover", "story") else "aviso")
        if worst is not None and worst < need:
            issue("contraste_baixo", tid, f"Contraste {worst}:1 em '{content[:40]}' (mínimo {need}:1).",
                  "Troque a cor do texto ou escureça/clareie o fundo atrás dele (véu ou faixa).")
        floor = max(14.0, unit * .022)
        if size < floor - .5:
            issue("texto_pequeno", tid, f"Fonte de {size:.0f}px é ilegível neste formato.", f"Use pelo menos {math.ceil(floor)}px.")
        if kind == "thumbnail" and _overlap(box, (w - w * .15, h - h * .11, w * .15, h * .11)) > .1:
            issue("zona_de_duracao", tid, "O YouTube cobre o canto inferior direito com a duração.", "Mova o texto.", "aviso")

    for i, a in enumerate(texts):
        for b in texts[i + 1:]:
            if _overlap(a["bbox"], b["bbox"]) > .03:
                issue("sobreposicao", a["id"], f"'{a['text'][:30]}' e '{b['text'][:30]}' se sobrepõem.",
                      f"Separe os elementos {a['id']} e {b['id']} na vertical.")

    anchors = {}
    for t in texts:
        el = next(e for e in root.iter() if e.get("id") == t["id"])
        span = next((s for s in el if _tag(s) == "tspan" and s.get("x")), el)
        raw = el.get("data-ax") or span.get("x") or el.get("x")
        ax = float(raw) if raw else t["bbox"][0]
        anchors[t["id"]] = (ax, t["role"])
    grid = [safe[0], safe[2], w / 2] + [safe[0] + (safe[2] - safe[0]) * i / 12 for i in range(13)]
    tol = w * .006
    for tid, (ax, role) in anchors.items():
        shared = any(o != tid and abs(x - ax) <= tol for o, (x, _) in anchors.items())
        if not shared and role != "logo" and min(abs(ax - g) for g in grid) > tol:
            issue("desalinhado", tid, f"O alinhamento em x={ax:.0f} não segue a grade nem outro texto.",
                  f"Use x={min(grid, key=lambda g: abs(g - ax)):.0f}.", "aviso")
    if len(families) > 2:
        issue("muitas_fontes", "", f"{len(families)} famílias tipográficas na mesma peça.", "Use no máximo duas.", "aviso")

    bars = [(e, float(e.get("data-value")), float(e.get("height" if e.get("data-axis") == "height" else "width", 0)))
            for e in root.iter() if e.get("data-value")]
    if bars:
        _, top_value, longest = max(bars, key=lambda b: b[1])
        for e, value, length in bars:
            if top_value and abs(length - longest * value / top_value) > max(1.0, longest * .005):
                issue("grafico_desproporcional", e.get("id", ""), "Comprimento da barra não corresponde ao valor.",
                      f"Use {longest * value / top_value:.1f}px.")

    errors = sum(i["severity"] == "erro" for i in issues)
    return {"score": max(0, 100 - 25 * errors - 8 * (len(issues) - errors)), "ok": not errors, "issues": issues,
            "size": [round(w), round(h)], "texts": texts, "fonts": sorted(families)}


def _validate_many(docs: list[tuple[str, Path | None]]) -> list[dict]:
    """Renderiza (PNG opcional) e valida vários SVGs numa só execução do Inkscape."""
    with tempfile.TemporaryDirectory(dir=config().cache_dir, prefix="fundo-") as tmp:
        jobs, roots, fulls = [], [], []
        for i, (svg, png) in enumerate(docs):
            png = png or Path(tmp) / f"{i}_completo.png"
            fulls.append(png)
            root = ET.fromstring(svg)
            full, hidden = _prepare(root)
            roots.append(root)
            jobs.append({"svg": full, "out": png, "query": True})
            jobs.append({"svg": hidden, "out": Path(tmp) / f"{i}.png"})
        boxes = _inkscape(jobs)
        return [_measure(root, boxes[i], Path(tmp) / f"{i}.png", fulls[i]) for i, root in enumerate(roots)]


def validate_design(path_svg: str) -> dict:
    """Mede no render e na geometria: margens, sobreposição, contraste, tamanho, grade e fontes."""
    p, root = _load_svg(path_svg)
    return _validate_many([(_to_text(root), None)])[0] | {"path": str(p)}


# ------------------------------------------------------------------------------------ saída
def _free(path: Path) -> Path:
    p, i = path, 2
    while p.exists():
        p, i = path.with_name(f"{path.stem}_{i}{path.suffix}"), i + 1
    return p


def _target(project: str, sub: str, name: str) -> Path:
    if project:
        return safe_output(projects.out_file(project, sub, name))
    return _free(safe_output(config().exports_dir / "design" / name))


def _emit(canvases: list[tuple[Canvas, str]], project: str) -> list[dict]:
    paths = []
    for cv, name in canvases:
        svg = _target(project, "editable", f"{name}.svg")
        with svg.open("x", encoding="utf-8") as fh:
            fh.write(cv.svg())
        paths.append((svg, _target(project, "exports", f"{svg.stem}.png")))
    checks = _validate_many([(s.read_text(encoding="utf-8"), png) for s, png in paths])
    return [{"path": str(s), "png": str(png), "size": [cv.w, cv.h], "validation": {k: v[k] for k in ("score", "ok", "issues")}}
            for (s, png), v, (cv, _) in zip(paths, checks, canvases)]


def create_design(kind: str, title: str = "", subtitle: str = "", body=None, cta: str = "", image: str = "",
                  logo: str = "", palette: list[str] | None = None, font: str = "", layout: str = "auto",
                  size: tuple[int, int] | None = None, project: str = "", name: str = "", domain: str = "",
                  scheme: int = 0) -> dict:
    """Cria a peça em SVG editável, renderiza o PNG e devolve a validação medida."""
    if kind not in KINDS:
        raise OmniError(f"kind deve ser um de: {', '.join(KINDS)}")
    w, h = (int(v) for v in (size or KINDS[kind]))
    if not (256 <= w <= 8192 and 256 <= h <= 8192):
        raise OmniError("size deve ter lados entre 256 e 8192 px.")
    if project:
        projects.folder(project)
    if domain or project:
        from .memory import get_profile, pref
        profile = get_profile(project, domain)
        palette = palette or pref(profile, "color.palette")
        wanted = pref(profile, "caption.font")
        if not font and wanted and wanted.lower() in {n.lower() for n in available_fonts()}:
            font = wanted
    layouts = LAYOUTS.get(kind, IMAGE_LAYOUTS)
    if layout == "auto":
        layout = "overlay" if image and "overlay" in layouts else layouts[0]
        if kind == "youtube_cover" and not image:
            layout = "centered"
    if layout not in layouts:
        raise OmniError(f"layout para {kind}: {', '.join(layouts)}")
    family = _pick_font(font)
    title, subtitle, cta = _clean(title), _clean(subtitle), _clean(cta)
    img = _load_image(image) if image else None
    mark = _load_image(logo) if logo else None
    if kind in ("logo", "identity") and not title:
        raise OmniError(f"{kind} precisa de `title` com o nome da marca.")
    if kind not in ("carousel", "infographic") and not (title or subtitle):
        raise OmniError("Informe ao menos `title`.")
    source = img or mark
    base, ground = _image_colors(source) if source else (DEFAULT_BASE, "")
    pal = _palette(base, scheme, palette, ground)
    spec = {"title": title, "subtitle": subtitle, "cta": cta, "image": img, "logo": mark,
            "body": body if isinstance(body, list) else _clean(body)}
    stem = projects.slug(_clean(name) or f"{kind} {title}"[:50] or kind)
    safe = _safe_rect(kind, w, h)
    info = {"kind": kind, "layout": layout, "font": family, "palette": pal}

    if kind == "carousel":
        data = _slide_data(body, title, subtitle, cta)
        canvases = []
        for n, item in enumerate(data, 1):
            cv = Canvas(kind, w, h, safe, family)
            _slide(cv, pal, layout, item, n, len(data), spec, 1 if title else 0)
            canvases.append((cv, f"{stem}_{n:02d}"))
        slides = _emit(canvases, project)
        score = min(s["validation"]["score"] for s in slides)
        return info | {"slides": slides, "path": slides[0]["path"], "png": slides[0]["png"],
                       "validation": {"score": score, "ok": all(s["validation"]["ok"] for s in slides),
                                      "issues": [i | {"slide": n} for n, s in enumerate(slides, 1) for i in s["validation"]["issues"]]}}

    cv = Canvas(kind, w, h, safe, family)
    if kind == "infographic":
        _infographic(cv, pal, layout, spec)
    elif kind == "lower_third":
        _lower_third(cv, pal, layout, spec)
    elif kind == "logo":
        _logo_sheet(cv, pal, title)
    elif kind == "identity":
        _identity(cv, pal, spec)
    else:
        spec["body"] = "\n".join(_clean(b) for b in body) if isinstance(body, list) else _clean(body)
        _compose(cv, pal, layout, spec, scheme)
    canvases = [(cv, stem)]
    if kind == "logo":  # cada conceito também sai isolado, sem fundo, para uso real
        light = _mix(pal["text"], "#FFFFFF", .6)
        dark = pal["bg"] if _ratio(pal["bg"], "#FFFFFF") > _ratio(pal["bg"], "#000000") else pal["text"]
        accent = _on_light(pal["accent"], light, dark)
        on = max(("#FFFFFF", "#0B0B0F"), key=lambda c: _ratio(c, accent))
        for i in range(3):
            one = Canvas("logo_conceito", 1600, 600, (48, 48, 1552, 552), family)
            _logo(one, i, title, 800, 300, 1300, 340, dark, accent, on, f"c{i + 1}")
            canvases.append((one, f"{stem}_conceito{i + 1}"))
    made = _emit(canvases, project)
    out = info | made[0]
    if kind == "logo":
        out["concepts"] = [m | {"name": CONCEPTS[i]} for i, m in enumerate(made[1:])]
    return out


def create_thumbnail(title: str, image: str = "", **options) -> dict:
    """Atalho para miniatura de 1280×720."""
    return create_design("thumbnail", title=title, image=image, **options)


def create_carousel(slides: list, **options) -> dict:
    """Atalho: cada item de `slides` (texto ou {title, text}) vira um slide numerado."""
    return create_design("carousel", body=slides, **options)


def design_variations(params: dict, count: int = 3) -> dict:
    """Variações que mudam layout e esquema de cores."""
    if "kind" not in params:
        raise OmniError("params precisa de `kind` e dos argumentos de create_design.")
    if not 1 <= count <= 8:
        raise OmniError("count deve ficar entre 1 e 8.")
    layouts = LAYOUTS.get(params["kind"], IMAGE_LAYOUTS)
    start = layouts.index(params["layout"]) if params.get("layout") in layouts else 0
    out = []
    for i in range(count):
        options = dict(params) | {"layout": layouts[(start + i) % len(layouts)], "scheme": i}
        options["name"] = f"{params.get('name') or params['kind']} var {i + 1}"
        out.append(create_design(**options))
    return {"variations": out}


# ------------------------------------------------------------------------------------ edição
def _output_beside(p: Path, suffix: str, ext: str) -> Path:
    name = f"{p.stem}{suffix}{ext}"
    try:
        return _free(safe_output(p.with_name(name)))
    except OmniError:
        return _free(safe_output(config().exports_dir / "design" / name))


def edit_design(path_svg: str, changes: dict) -> dict:
    """Altera texto, cor, fonte, tamanho ou posição por id; grava um arquivo novo e revalida.

    changes: {id: {"text", "color", "font", "size", "x", "y"}}.
    """
    p, root = _load_svg(path_svg)
    if not isinstance(changes, dict) or not changes:
        raise OmniError("changes deve ser {id: {text, color, font, size, x, y}}.")
    ids = {e.get("id"): e for e in root.iter() if e.get("id")}
    for element, change in changes.items():
        el = ids.get(element)
        if el is None:
            raise OmniError(f"Elemento '{element}' não existe. Textos: {', '.join(i for i, e in ids.items() if _tag(e) == 'text')}")
        unknown = set(change) - {"text", "color", "font", "size", "x", "y"}
        if unknown:
            raise OmniError(f"Alteração desconhecida: {', '.join(sorted(unknown))}")
        spans = [s for s in el if _tag(s) == "tspan"]
        if "color" in change:
            _set_prop(el, "fill", _hex(_rgb(change["color"])))
            for s in spans:
                _set_prop(s, "fill", None)
        if "font" in change:
            _set_prop(el, "font-family", _pick_font(str(change["font"])))
        if "size" in change:
            _set_prop(el, "font-size", f"{float(change['size']):.2f}px")
        if _tag(el) == "text":
            if {"text", "size", "font"} & set(change):
                _retext(el, spans, change)
                spans = [s for s in el if _tag(s) == "tspan"]
            for axis in ("x", "y"):
                if axis not in change:
                    continue
                first = float((spans[0] if spans else el).get(axis, 0))
                delta = float(change[axis]) - first
                for node in spans or [el]:
                    node.set(axis, f"{float(node.get(axis, 0)) + delta:.2f}")
                if axis == "x":
                    el.attrib.pop("data-ax", None)
        elif "text" in change:
            raise OmniError(f"'{element}' não é um texto.")
        else:
            for axis, attr in (("x", "cx" if _tag(el) == "circle" else "x"), ("y", "cy" if _tag(el) == "circle" else "y")):
                if axis in change:
                    el.set(attr, f"{float(change[axis]):.2f}")
    out = _output_beside(p, "_v2", ".svg")
    with out.open("x", encoding="utf-8") as fh:
        fh.write(_to_text(root))
    png = _output_beside(out, "", ".png")
    check = _validate_many([(out.read_text(encoding="utf-8"), png)])[0]
    return {"path": str(out), "png": str(png), "original": str(p), "validation": {k: check[k] for k in ("score", "ok", "issues")}}


def _retext(el: ET.Element, spans: list[ET.Element], change: dict) -> None:
    """Requebra o texto na mesma caixa, preservando posição e cor de destaque da última linha."""
    style = _style(el)
    size = float((re.match(r"[\d.]+", style.get("font-size", el.get("font-size", "16"))) or ["16"])[0])
    family = style.get("font-family", el.get("font-family", "Roboto")).split(",")[0].strip("'\" ")
    weight = min((400, 500, 700, 900), key=lambda v: abs(v - int({"bold": 700, "normal": 400}.get(
        style.get("font-weight", "400"), style.get("font-weight", "400")))))
    text = _clean(change["text"]) if "text" in change else " ".join("".join(s.itertext()) for s in spans) or "".join(el.itertext())
    maxw = float(el.get("data-maxw") or 0)
    spacing = float(style.get("letter-spacing", "0px")[:-2] or 0)
    lines = _wrap(text, family, weight, size, maxw, spacing) if maxw else None
    if maxw and spans and "size" not in change:  # o bloco não cresce sobre o que está abaixo: reduz a fonte até caber
        while (lines is None or len(lines) > len(spans)) and size > 12:
            size *= .95
            lines = _wrap(text, family, weight, size, maxw, spacing)
        _set_prop(el, "font-size", f"{size:.2f}px")
    lines = lines or text.split("\n")
    first = spans[0] if spans else el
    x, y = first.get("x", el.get("x", "0")), float(first.get("y", el.get("y", "0")))
    accent = spans[-1].get("fill") if spans else None
    lh = float(el.get("data-lh", 1.2))
    el.text = None
    for s in spans:
        el.remove(s)
    used = {f"{el.get('id')}_{i}" for i in range(len(lines))}
    for i, line in enumerate(lines):
        span = ET.SubElement(el, f"{{{NS['svg']}}}tspan", {"id": sorted(used)[i] if len(used) < 10 else f"{el.get('id')}_{i}",
                                                           "x": x, "y": f"{y + i * size * lh:.2f}"})
        span.text = line
        if accent and i == len(lines) - 1 and i:
            span.set("fill", accent)


# ------------------------------------------------------------------------------------ storyboard
def _frame(cv: Canvas, framing: str, x: float, y: float, w: float, h: float, ink: str):
    """Esquema do enquadramento: horizonte e figura no tamanho que o plano pede."""
    figure = {"plano aberto": .32, "plano médio": .82, "close": 1.55, "detalhe": 0}.get(framing, .7)
    horizon = y + h * .68
    cv.path("Quadros", f"M {x} {horizon} h {w}", stroke=ink, sw=2, opacity=1)
    cx = x + w / 2
    if not figure:
        cv.circle("Quadros", cx, y + h / 2, w * .28, ink, .55)
        cv.circle("Quadros", cx, y + h / 2, w * .38, "none", 0, ink, 3)
        return
    head = min(w * .27, h * figure * .11)
    hy = y + h * (.40 if figure < 1 else .45) if figure > .5 else horizon - h * figure * .7
    cv.circle("Quadros", cx, hy, head, ink, .85)
    top = hy + head * 1.15
    half = min(head * 1.9, w * .46)
    bottom = min(y + h, top + h * figure * .55)
    cv.path("Quadros", f"M {cx - half} {bottom} V {top + half * .5} Q {cx - half} {top} {cx} {top} Q {cx + half} {top} "
                       f"{cx + half} {top + half * .5} V {bottom} Z", fill=ink, opacity=.85)


def storyboard_sheet(storyboard: dict, project: str = "") -> dict:
    """Folha de storyboard: um quadro por plano, com enquadramento, duração e texto."""
    shots = storyboard.get("shots") if isinstance(storyboard, dict) else None
    if not shots or len(shots) > 60:
        raise OmniError("O storyboard precisa de 1 a 60 planos em `shots`.")
    res = storyboard.get("resolution") or (1080, 1920)
    tall = res[1] > res[0]
    cols, fw = (min(5, max(3, len(shots))), 320) if tall else (min(3, max(2, len(shots))), 560)
    fh = fw * min(1.8, max(.5, res[1] / res[0]))
    gap, m, header, caption = 40, 72, 170, 290
    rows = math.ceil(len(shots) / cols)
    w, h = int(2 * m + cols * fw + (cols - 1) * gap), int(2 * m + header + rows * (fh + caption) + (rows - 1) * gap)
    cv = Canvas("storyboard", w, h, (m - 8, m - 8, w - m + 8, h - m + 8), _pick_font(""))
    bg, ink, muted, accent = "#F4F3EF", "#17181C", "#55565E", "#B4321F"
    cv.rect("Fundo", 0, 0, w, h, bg, id="fundo")
    head, _ = _fit(cv, [_item("title", _clean(storyboard.get("title")) or "Storyboard", 58, ink, 900, 1.1, 2)], w - 2 * m, 140)
    _draw(cv, head, m, m, w - 2 * m)

    def clip(text: str, size: float, weight: int, lines: int) -> list[str]:
        out = _wrap(text, cv.font, weight, size, fw) or _wrap(" ".join(t[:14] for t in text.split()), cv.font, weight, size, fw) or []
        if len(out) > lines:
            out = out[:lines]
            while out[-1] and _width(out[-1] + "…", cv.font, weight, size) > fw:
                out[-1] = out[-1][:-1]
            out[-1] += "…"
        return out

    small = max(cv.min_size, 24)
    for i, shot in enumerate(shots):
        x = m + (i % cols) * (fw + gap)
        y = m + header + (i // cols) * (fh + caption + gap)
        n = shot.get("shot", i + 1)
        cv.rect("Quadros", x, y, fw, fh, "#DEDCD5", rx=10, id=f"quadro_{i + 1}")
        picture = shot.get("image") or shot.get("thumbnail")
        if picture:
            img = _load_image(picture)
            cv.image("Quadros", _cover(img, fw, fh, _focus(img)), x, y, fw, fh)
        else:
            _frame(cv, str(shot.get("framing", "")), x, y, fw, fh, "#8A887F")
        dur = float(shot.get("end", 0)) - float(shot.get("start", 0))
        ty = y + fh + small * 1.6
        cv.text(f"plano_{i + 1}", [f"Plano {n} · {dur:.1f} s".replace(".", ",")], x, ty, small * 1.15, accent, 900, role="label")
        meta = clip(_clean(f"{shot.get('framing', '')} · {shot.get('movement', '')}".strip(" ·")), small, 500, 2)
        if meta:
            cv.text(f"camera_{i + 1}", meta, x, ty + small * 1.6, small, ink, 500, lh=1.25, maxw=fw, role="label")
        said = _clean(shot.get("text") or shot.get("visual"))
        lines = clip(said, small, 400, 4)
        if lines:
            cv.text(f"fala_{i + 1}", lines, x, ty + small * 4.6, small, muted, 400, lh=1.3, maxw=fw, role="body")
    stem = projects.slug(f"storyboard {_clean(storyboard.get('title'))}"[:50])
    return _emit([(cv, stem)], project)[0] | {"shots": len(shots)}


# ------------------------------------------------------------------------------------ exportação
def _only_layer(root: ET.Element, index: int) -> str:
    doc = copy.deepcopy(root)
    for i, layer in enumerate(_layers(doc)):
        _set_prop(layer, "display", "inline" if i == index else "none")
    return _to_text(doc)


def _ora(root: ET.Element, out: Path, width: int) -> int:
    """OpenRaster: mimetype, stack.xml (topo primeiro), um PNG por camada, imagem mesclada e miniatura."""
    layers = _layers(root)
    if not layers:
        raise OmniError("O SVG não tem camadas do Inkscape; exporte como png ou pdf.")
    with tempfile.TemporaryDirectory(dir=config().cache_dir, prefix="ora-") as tmp:
        t = Path(tmp)
        jobs = [{"svg": _only_layer(root, i), "out": t / f"layer{i}.png", "width": width} for i in range(len(layers))]
        _inkscape(jobs + [{"svg": _to_text(root), "out": t / "merged.png", "width": width}])
        merged = Image.open(t / "merged.png").convert("RGBA")
        thumb = merged.copy()
        thumb.thumbnail((256, 256))
        thumb.save(t / "thumb.png")
        entries = []
        for i in reversed(range(len(layers))):
            label = layers[i].get(f"{{{NS['inkscape']}}}label", f"camada {i + 1}")
            entries.append(f'<layer name={quoteattr(label)} src="data/layer{i}.png" x="0" y="0" opacity="1.0" '
                           'visibility="visible" composite-op="svg:src-over"/>')
        stack = (f'<?xml version="1.0" encoding="UTF-8"?>\n<image version="0.0.5" w="{merged.width}" h="{merged.height}">'
                 f'<stack>{"".join(entries)}</stack></image>\n')
        with zipfile.ZipFile(out, "x", zipfile.ZIP_DEFLATED) as z:
            z.writestr(zipfile.ZipInfo("mimetype"), "image/openraster")
            z.writestr("stack.xml", stack)
            for i in range(len(layers)):
                z.write(t / f"layer{i}.png", f"data/layer{i}.png")
            z.write(t / "merged.png", "mergedimage.png")
            z.write(t / "thumb.png", "Thumbnails/thumbnail.png")
    return len(layers)


def export_design(path_svg: str, fmt: str = "png", scale: float = 1, transparent: bool = False) -> dict:
    """Exporta para png, pdf, jpg, webp, ora (camadas) ou kra (via Krita)."""
    fmt = fmt.lower().lstrip(".")
    if fmt not in ("png", "pdf", "jpg", "webp", "ora", "kra"):
        raise OmniError("fmt: png, pdf, jpg, webp, ora ou kra.")
    if not .1 <= scale <= 8:
        raise OmniError("scale deve ficar entre 0.1 e 8.")
    p, root = _load_svg(path_svg)
    if transparent:
        if fmt == "jpg":
            raise OmniError("JPEG não tem transparência; use png, webp ou ora.")
        for layer in _layers(root):
            if layer.get(f"{{{NS['inkscape']}}}label") == "Fundo":
                root.remove(layer)
    w, h = _size_of(root)
    width = round(w * scale)
    if width * h * scale > 80e6:
        raise OmniError("Saída grande demais; reduza scale.")
    out = _output_beside(p, "" if scale == 1 else f"@{scale:g}x", f".{fmt}")
    info = {"path": str(out), "format": fmt, "size": [width, round(h * scale)]}
    if fmt in ("png", "pdf"):
        _inkscape([{"svg": _to_text(root), "out": out, "type": fmt, "width": width if fmt == "png" else 0}])
    elif fmt in ("jpg", "webp"):
        with tempfile.TemporaryDirectory(dir=config().cache_dir, prefix="export-") as tmp:
            png = Path(tmp) / "a.png"
            _inkscape([{"svg": _to_text(root), "out": png, "width": width}])
            img = Image.open(png).convert("RGBA")
            if fmt == "jpg":
                img = Image.alpha_composite(Image.new("RGBA", img.size, "white"), img).convert("RGB")
            with out.open("xb") as fh:
                img.save(fh, "JPEG" if fmt == "jpg" else "WEBP", quality=93)
    elif fmt == "ora":
        info["layers"] = _ora(root, out, width)
    else:
        with tempfile.TemporaryDirectory(dir=config().cache_dir, prefix="kra-") as tmp:
            ora, kra = Path(tmp) / "a.ora", Path(tmp) / "a.kra"
            info["layers"] = _ora(root, ora, width)
            env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}  # sem tela: não abre janela nem cai no X
            env |= {"QT_QPA_PLATFORM": "offscreen", "XDG_CONFIG_HOME": tmp, "XDG_DATA_HOME": tmp}
            with heavy_slot():
                r = run([tool("krita"), "--export", "--export-filename", str(kra), str(ora)], timeout=120, check=False, env=env)
            if not kra.is_file() or not zipfile.is_zipfile(kra):
                raise OmniError(f"O Krita não gerou o .kra em modo headless (código {r.returncode}). Exporte em ora, "
                                "que o Krita abre com as camadas.")
            shutil.move(kra, out)
    return info
