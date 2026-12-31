"""Testes reais com o Blender (EEVEE, resolução e quadros mínimos)."""

import json
import subprocess
from pathlib import Path

import cv2
import numpy as np
import pytest

from where import SYSTEM_FILE

from omnivision import blender_scene as bs, host
from omnivision.capabilities import blender_path
from omnivision.core import OmniError

needs_blender = pytest.mark.skipif(not blender_path(), reason="Blender não instalado")
SIZE = [270, 480]


@pytest.fixture(scope="module")
def assets(tmp_path_factory, isolated):
    d = tmp_path_factory.mktemp("cena 3d")
    (d / "logo.svg").write_text('<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100">'
                                '<path fill="#22c1c3" d="M50 5 L95 90 L5 90 Z"/></svg>', encoding="utf-8")
    (d / "tri.obj").write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nv 0 0 1\nf 1 2 3\nf 1 2 4\nf 1 3 4\nf 2 3 4\n", encoding="utf-8")
    img = np.zeros((16, 16, 3), np.uint8)
    img[::2] = (40, 180, 240)
    host.write_image(d / "tex.png", img)
    return d


def scene_spec(assets):
    return {
        "size": SIZE, "fps": 10, "duration": 1.2, "world": {"gradient": ["#404a66", "#101014"]},
        "materials": {"piso": {"base_color": "#777780", "procedural": {"type": "brick", "color2": "#303038", "scale": 2, "bump": 0.3}},
                      "onda": {"base_color": "#d04020", "procedural": {"type": "wave", "color2": "#f0d060", "scale": 2}},
                      "vidro": {"base_color": "#cfe8ff", "transmission": 1, "roughness": 0.05},
                      "foto": {"texture": str(assets / "tex.png")},
                      "luz": {"base_color": "#101010", "emission": "#30ff90", "emission_strength": 0}},
        "objects": [
            {"name": "piso", "type": "plane", "size": 14, "material": "piso", "physics": {"type": "passive"}},
            {"name": "caixa", "type": "cube", "size": 1, "location": [0, 0, 4], "material": "onda", "physics": {"type": "active"}},
            {"name": "bola", "type": "sphere", "size": 1.2, "location": [-2, 0, 1], "material": "vidro"},
            {"name": "anel", "type": "torus", "location": [2, 1, 1.5], "material": "luz",
             "keyframes": [{"time": 0, "rotation": [0, 0, 0], "emission_strength": 0},
                           {"time": 1.2, "rotation": [90, 0, 90], "location": [2, 1, 3], "emission_strength": 8}]},
            {"name": "titulo", "type": "text", "text": "Ação!", "size": 1, "extrude": 0.1, "location": [0, 1, 3],
             "rotation": [90, 0, 0], "material": "foto"},
            {"name": "logo", "type": "svg", "path": str(assets / "logo.svg"), "size": 1.5, "location": [-2, 1, 3], "rotation": [90, 0, 0]},
            {"name": "modelo", "type": "import", "path": str(assets / "tri.obj"), "location": [2.5, -1, 0.6], "size": 1},
            {"name": "fila", "type": "cylinder", "size": 0.3, "location": [-2, -2, 0.2],
             "modifiers": [{"type": "array", "count": 4}, {"type": "bevel"}, {"type": "mirror", "axis": "y"}]},
            {"name": "cone", "type": "cone", "size": 0.25, "location": [0, 0, -5]},
            {"name": "dente", "type": "cube", "size": 0.3, "location": [0, 0, -5], "modifiers": [{"type": "subsurf", "levels": 1}]},
            {"name": "emissor", "type": "plane", "size": 2, "location": [0, 2, 0.5]},
            {"name": "grao", "type": "sphere", "size": 2, "location": [0, 0, -5]},
        ],
        "scatter": [{"surface": "piso", "instance": "cone", "count": 30}],
        "radial": [{"name": "roda", "instance": "dente", "count": 9, "radius": 1.5, "location": [0, 2, 2], "turns": 0.5}],
        "particles": [{"emitter": "emissor", "instance": "grao", "count": 40, "velocity": 3, "size": 0.06}],
        "rigs": [{"name": "braco", "bones": 3, "length": 2, "radius": 0.2, "location": [3, 2, 0]}],
        "camera": {"location": [0, -12, 6], "target": [0, 0, 1.5], "lens": 45, "preset": "orbit", "amount": 30,
                   "dof": {"fstop": 2.8}},
    }


@pytest.fixture(scope="module")
def built(assets):
    if not blender_path():
        pytest.skip("Blender não instalado")
    return bs.create_blender_scene(scene_spec(assets), name="Cena de teste")


def in_blender(blend, code):
    script = Path(blend).with_suffix(".probe.py")
    script.write_text("import bpy, json\nsc = bpy.context.scene\n" + code + "\nprint('PROBE', json.dumps(out))", encoding="utf-8")
    r = subprocess.run([blender_path(), "-b", blend, "--python-exit-code", "3", "-P", str(script)],
                       capture_output=True, text=True, timeout=90, check=True, encoding="utf-8")
    return json.loads(next(line for line in r.stdout.splitlines() if line.startswith("PROBE"))[6:])


@needs_blender
def test_cena_reabre_com_recursos(built):
    info = bs.inspect_blend(built["blend"])
    names = {o["name"] for o in info["objects"]}
    assert {"piso", "caixa", "bola", "anel", "titulo", "logo", "modelo", "fila", "roda", "braco", "braco_pele", "Camera"} <= names
    assert sum(o["type"] == "LIGHT" for o in info["objects"]) == 3
    assert len(info["objects"]) == len(built["objects"]) and info["frame_end"] == 12
    assert not info["missing_files"] and not info["embedded_texts"]
    assert info["armatures"] == [{"name": "braco", "bones": 3}]
    assert {"anel", "braco"} <= {a["object"] for a in info["animation"]}
    assert built["warnings"] == []
    assert host.read_image(built["preview"]).std() > 10


@needs_blender
def test_fisica_instancias_particulas_e_rig(built):
    out = in_blender(built["blend"], """
def state(f):
    sc.frame_set(f)
    deps = bpy.context.evaluated_depsgraph_get()
    inst = {}
    for i in deps.object_instances:
        if i.is_instance:
            inst[i.instance_object.original.name] = inst.get(i.instance_object.original.name, 0) + 1
    pele = bpy.data.objects['braco_pele'].evaluated_get(deps).to_mesh()
    return {"z": bpy.data.objects['caixa'].matrix_world.translation.z, "inst": inst,
            "topo": max((v.co for v in pele.vertices), key=lambda c: c.z)[:]}
out = [state(1), state(12), state(6)]""")
    a, b, meio = out
    assert a["z"] > 3.9 and b["z"] < a["z"] - 1.5  # a caixa caiu (cache assado)
    assert b["inst"]["cone"] >= 15 and b["inst"]["dente"] == 9 and b["inst"]["grao"] > 0
    assert np.abs(np.subtract(a["topo"], meio["topo"])).max() > 0.05


@needs_blender
def test_render_mp4_exato_com_movimento(built):
    r = bs.render_blender(built["blend"], start=1, end=6, samples=4, scale=50)
    assert (r["frames"], r["size"]) == (6, [136, 240])
    cap = cv2.VideoCapture(r["output"])
    frames = []
    while (got := cap.read())[0]:
        frames.append(got[1].astype(int))
    assert len(frames) == 6 and np.abs(frames[-1] - frames[0]).mean() > 1
    again = bs.render_blender(built["blend"], still=3, samples=4, scale=50, fmt="png")
    other = bs.render_blender(built["blend"], still=3, samples=4, scale=50, fmt="png")
    assert again["output"] != other["output"] and Path(again["output"]).is_file()


@needs_blender
def test_exporta_glb_reaberto(built):
    r = bs.export_scene(built["blend"], "glb")
    assert r["reopened"]["meshes"] >= 10 and Path(r["output"]).stat().st_size > 1000


@needs_blender
def test_motion_graphics_com_alfa(isolated):
    r = bs.create_motion_graphics("lower_third", "Ana Conceição", "Direção", duration=0.5, size=(270, 480), transparent=True)
    png = host.read_image(r["preview"], cv2.IMREAD_UNCHANGED)
    assert png.shape[2] == 4 and png[..., 3].min() == 0 and png[..., 3].max() == 255
    video = bs.render_blender(r["blend"], fmt="webm_alpha", samples=4)
    raw = subprocess.run(["ffmpeg", "-v", "error", "-c:v", "libvpx-vp9", "-i", video["output"], "-vf", "alphaextract",
                          "-f", "rawvideo", "-pix_fmt", "gray", "-"], capture_output=True, check=True).stdout
    alpha = np.frombuffer(raw, np.uint8).reshape(-1, 480, 270)
    assert len(alpha) == video["frames"] == 15 and alpha.min() < 10 and alpha.max() > 245


@needs_blender
def test_contador_anima_e_projeto(isolated):
    from omnivision import projects
    projects.create_project("Teste 3D")
    r = bs.create_motion_graphics("counter", "R$ 98,5", duration=1, size=(270, 480), project="Teste 3D")
    assert Path(r["blend"]).parent.name == "editable" and Path(r["preview"]).parent.name == "previews"
    shots = [host.read_image(bs.render_blender(r["blend"], still=f, samples=2)["output"]).astype(int) for f in (6, 30)]
    assert np.abs(shots[0] - shots[1]).mean() > 0.3


@pytest.mark.parametrize("kind", bs.KINDS)
def test_specs_de_motion_sao_validas(kind, assets):
    text = {"logo_3d": str(assets / "logo.svg"), "counter": "98%"}.get(kind, "Um título de teste bem longo para quebrar")
    spec = bs.motion_spec(kind, text, "legenda", [{"label": "a", "value": 2}] if kind == "bar_chart" else None)
    assert bs.validate_spec(spec)["objects"]


@pytest.mark.parametrize("spec, trecho", [
    ({"objetos": []}, "Campo desconhecido em 'spec'"),
    ({"objects": [{"type": "piramide"}]}, "objects[0].type"),
    ({"size": [8000, 100]}, "size"),
    ({"duration": 500, "fps": 60}, "limite"),
    ({"objects": [{"type": "cube", "material": "nada"}]}, "material"),
    ({"objects": [{"type": "cube", "location": [1, 2]}]}, "location"),
    ({"objects": [{"type": "cube"}], "particles": [{"emitter": "cube1", "count": 10**6}]}, "particles[0].count"),
    ({"materials": {"m": {"base_color": "vermelho"}}}, "base_color"),
    ({"objects": [{"type": "import", "path": SYSTEM_FILE}]}, "autorizados"),
    ({"world": {"hdri": "https://exemplo.invalido/a.hdr"}}, "URL"),
])
def test_erros_de_validacao(spec, trecho, isolated):
    with pytest.raises(OmniError) as e:
        bs.validate_spec(spec)
    assert trecho in str(e.value)


def test_modelo_que_aponta_para_fora(assets):
    (assets / "mau.gltf").write_text(json.dumps({"asset": {"version": "2.0"}, "buffers": [{"uri": "../../segredo.bin"}]}), encoding="utf-8")
    with pytest.raises(OmniError, match="fora da própria pasta"):
        bs.validate_spec({"objects": [{"type": "import", "path": str(assets / "mau.gltf")}]})
    with pytest.raises(OmniError, match="kind"):
        bs.create_motion_graphics("explosao")
