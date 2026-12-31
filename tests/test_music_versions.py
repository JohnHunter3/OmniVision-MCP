"""Versões comparáveis de música original: preservação do que não foi pedido, verificações medidas e ficha em branco."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from omnivision import music_studio as ms
from omnivision.core import OmniError

BRIEF = {"genre": "emo trap", "intention": "melancólico", "bars": 16, "seed": 5, "locked_roles": ["808"]}


@pytest.fixture(scope="module")
def base(isolated):
    return ms.music_version(BRIEF)


def _plan(version: dict) -> dict:
    return json.loads(Path(version["plan"]).read_text(encoding="utf-8"))


def test_new_version_passes_the_fixed_checks_and_leaves_listening_open(base):
    assert all(base["checks"].values()), base["checks"]
    plan = _plan(base)
    assert plan["human_listening"] == {"status": "pendente", "scores": None} and plan["not_interpreted"] == ["intention"]
    assert set(base["stems"]) == set(plan["tracks"]) and all(Path(p).is_file() for p in base["stems"].values())
    assert Path(base["midi"]).read_bytes()[:4] == b"MThd"
    assert ms.music_version(BRIEF)["id"] == base["id"]


def test_edit_changes_only_the_asked_cells(base):
    out = ms.music_version(parent=base["plan"], edits=[{"op": "regenerate", "role": "melodia", "section": "Tema B", "seed": 9},
                                                       {"op": "velocity", "role": "harmonia", "section": "Tema A", "factor": 0.6}])
    before, after = _plan(base), _plan(out)
    assert out["parent"] == base["id"] != out["id"] and out["changed"] == ["harmonia/Tema A", "melodia/Tema B"]
    assert out["checks"]["untouched_preserved"]
    assert {k: before[k] for k in ("seed", "bpm", "key", "progression", "sections")} == {k: after[k] for k in ("seed", "bpm", "key", "progression", "sections")}
    for role in set(before["tracks"]) - {"melodia", "harmonia"}:
        assert before["tracks"][role] == after["tracks"][role]


def test_timbre_changes_sound_but_no_note(base):
    out = ms.music_version(parent=base["plan"], edits=[{"op": "timbre", "role": "harmonia", "timbre": "suave"}])
    assert _plan(out)["tracks"] == _plan(base)["tracks"]
    assert Path(out["stems"]["harmonia"]).read_bytes() != Path(base["stems"]["harmonia"]).read_bytes()


@pytest.mark.parametrize("edit, message", [
    ({"op": "mute", "role": "808"}, "travado"), ({"op": "mute", "role": "flauta"}, "não existe"),
    ({"op": "mute", "role": "pad", "section": "Refrão"}, "Seção"), ({"op": "regenerate", "role": "pad"}, "seed"),
    ({"op": "apagar", "role": "pad"}, "edit.op"), ({"op": "octave", "role": "bateria", "shift": 1}, "shift")])
def test_refused_edits(base, edit, message):
    with pytest.raises(OmniError, match=message):
        ms.music_version(parent=base["plan"], edits=[edit])


def test_bad_brief_and_tampered_plan_are_refused(base):
    with pytest.raises(OmniError, match="desconhecidos"):
        ms.music_version({"genre": "emo trap", "artista": "x"})
    plan = _plan(base)
    plan["tracks"]["pad"] = [[0, 1, 500, 90]]
    bad = Path(base["plan"]).with_name("ruim.json")
    bad.write_text(json.dumps(plan), encoding="utf-8")
    with pytest.raises(OmniError, match="inválido"):
        ms.music_version(parent=str(bad), edits=[{"op": "mute", "role": "pad"}])


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg ausente")
def test_listening_sheet_is_blind_level_matched_and_blank(base):
    other = ms.music_version(parent=base["plan"], edits=[{"op": "mute", "role": "pad"}])
    out = ms.music_listening_sheet(base["plan"], other["plan"])
    folder = Path(out["folder"])
    assert out["level_match"]["ok"] and out["human_listening"] == "pendente"
    sheet = (folder / "FICHA.md").read_text(encoding="utf-8")
    assert "| Espaço para voz | | |" in sheet and base["id"] not in sheet and other["id"] not in sheet
    assert {v["id"] for v in json.loads((folder / "gabarito.json").read_text(encoding="utf-8")).values()} == {base["id"], other["id"]}
    with pytest.raises(OmniError, match="iguais"):
        ms.music_listening_sheet(base["plan"], base["plan"])
