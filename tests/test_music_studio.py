"""Composição por gênero, MIDI e projeto REAPER real (via SONORA)."""

import os

import pytest

from omnivision import audio, music_studio as ms
from omnivision.core import OmniError

pytestmark = pytest.mark.skipif(not ms.available(), reason="SONORA não instalado")


def test_the_18_genres_have_recipes():
    want = {"emo trap", "trap", "drill", "boom bap", "r&b", "hip-hop", "funk brasileiro", "phonk", "rock alternativo", "pop", "eletronica", "lo-fi",
            "cinematografica", "ambient", "orquestral", "synthwave", "house", "techno"}
    g = ms.list_genres()["with_recipe"]
    assert want == set(g) and all(v["roles"] for v in g.values())
    p = ms.genre_profile("techno")
    assert p["profile"]["bpm"] and len(p["recipe"]["progressions"]) == 2


@pytest.mark.parametrize("genre", ["lo-fi", "house", "orquestral"])
def test_midi_is_repeatable_and_varies_with_seed(genre):
    a, b, c = (ms.generate_midi(genre, bars=8, seed=s) for s in (4, 4, 5))
    data = [open(x["midi"], "rb").read() for x in (a, b, c)]
    assert data[0] == data[1] != data[2] and a["midi"] != b["midi"] and data[0][:4] == b"MThd"
    assert sum(a["tracks"].values()) == a["notes"] > 60 and a["bars"] == 8


def test_clear_errors():
    for bad in ({"genre": "genero que nao existe"}, {"genre": "pop", "bpm": 500}, {"genre": "pop", "key": "H"}, {"genre": "pop", "mode": "x"},
                {"genre": "pop", "progression": "Zm7"}):
        with pytest.raises(OmniError):
            ms.generate_midi(**bad)
    with pytest.raises(OmniError):
        ms.create_music_project("pop", tracks=[{"name": "a", "notes": [[0, -1, 60, 90]]}])


def test_catalog_says_what_was_really_checked():
    r = ms.plugin_catalog(category="808", limit=5)
    assert r["total"] > 0 and len(r["items"]) <= 5
    assert all(x["availability"] and x["name"] and "file_found" in x for x in r["items"])


@pytest.mark.skipif(os.environ.get("OMNIVISION_NO_REAPER") == "1", reason="REAPER desligado para o teste")
def test_reaper_project_opens_sounds_and_keeps_history():
    used = ms.config().music_studio_dir / "_tools/usados.json"
    before = used.read_bytes() if used.exists() else b""
    notes = [[i, .9, n, 90] for i, n in enumerate((60, 64, 67, 72, 67, 64, 60, 60))]
    r = ms.create_music_project("pop", title="teste tecnico", bpm=120, mix=False, master=False, tracks=[
        {"name": "Piano", "role": "harmonia", "query": "piano claro", "notes": notes}, {"name": "Grave", "role": "baixo", "query": "baixo redondo", "notes": [[0, 4, 36, 90], [4, 4, 43, 90]]}])
    q = {t["nome"]: t for t in ms.inspect_reaper(r["project"])["tracks"]}
    assert q["Piano"]["itens"][0]["notas"] == 8 and q["Grave"]["itens"][0]["notas"] == 2 and not any(f["offline"] for t in q.values() for f in t["fx"])
    wav = ms.render_reaper(r["project"])["files"][0]
    assert audio.loudness(wav)["integrated_lufs"] > -45
    assert (used.read_bytes() if used.exists() else b"") == before  # sem register=True o histórico do estúdio não muda
