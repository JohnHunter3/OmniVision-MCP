import json
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from omnivision import design
from omnivision.core import OmniError

INK = "{http://www.inkscape.org/namespaces/inkscape}"
LONG = "Introdução à produção audiovisual: iluminação, captação de áudio e edição não linear para órgãos públicos"
BODY = [{"label": "Edição", "value": 14}, {"label": "Gravação", "value": 7}, {"label": "Publicação", "value": 3.5}]


@pytest.fixture(scope="module")
def photo(tmp_path_factory):
    img = Image.new("RGB", (900, 700), (30, 50, 110))
    d = ImageDraw.Draw(img)
    d.ellipse([500, 120, 760, 380], fill=(250, 200, 120))
    d.polygon([(0, 700), (300, 350), (600, 700)], fill=(230, 235, 240))
    p = tmp_path_factory.mktemp("design") / "foto ação.jpg"
    img.save(p)
    return str(p)


def layers(path):
    return [g.get(INK + "label") for g in ET.parse(path).getroot() if g.get(INK + "groupmode") == "layer"]


def check(r, size):
    assert Image.open(r["png"]).size == size
    assert layers(r["path"])[0] in ("Fundo", "Sombra") and {"Textos", "Marca"} & set(layers(r["path"]))
    assert r["validation"]["ok"], r["validation"]["issues"]
    assert r["validation"]["score"] >= 90, r["validation"]["issues"]


@pytest.mark.parametrize("kind,layout", [("thumbnail", "overlay"), ("youtube_cover", "split"), ("story", "bottom"),
                                          ("post", "split"), ("square", "centered"), ("banner", "overlay")])
def test_image_kinds_with_long_text(photo, kind, layout):
    r = design.create_design(kind, title=LONG[:60] if kind == "thumbnail" else LONG, subtitle="Três encontros, às 19h",
                             cta="Inscreva-se já", image=photo, logo=photo if kind == "post" else "", layout=layout)
    check(r, design.KINDS[kind])
    m = design.validate_design(r["path"])
    assert m["texts"] and all(t["contrast"] >= t["required_contrast"] for t in m["texts"])
    words = " ".join(t["text"] for t in m["texts"]).lower()
    assert "inscreva-se já" in words and ("iluminação" in words or kind == "thumbnail")


def test_other_kinds():
    check(design.create_design("lower_third", title="Conceição Araújo", subtitle="Diretora de fotografia"), (1920, 1080))
    check(design.create_design("identity", title="Estúdio Maré"), (1600, 2300))
    logo = design.create_design("logo", title="Estúdio Maré")
    check(logo, (1600, 1800))
    assert len(logo["concepts"]) == 3 and len({Path(c["path"]).read_text(encoding="utf-8") for c in logo["concepts"]}) == 3
    assert Image.open(logo["concepts"][0]["png"]).getpixel((2, 2))[3] == 0


def test_lower_third_is_transparent_and_never_overwrites():
    a = design.create_design("lower_third", title="Ana", layout="pill")
    before = Path(a["path"]).read_bytes()
    b = design.create_design("lower_third", title="Ana", layout="pill")
    assert a["path"] != b["path"] and Path(a["path"]).read_bytes() == before
    img = Image.open(a["png"])
    assert img.mode == "RGBA" and img.getpixel((1500, 200))[3] == 0 and np.asarray(img)[..., 3].max() > 200


def test_carousel_numbering():
    r = design.create_carousel([{"title": "Áudio", "text": "Trate o ruído."}, "Corte no ritmo"], title="Dois erros", cta="Salve")
    assert len(r["slides"]) == 3 and r["validation"]["ok"], r["validation"]["issues"]
    for n, s in enumerate(r["slides"], 1):
        assert f">{n} / 3<" in Path(s["path"]).read_text(encoding="utf-8")


def test_infographic_is_proportional_and_checked(tmp_path):
    for layout, axis in (("bars", "width"), ("columns", "height")):
        r = design.create_design("infographic", title="Horas por vídeo", body=BODY, layout=layout)
        check(r, (1080, 1350))
        bars = [e for e in ET.parse(r["path"]).getroot().iter() if e.get("data-value")]
        ratios = [float(e.get(axis)) / float(e.get("data-value")) for e in bars]
        assert len(bars) == 3 and max(ratios) - min(ratios) < .01
    tree = ET.parse(r["path"])
    next(e for e in tree.getroot().iter() if e.get("id") == "bar_1").set("height", "5")
    tree.write(tmp_path / "torto.svg")
    assert "grafico_desproporcional" in {i["code"] for i in design.validate_design(str(tmp_path / "torto.svg"))["issues"]}


def test_validate_finds_planted_defects(tmp_path):
    bad = tmp_path / "ruim.svg"
    bad.write_text("""<svg xmlns="http://www.w3.org/2000/svg" width="800" height="600" viewBox="0 0 800 600">
<rect width="800" height="600" fill="#777777"/>
<text id="fora" x="650" y="100" font-family="Roboto" font-size="60" fill="#000">Saiu da tela</text>
<text id="fraco" x="50" y="200" font-family="DejaVu Sans" font-size="30" fill="#808080">Quase invisível</text>
<text id="a" x="50" y="400" font-family="Noto Sans" font-size="50" fill="#fff">Primeiro texto</text>
<text id="b" x="90" y="410" font-family="Noto Sans" font-size="50" fill="#000">Segundo texto</text>
<text id="mini" x="50" y="500" font-family="Roboto" font-size="7" fill="#000">miúdo</text>
<text id="coberto" x="300" y="550" font-family="Roboto" font-size="40" fill="#fff">escondido</text>
<rect x="280" y="500" width="300" height="70" fill="#222"/></svg>""", encoding="utf-8")
    r = design.validate_design(str(bad))
    found = {(i["code"], i["element"]) for i in r["issues"]}
    assert {("texto_fora_da_tela", "fora"), ("contraste_baixo", "fraco"), ("sobreposicao", "a"), ("texto_pequeno", "mini"),
            ("texto_oculto", "coberto"), ("muitas_fontes", "")} <= found, r["issues"]
    assert not r["ok"] and r["score"] < 40 and all(i["fix"] for i in r["issues"])


def test_text_is_escaped_and_unsafe_svg_rejected(tmp_path, photo):
    r = design.create_design("square", title="<script>alert(1)</script> & \"aspas\"")
    svg = Path(r["path"]).read_text(encoding="utf-8")
    assert "<script" not in svg and "&lt;script&gt;" in svg and "&amp;" in svg
    for i, bad in enumerate(("<script/>", '<image href="http://exemplo.invalid/a.png"/>', '<image href="/etc/passwd"/>',
                             '<rect style="fill:url(http://exemplo.invalid/x)"/>')):
        p = tmp_path / f"{i}.svg"
        p.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 9 9">{bad}</svg>', encoding="utf-8")
        with pytest.raises(OmniError):
            design.validate_design(str(p))
    for kwargs in ({"font": "Fonte Inexistente"}, {"layout": "xyz"}, {"image": "http://exemplo.invalid/a.png"},
                   {"title": "palavra " * 900}):
        with pytest.raises(OmniError):
            design.create_design("square", **({"title": "Oi"} | kwargs))


def test_edit_keeps_original_and_exports_layers(photo, tmp_path):
    r = design.create_design("post", title="Título original", cta="Ver", image=photo)
    before = Path(r["path"]).read_bytes()
    e = design.edit_design(r["path"], {"title": {"text": "Novo título com acentuação", "color": "#FFEE00"}})
    assert e["path"] != r["path"] and Path(r["path"]).read_bytes() == before and e["validation"]["ok"], e["validation"]
    assert "acentuação" in Path(e["path"]).read_text(encoding="utf-8") and "#FFEE00" in Path(e["path"]).read_text(encoding="utf-8")
    with pytest.raises(OmniError):
        design.edit_design(r["path"], {"nao_existe": {"text": "x"}})
    ora = design.export_design(r["path"], "ora", scale=.5)
    with zipfile.ZipFile(ora["path"]) as z:
        assert z.namelist()[0] == "mimetype" and z.read("mimetype") == b"image/openraster"
        stack = ET.fromstring(z.read("stack.xml"))
        names = [x.get("name") for x in stack.iter("layer")]
        assert names == layers(r["path"])[::-1] and len(names) == ora["layers"] >= 4
        assert {"mergedimage.png", "Thumbnails/thumbnail.png"} <= set(z.namelist())
        assert Image.open(z.open("data/layer0.png")).size == (540, 675)
    for fmt in ("jpg", "webp"):
        assert Image.open(design.export_design(r["path"], fmt)["path"]).size == (1080, 1350)
    assert Path(design.export_design(r["path"], "pdf")["path"]).read_bytes().startswith(b"%PDF")
    clear = design.export_design(r["path"], "png", transparent=True)
    assert clear["path"] != r["png"]


def test_variations_and_storyboard_in_project():
    v = design.design_variations({"kind": "square", "title": "Mesma mensagem"}, 3)["variations"]
    assert len({x["layout"] for x in v}) == 3 and len({json.dumps(x["palette"]) for x in v}) == 3
    from omnivision import projects
    projects.create_project("Peças de Teste")
    shots = [{"shot": i + 1, "start": i * 2, "end": i * 2 + 2, "framing": f, "movement": "câmera fixa", "text": LONG}
             for i, f in enumerate(["close", "plano médio", "detalhe", "plano aberto"])]
    s = design.storyboard_sheet({"title": "Vídeo", "shots": shots}, project="Peças de Teste")
    assert s["shots"] == 4 and s["validation"]["ok"], s["validation"]["issues"]
    assert "/Projects/pecas-de-teste/editable/" in Path(s["path"]).as_posix() and Path(s["png"]).is_file()
    from omnivision import memory
    memory.learn_preference("color.palette", ["#102030", "#FFFFFF", "#FF8800"], project="Peças de Teste")
    own = design.create_design("square", title="Com preferências", project="Peças de Teste")
    assert own["palette"]["bg"] == "#102030" and "/exports/" in Path(own["png"]).as_posix()
