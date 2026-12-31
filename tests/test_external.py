import subprocess
from pathlib import Path

import numpy as np
import pytest

from omnivision import external
from omnivision.core import OmniError, config

remotion = pytest.mark.skipif(not external.remotion_available(), reason="Remotion/Node/navegador ausentes")
natron = pytest.mark.skipif(not external.natron_available(), reason="Natron (flatpak) ausente")


def pixels(path, width, height, pix="rgb24", args=()):
    """Todos os quadros decodificados: (n, altura, largura, canais)."""
    raw = subprocess.run(["ffmpeg", "-v", "error", *args, "-i", str(path), "-f", "rawvideo", "-pix_fmt", pix, "-"],
                         capture_output=True, check=True, timeout=60).stdout
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 4 if pix == "rgba" else 3)


def ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True, timeout=60)


@pytest.mark.parametrize("template,props,match", [
    ("nada", {}, "Modelo desconhecido"),
    ("title_card", {}, "obrigatória.*title"),
    ("title_card", {"title": "a", "cor": 1}, "desconhecidas"),
    ("title_card", {"title": "a", "accent": "red; rm -rf"}, "#RRGGBB"),
    ("stat_counter", {"value": float("nan"), "label": "x"}, "value"),
    ("captions_pop", {"words": [{"w": "a", "start": 1, "end": 0.5}]}, "end > start"),
    ("captions_pop", {"words": []}, "words"),
])
def test_props_invalidas(template, props, match):
    with pytest.raises(OmniError, match=match):
        external.render_remotion(template, props)


def test_argumentos_e_operacoes_invalidos():
    with pytest.raises(OmniError, match="pares"):
        external.render_remotion("title_card", {"title": "a"}, size=(321, 568))
    with pytest.raises(OmniError, match="fmt"):
        external.render_remotion("title_card", {"title": "a"}, transparent=True, fmt="mp4")
    with pytest.raises(OmniError, match="type"):
        external.compose_natron("x.png", operations=[{"type": "apagar"}])
    with pytest.raises(OmniError, match="desconhecidos"):
        external.compose_natron("x.png", operations=[{"type": "blur", "raio": 1}])
    assert [t["template"] for t in external.list_remotion_templates()] == ["captions_pop", "title_card", "stat_counter"]


def test_inspect_nao_aceita_entidades(isolated, tmp_path):
    bad = tmp_path / "x.ntp"
    bad.write_text('<?xml version="1.0"?><!DOCTYPE a [<!ENTITY b "c">]><a>&b;</a>', encoding="utf-8")
    with pytest.raises(OmniError, match="entidades"):
        external.inspect_natron(str(bad))


@remotion
def test_video_opaco_exato_sem_sobrescrever():
    a = external.render_remotion("stat_counter", {"value": 1234.5, "decimals": 1, "label": "Média"}, 0.4, (320, 568), 25)
    probe = external._probe(Path(a["path"]), count=True)
    assert (probe["width"], probe["height"], probe["fps"], probe["frames"]) == (320, 568, 25, 10)
    before = open(a["path"], "rb").read()
    b = external.render_remotion("stat_counter", {"value": 2, "label": "x"}, 0.2, (320, 568), 25)
    assert b["path"] != a["path"] and open(a["path"], "rb").read() == before


@remotion
@pytest.mark.parametrize("fmt", ["mov", "webm"])
def test_alpha_e_legendas_no_tempo(fmt):
    words = [{"w": "primeira", "start": 0.0, "end": 0.4}, {"w": "OUTRA.", "start": 0.6, "end": 1.0}]
    r = external.render_remotion("captions_pop", {"words": words}, 1.0, (360, 640), 10, transparent=True, fmt=fmt)
    decoder = ["-c:v", "libvpx-vp9"] if fmt == "webm" else []
    frames = pixels(r["path"], 360, 640, "rgba", decoder)
    assert len(frames) == 10
    alpha = frames[..., 3]
    assert alpha[:, :100].max() == 0 and alpha[3].max() == 255  # fundo vazio, texto opaco
    assert 0.005 < (alpha[3] > 0).mean() < 0.3
    assert np.abs(frames[3].astype(int) - frames[8]).mean() > 1  # a legenda mudou


@remotion
def test_texto_hostil_aparece_literal():
    from rapidocr import RapidOCR
    r = external.render_remotion("title_card", {"title": "</script>", "subtitle": "Ação \"é\" ${x} 'já'"}, 2,
                                 (720, 1280), 10, still=1.6)
    read = " ".join(RapidOCR()(r["path"]).txts).replace(" ", "")
    assert "</script>" in read and "${x}" in read and "já" in read.replace("'", "")


@natron
def test_chroma_key_ntp_reabre_e_inspeciona(tmp_path):
    bg, fg = tmp_path / "fundo com espaço.mp4", tmp_path / "frente.png"
    ffmpeg("-f", "lavfi", "-i", "color=0x2040c0:s=320x180:r=25:d=0.6", "-f", "lavfi", "-i", "sine=d=0.6",
           "-pix_fmt", "yuv420p", "-shortest", str(bg))
    ffmpeg("-f", "lavfi", "-i", "color=0x00b140:s=320x180", "-vf", "drawbox=x=130:y=60:w=60:h=60:color=0xd03020:t=fill",
           "-frames:v", "1", str(fg))
    r = external.compose_natron(str(bg), str(fg), [{"type": "chroma_key", "color": "#00B140"}], start=0.2, duration=0.2)
    frames = pixels(r["path"], 320, 180)
    assert len(frames) == r["frames"] == 5
    corner, box = frames[2, 20, 20].astype(int), frames[2, 90, 160].astype(int)
    assert np.abs(corner - pixels(bg, 320, 180)[0, 20, 20]).max() <= 6, corner  # verde saiu, fundo intacto
    assert box[0] > 160 and box[2] < 90, box  # o objeto vermelho ficou
    assert external._probe(Path(r["path"]))["audio"]

    info = external.inspect_natron(r["project_file"])
    merge = next(n for n in info["nodes"] if n["plugin"] == "net.sf.openfx.MergePlugin")
    assert set(merge["inputs"]) == {"A", "B"} and not info["embedded_scripts"]
    assert any(n["plugin"] == "net.sf.openfx.ChromaKeyerPlugin" for n in info["nodes"])
    work = external._scratch("natron")
    reopened = external._run_natron({"mode": "reopen", "project_file": r["project_file"]}, work,
                                    [Path(r["project_file"]).parent], [])
    assert {n["name"] for n in reopened["nodes"]} == {n["name"] for n in info["nodes"]}


@natron
def test_video_retrato_e_fps_diferente(tmp_path):
    bg, fg = tmp_path / "bg.mp4", tmp_path / "fg.mp4"  # 540x960 derrubava o leitor de vídeo do Natron; verde fora do tom exato
    ffmpeg("-f", "lavfi", "-i", "color=0x2040c0:s=540x960:r=30:d=0.4", "-pix_fmt", "yuv420p", str(bg))
    ffmpeg("-f", "lavfi", "-i", "color=0x14a83c:s=540x960:r=15:d=0.4", "-vf", "scale=out_color_matrix=bt709,format=yuv420p",
           "-colorspace", "bt709", str(fg))
    r = external.compose_natron(str(bg), str(fg), [{"type": "chroma_key", "color": "#00B140"}])
    frames = pixels(r["path"], 540, 960)
    assert r["frames"] == len(frames) == 12 and r["fps"] == 30
    assert np.abs(frames[-1, 500, 270].astype(int) - pixels(bg, 540, 960)[0, 500, 270]).max() <= 6
    assert (Path(r["project_file"]).with_suffix("").as_posix() + "_media/foreground") in Path(r["project_file"]).read_text(encoding="utf-8")


@natron
def test_grade_blur_transform_sequencia(tmp_path):
    bg = tmp_path / "base.png"
    ffmpeg("-f", "lavfi", "-i", "color=black:s=200x120", "-vf", "drawbox=x=20:y=20:w=40:h=40:color=0x808080:t=fill",
           "-frames:v", "1", str(bg))
    ops = [{"type": "transform", "x": 100, "y": 40}, {"type": "grade", "gain": [2, 1, 0]}, {"type": "blur", "size": 6}]
    r = external.compose_natron(str(bg), operations=ops, fmt="png")
    image = pixels(next(Path(r["path"]).glob("*.png")), 200, 120)[0].astype(int)
    assert r["frames"] == 1 and image[40, 40].max() < 10  # saiu do lugar original (x + 100, y + 40 para baixo)
    red, green, blue = image[80, 140]
    assert red > green + 30 and green > 80 and blue < 10, image[80, 140]
    assert 10 < image[80, 120, 1] < green - 10  # borda desfocada
    assert str(config().exports_dir) in r["path"]
