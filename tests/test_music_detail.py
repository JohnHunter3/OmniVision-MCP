"""Andamento variável, melodia, transientes, MIDI e faixa dinâmica do vídeo, contra valores conhecidos."""

import subprocess

import numpy as np
import pytest
import soundfile as sf

from omnivision import color, music
from omnivision.core import OmniError
from omnivision.media import get_metadata

SR = 44100


def click(y, t, f, n=0.05, amp=.8):
    i, k = int(t * SR), int(n * SR)
    x = np.arange(k) / SR
    y[i:i + k] += amp * np.sin(2 * np.pi * f * x) * np.exp(-x * 60)


@pytest.fixture(scope="module")
def changing(tmp_path_factory):
    """24 batidas a 100 BPM e 32 a 130 BPM."""
    f = tmp_path_factory.mktemp("andamento") / "muda.wav"
    times = [i * .6 for i in range(24)]
    change = times[-1] + .6
    times += [change + i * 60 / 130 for i in range(32)]
    y = np.random.default_rng(0).normal(0, .001, int((times[-1] + 1) * SR))
    for k, t in enumerate(times):
        click(y, t, 70 if k % 2 == 0 else 1800, .09)
    sf.write(f, y, SR)
    return str(f), change


@pytest.fixture(scope="module")
def tune(tmp_path_factory):
    f = tmp_path_factory.mktemp("melodia") / "tema.wav"
    notes = [(0.5, .4, 60), (1.0, .4, 64), (1.5, .4, 67), (2.0, .9, 72), (3.2, .4, 67), (3.7, .4, 67), (4.2, 1.0, 65)]
    y = np.zeros(6 * SR)
    for t, d, m in notes:
        x = np.arange(int(d * SR)) / SR
        env = np.minimum(1, np.minimum(x / .01, (d - x) / .03)) * np.exp(-x * .8)
        hz = 440 * 2 ** ((m - 69) / 12)
        y[int(t * SR):int(t * SR) + len(x)] += .4 * env * sum(np.sin(2 * np.pi * hz * h * x) / h for h in (1, 2, 3))
    sf.write(f, y, SR)
    return str(f), notes


def test_tempo_change_is_found_where_it_happens(changing):
    path, change = changing
    m = music.analyze_music_detail(path)
    assert m["variable_tempo"] and len(m["tempo_map"]) == 2, m["tempo_map"]
    a, b = m["tempo_map"]
    assert abs(a["bpm"] - 100) < 1.5 and abs(b["bpm"] - 130) < 2 and abs(b["start"] - change) < 1.3


def test_steady_song_is_not_called_variable(media):
    m = music.analyze_music_detail(media["music"])
    assert not m["variable_tempo"] and len(m["tempo_map"]) == 1 and abs(m["tempo_map"][0]["bpm"] - 120) < 1


def test_melody_notes_and_midi_match(tune):
    mido = pytest.importorskip("mido")
    path, notes = tune
    got = music.analyze_music_detail(path)["melody"]
    assert [n["midi"] for n in got] == [n[2] for n in notes]
    assert max(abs(g["start"] - n[0]) for g, n in zip(got, notes)) < .08
    r = music.melody_to_midi(path)
    at, on = 0.0, []
    for msg in mido.MidiFile(r["midi"]):
        at += msg.time
        if msg.type == "note_on" and msg.velocity:
            on.append((round(at, 2), msg.note))
    assert [n for _, n in on] == [n[2] for n in notes] and max(abs(a - n[0]) for (a, _), n in zip(on, notes)) < .08


def test_midi_follows_the_tempo_map(tmp_path):
    mido = pytest.importorskip("mido")
    f = tmp_path / "x.mid"
    music._midi(f, 100, [(1.0, 1.5, [60]), (20.0, 20.5, [62])], [(0.0, 100), (12.0, 130)])
    at, on = 0.0, []
    for msg in mido.MidiFile(f):
        at += msg.time
        if msg.type == "note_on":
            on.append(at)
    assert abs(on[0] - 1) < .01 and abs(on[1] - 20) < .01


def test_transients_have_time_and_band(changing):
    path, _ = changing
    hits = music.analyze_music_detail(path)["transients"]
    first = [min(hits, key=lambda h: abs(h["time"] - t)) for t in (.6, 1.2, 1.8, 2.4)]
    assert all(abs(h["time"] - t) < .05 for h, t in zip(first, (.6, 1.2, 1.8, 2.4)))
    assert {h["band"] for h in first[1::2]} == {"grave"} and "grave" not in {h["band"] for h in first[::2]}


def test_white_lands_on_203_nits_and_converts_back(tmp_path_factory):
    src = tmp_path_factory.mktemp("hdr") / "branco.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=white:s=320x240:d=0.5:r=24", "-pix_fmt", "yuv420p", str(src)], check=True)
    up = color.convert_dynamic_range(str(src), "hdr10")
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", up["path"], "-frames:v", "1", "-vf", "extractplanes=y", "-f", "rawvideo", "-"], capture_output=True, check=True).stdout
    level = np.frombuffer(raw, "<u2").mean()
    assert abs(level - 573) < 12  # branco SDR em 203 nits na curva PQ (BT.2408)
    v = get_metadata(up["path"])["video"]
    assert v["dynamic_range"] == "HDR" and up["after"]["pix_fmt"] == "yuv420p10le"
    with pytest.raises(OmniError, match="já é HDR"):
        color.convert_dynamic_range(up["path"], "hlg")
    down = color.convert_dynamic_range(up["path"], "sdr")
    assert down["after"]["dynamic_range"] == "SDR"


def test_first_use_by_many_processes_keeps_compiled_cache_healthy(tmp_path, media):
    """Instalação nova com vários clientes abertos: todos compilam o numba no primeiro uso."""
    import os
    import subprocess
    import sys
    env = os.environ | {"XDG_CACHE_HOME": str(tmp_path), "NUMBA_CACHE_DIR": str(tmp_path / "numba")}
    code = "import sys; from omnivision.music import analyze_music; print(analyze_music(sys.argv[1])['tempo']['bpm'] > 0)"
    logs = []  # o motivo de uma falha rara precisa aparecer na mensagem do teste

    def run(src):
        logs.append(tmp_path / f"erro{len(logs)}.txt")
        with logs[-1].open("w", encoding="utf-8") as err:
            return subprocess.Popen([sys.executable, "-c", code, str(src)], env=env, stdout=subprocess.PIPE, stderr=err, text=True, encoding="utf-8")
    first = [run(media[k]) for k in ("music", "vertical", "horizontal") if k in media]
    assert len(first) >= 2
    got = [(p.communicate(timeout=150)[0].strip()[-4:], p.returncode) for p in first]
    assert got.count(("True", 0)) == len(first), [log.read_text(encoding="utf-8")[-1500:] for log in logs]
    again = run(media["vertical"])
    assert again.communicate(timeout=100)[0] and again.returncode == 0
    assert list((tmp_path / "numba").rglob("*.nbi"))
