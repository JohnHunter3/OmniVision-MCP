"""Uma timeline curta com transição, sobreposições, legenda, música e velocidade, exportada em todos os formatos.

otio/edl são lidos por biblioteca ou parser; mlt, kdenlive e pacote são renderizados pelo melt; o .blend é reaberto
em headless. Abrir nas interfaces do Kdenlive e do DaVinci Resolve não é testado aqui.
"""

import ast
import json
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import url2pathname

import numpy as np
import pytest

from omnivision import capabilities, core, host, media, projects, workflow

FRAMES = 54  # 1 s + 2 s a 2x - 0,2 s de transição, a 30 fps


def ff(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True)


def headless(monkeypatch):
    """Sem tela, o MLT desliga o qtblend e grava uma imagem errada sem acusar erro. A 7.30 exige também um DISPLAY."""
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    monkeypatch.setenv("DISPLAY", ":0")


@pytest.fixture(scope="module")
def exported(isolated, tmp_path_factory):
    d = tmp_path_factory.mktemp("formatos")
    for name, color, hz in (("a", "red", 440), ("b", "blue", 880), ("v", "yellow", 0)):
        sound = ["-f", "lavfi", "-i", f"sine={hz}:d=4", "-shortest"] if hz else []
        ff("-f", "lavfi", "-i", f"color={color}:s=320x180:r=30:d=4", *sound, "-pix_fmt", "yuv420p", d / f"{name}.mp4")
    ff("-f", "lavfi", "-i", "color=lime:s=80x80", "-frames:v", "1", d / "o.png")
    ff("-f", "lavfi", "-i", "sine=220:d=6", d / "m.wav")
    pid = projects.create_project("formatos")["project"]
    projects.save_timeline(pid, {
        "width": 320, "height": 180, "fps": 30,
        "video": [{"src": str(d / "a.mp4"), "in": 0, "out": 1, "mute": True},
                  {"src": str(d / "b.mp4"), "in": 0, "out": 2, "speed": 2, "transition": {"type": "dissolve", "duration": .2}}],
        "overlays": [{"src": str(d / "o.png"), "at": .2, "duration": .6, "rect": [.6, .1, .3, .4]},
                     {"src": str(d / "v.mp4"), "at": 1.0, "duration": .5, "rect": [.05, .6, .25, .25]},
                     {"src": "color:#ffffff", "at": 1.0, "duration": .5, "rect": [.7, .7, .2, .2]}],
        "audio": [{"src": str(d / "m.wav"), "role": "music", "gain_db": -12}],
        "captions": {"words": [{"w": "oi", "start": 0, "end": .5}]},
        "markers": [{"t": .5, "name": "gancho"}]})
    formats = ["otio", "edl", "mlt", "kdenlive", "davinci", "pacote", "srt"]
    if capabilities.blender_path():
        formats.append("blender")
    return workflow.export_project(pid, formats)["files"]


def melt(args: list[str]) -> None:
    """Renderiza com o MLT. No macOS sem tela ele às vezes trava ao acaso, com projeto que renderiza na vez seguinte."""
    for left in ((2, 1, 0) if host.MACOS else (0,)):
        try:
            subprocess.run([host.find_program("melt"), *args], check=True, capture_output=True, timeout=120 if left else 300)
            return
        except subprocess.TimeoutExpired:
            if not left:
                raise


def local(ref) -> Path:
    return Path(url2pathname(urlparse(ref.target_url).path))


@pytest.mark.parametrize("fmt", ["otio", "davinci"])
def test_otio_keeps_duration_tracks_markers_and_media(exported, fmt):
    otio = pytest.importorskip("opentimelineio")
    path = exported["davinci"]["otio"] if fmt == "davinci" else exported["otio"]
    t = otio.adapters.read_from_file(path)
    assert t.duration().value == FRAMES
    assert [tr.kind for tr in t.tracks] == ["Video", "Video", "Video", "Audio", "Audio"]
    assert [(m.name, m.marked_range.start_time.value) for m in t.video_tracks()[0].markers] == [("gancho", 15)]
    refs = [c.media_reference for c in t.find_clips()]
    files = [local(r) for r in refs if isinstance(r, otio.schema.ExternalReference)]
    assert files and all(f.is_file() for f in files)
    if fmt == "davinci":  # tudo o que a timeline usa vai na pasta e é importado para o Media Pool
        script = Path(exported["davinci"]["script"]).read_text(encoding="utf-8")
        pool = json.loads(ast.literal_eval(re.search(r"json\.loads\(('.*')\)", script).group(1)))["media"]
        assert {str(f) for f in files} <= set(pool)
        assert all(f.parent == Path(exported["davinci"]["folder"]) / "media" for f in files)


def test_odd_overlap_keeps_transition_inside_the_media(isolated, tmp_path_factory):
    otio = pytest.importorskip("opentimelineio")
    from omnivision import timeline
    d = tmp_path_factory.mktemp("impar")
    tl = timeline.validate({"width": 320, "height": 180, "video": [
        {"src": "color:#ff0000", "duration": 1}, {"src": "color:#0000ff", "duration": 1, "transition": {"duration": 5 / 30}}]})
    timeline.to_otio(tl, d / "t.otio")
    track = otio.adapters.read_from_file(str(d / "t.otio")).video_tracks()[0]
    _, transition, clip = list(track)
    assert transition.in_offset.value == 2 and transition.out_offset.value == 3
    assert transition.in_offset.value <= clip.source_range.start_time.value  # só usa sobra que existe antes do corte


def test_edl_dissolve_does_not_overlap_record_times(exported):
    text = Path(exported["edl"]).read_text(encoding="utf-8")
    tc = r"(\d\d:\d\d:\d\d:\d\d)"
    rows = re.findall(rf"^(\d{{3}})  AX +V +(C|D +\d+) +{tc} {tc} {tc} {tc}$", text, re.M)

    def n(value):
        h, m, s, f = map(int, value.split(":"))
        return ((h * 60 + m) * 60 + s) * 30 + f

    assert [(r[0], r[1].split()[0]) for r in rows] == [("001", "C"), ("002", "C"), ("002", "D")]
    first, cut, dissolve = rows
    assert n(first[5]) == n(cut[4]) == n(cut[5]) == n(dissolve[4]) and n(dissolve[5]) == FRAMES
    assert cut[2] == cut[3] == first[3]  # a dissolução parte de onde o primeiro evento parou
    assert "M2   AX" in text and "gancho" not in text


def tone(path: str, hz: int, length: float) -> float:
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-t", str(length), "-i", path, "-vn", "-ac", "1",
                          "-ar", "8000", "-f", "f32le", "-"], capture_output=True, check=True).stdout
    y = np.frombuffer(raw, "<f4")
    return float(np.abs(np.fft.rfft(y))[round(hz * len(y) / 8000)] / len(y))


@pytest.mark.skipif(not host.find_program("melt"), reason="melt ausente")
@pytest.mark.parametrize("fmt", ["mlt", "kdenlive", "pacote"])
def test_melt_renders_overlay_mute_and_duration(exported, fmt, tmp_path_factory, monkeypatch):
    project = Path(exported[fmt])
    assert ET.parse(project).getroot().get("LC_NUMERIC") == "C"
    if fmt == "pacote":  # fora do lugar original, só com a mídia que foi junto
        moved = tmp_path_factory.mktemp("movido") / "pacote"
        shutil.copytree(project.parent, moved)
        project = moved / project.name
        assert "formatos0/" not in project.read_text(encoding="utf-8")
    out = tmp_path_factory.mktemp("melt") / f"{fmt}.mp4"
    headless(monkeypatch)
    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")  # decimais com vírgula já esconderam a sobreposição
    melt([str(project), "-consumer", f"avformat:{out}", "vcodec=libx264", "acodec=aac"])
    meta = media.get_metadata(str(out))
    assert meta["duration_s"] == pytest.approx(FRAMES / 30, abs=.05) and meta["audio_tracks"]
    frame = media.load_frame(str(out), .4, 320)[0].astype(int)[..., ::-1]  # BGR para RGB
    assert abs(frame[54, 240] - [0, 255, 0]).max() < 40  # sobreposição
    assert abs(frame[150, 20] - [255, 0, 0]).max() < 40  # clipe principal
    assert tone(str(out), 440, .6) < tone(str(out), 220, .6) / 5  # o clipe mudo continua mudo


@pytest.mark.skipif(not host.find_program("melt"), reason="melt ausente")
@pytest.mark.parametrize("fit,focus", [("cover", [0, .5]), ("cover", [1, .5]), ("blur", [.5, .5]), ("contain", [.5, .5])])
def test_kdenlive_keeps_the_framing_of_the_render(isolated, tmp_path, monkeypatch, fit, focus):
    """Antes, cover e blur saíam do Kdenlive com barras pretas no lugar da imagem."""
    from omnivision import kdenlive, quality, render, timeline
    src, project, out = tmp_path / "s.mp4", tmp_path / "p.kdenlive", tmp_path / "k.mp4"
    ff("-f", "lavfi", "-i", "color=red:s=640x360:r=30:d=2", "-vf", "drawbox=x=320:w=320:h=360:color=blue:t=fill",
       "-pix_fmt", "yuv420p", src)
    tl = timeline.validate({"width": 270, "height": 480, "fps": 30,
                            "video": [{"src": str(src), "in": 0, "out": 1, "fit": fit, "focus": focus}]})
    kdenlive.to_kdenlive(tl, project)
    headless(monkeypatch)
    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")
    melt([str(project), "-consumer", f"avformat:{out}", "vcodec=libx264", "an=1"])
    ours = render.render(tl, core.config().exports_dir / f"quadro_{fit}_{focus[0]}.mp4", force_cpu=True)["path"]
    assert quality.fidelity(ours, str(out))["ssim"] > .95
    assert bool(media.load_frame(str(out), .5, 270)[0][10].max() < 30) is (fit == "contain")  # só o contain tem barra


@pytest.mark.skipif(not host.find_program("melt"), reason="melt ausente")
@pytest.mark.parametrize("fit", ["cover", "blur", "contain"])
def test_kdenlive_really_dissolves_both_ways(isolated, tmp_path, monkeypatch, fit):
    """O clipe novo entrava de uma vez: a mistura ficava numa trilha que a composição não mostrava."""
    from omnivision import kdenlive, render, timeline
    clips = []
    for name, color in (("a", "red"), ("b", "blue"), ("c", "yellow")):
        ff("-f", "lavfi", "-i", f"color={color}:s=640x360:r=30:d=3,format=yuv420p", "-colorspace", "bt709", tmp_path / f"{name}.mp4")
        clips.append({"src": str(tmp_path / f"{name}.mp4"), "in": 0.5, "out": 2, "fit": fit} |
                     ({"transition": {"type": "dissolve", "duration": .5}} if clips else {}))
    tl = timeline.validate({"width": 270, "height": 480, "fps": 30, "video": clips})
    project, out = tmp_path / "p.kdenlive", tmp_path / "k.mp4"
    kdenlive.to_kdenlive(tl, project)
    headless(monkeypatch)
    monkeypatch.setenv("LC_ALL", "pt_BR.UTF-8")
    melt([str(project), "-consumer", f"avformat:{out}", "vcodec=libx264", "crf=10", "an=1"])
    ours = render.render(tl, core.config().exports_dir / f"fusao_{fit}.mp4", force_cpu=True)["path"]
    look = lambda p, t, y=240: media.load_frame(str(p), t, 270)[0].astype(int)[y, 135]
    for t in (.5, 1.8, 3.0):  # corpo de cada clipe
        assert abs(look(ours, t) - look(out, t)).max() < 26, t
        assert abs(look(ours, t, 20) - look(out, t, 20)).max() < 60, t  # o tom do fundo desfocado é aproximado
    for t, before, after in ((1.25, .5, 1.8), (2.25, 1.8, 3.0)):  # meio das dissoluções, uma em cada sentido
        mixed = look(out, t)
        assert abs(mixed - look(out, before)).max() > 40 and abs(mixed - look(out, after)).max() > 40, t
        if fit == "cover":  # com fundo próprio são duas camadas mudando de opacidade, e a mistura é só parecida
            assert abs(look(ours, t) - mixed).max() < 26, t


@pytest.mark.skipif(not capabilities.blender_path(), reason="Blender ausente")
def test_blend_reopens_with_media_markers_and_render_colors(exported, tmp_path_factory):
    d = tmp_path_factory.mktemp("blend")
    script = d / "ler.py"
    script.write_text(f'''import bpy, json, os
s = bpy.context.scene
strips = {{t.name: t for t in s.sequence_editor.strips}}
def path(t):
    if t.type == "SOUND": return t.sound.filepath
    if t.type == "IMAGE": return os.path.join(t.directory, t.elements[0].filename)
    return t.filepath
data = {{"end": s.frame_end, "markers": [(m.name, m.frame) for m in s.timeline_markers],
         "channels": sorted(t.channel for t in strips.values()),
         "missing": [n for n, t in strips.items() if t.type in ("MOVIE", "IMAGE", "SOUND") and not os.path.isfile(bpy.path.abspath(path(t)))]}}
open({str(d / "d.json")!r}, "w").write(json.dumps(data))
s.render.image_settings.media_type = "IMAGE"
s.render.image_settings.file_format = "PNG"
s.frame_set(13)
s.render.filepath = {str(d / "f.png")!r}
bpy.ops.render.render(write_still=True)
''', encoding="utf-8")
    subprocess.run([capabilities.blender_path(), "-b", "--factory-startup", exported["blender"], "--python-exit-code", "3",
                    "-P", str(script)], check=True, capture_output=True, timeout=180)
    data = json.loads((d / "d.json").read_text(encoding="utf-8"))
    assert data["end"] == FRAMES and data["markers"] == [["gancho", 16]] and not data["missing"]
    assert data["channels"] == [2, 3, 4, 5, 6, 6, 6, 8]
    frame = media.load_frame(str(d / "f.png"), 0, 320)[0].astype(int)[..., ::-1]
    assert abs(frame[150, 20] - [255, 0, 0]).max() < 20  # AgX lavava o vermelho
    assert abs(frame[54, 196] - [0, 255, 0]).max() < 40 and abs(frame[54, 284] - [0, 255, 0]).max() < 40
    assert abs(frame[95, 240] - [255, 0, 0]).max() < 40  # sobreposição não passa do retângulo


def test_captions_only_in_sidecars(exported):
    assert "oi" in Path(exported["srt"]).read_text(encoding="utf-8")
    assert "oi" in Path(exported["davinci"]["folder"], "legendas.srt").read_text(encoding="utf-8")
    assert ">oi<" not in Path(exported["mlt"]).read_text(encoding="utf-8")
