"""Sequência parametrizada: dados do projeto, cache por cena, alfa conferido e limites."""

import json
from pathlib import Path

import pytest

from omnivision import blender_scene as bs
from omnivision import projects
from omnivision.capabilities import blender_path
from omnivision.core import OmniError

needs_blender = pytest.mark.skipif(not blender_path(), reason="Blender não instalado")


def test_virgula_fica_no_numero_final(isolated):
    spec = bs.motion_spec("counter", "R$ 4,80", duration=2)
    texts = [o["text"] for o in spec["objects"] if o["name"].startswith("contador")]
    assert texts[0] == "R$ 0,00" and texts[-1] == "R$ 4,80" and not any("." in t for t in texts)
    spans = [o["visible"] for o in bs.validate_spec(spec)["objects"] if o["name"].startswith("contador")]
    assert spans[0][0] == 1 and spans[-1][1] == 60 and all(a[1] >= b[0] - 1 for a, b in zip(spans, spans[1:]))


def test_posicao_e_dados(isolated):
    base = bs._sequence_spec({"kind": "title_3d", "text": "{nome}"}, 0, {"nome": "Ana"}, None, (270, 480), (0, 0), False)
    moved = bs._sequence_spec({"kind": "title_3d", "text": "{nome}", "position": [0.1, 0.1]}, 0, {"nome": "Ana"},
                              None, (270, 480), (0, 0), False)
    assert base["objects"][0]["text"] == "Ana"
    assert moved["camera"]["location"][0] == pytest.approx(base["camera"]["location"][0] - 1)
    assert moved["camera"]["target"][2] > base["camera"]["target"][2]
    assert bs._fill([{"label": "A", "value": "{v.x}"}], {"v": {"x": 3}}, "i") == [{"label": "A", "value": 3}]


@pytest.mark.parametrize("kwargs, message", [
    ({"scenes": []}, "scenes"),
    ({"scenes": [{"kind": "title_3d", "text": "{falta}"}]}, "falta"),
    ({"scenes": [{"kind": "title_3d", "text": "a"}], "position": (0.9, 0)}, "position"),
    ({"scenes": [{"kind": "title_3d", "text": "a"}], "fmt": "gif"}, "fmt"),
    ({"scenes": [{"kind": "title_3d", "text": "a", "duration": 60}] * 3}, "limite"),
])
def test_recusa_antes_de_renderizar(isolated, kwargs, message):
    with pytest.raises(OmniError, match=message):
        bs.motion_sequence(**kwargs)


@needs_blender
def test_sequencia_reaproveita_so_o_que_nao_mudou(isolated):
    projects.create_project("Vinheta teste", brief={"preco": "R$ 4,80"})
    scenes = [{"kind": "title_3d", "text": "Oferta", "duration": 0.6}, {"kind": "counter", "text": "{preco}", "duration": 0.6}]
    args = {"size": (180, 320), "fmt": "webm_alpha", "project": "Vinheta teste", "samples": 2}
    first = bs.motion_sequence(scenes, **args)
    assert first["reused"] == [False, False] and first["frames"] == 36 and first["duration"] == 1.2
    assert min(s["alpha"][0] for s in first["checked"]) < 10 and max(s["alpha"][1] for s in first["checked"]) > 245
    again = bs.motion_sequence(scenes, **args)
    changed = bs.motion_sequence([scenes[0], scenes[1] | {"duration": 0.8}], **args)
    assert again["reused"] == [True, True] and changed["reused"] == [True, False] and changed["frames"] == 42
    assert len({first["output"], again["output"], changed["output"]}) == 3
    assert all(Path(p).is_file() for p in changed["blends"])
    assert json.dumps(changed)
