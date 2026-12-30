"""Gerador MIDI interno e a prévia técnica em WAV, sem SONORA nem REAPER."""

from __future__ import annotations

import wave
from pathlib import Path

import numpy as np
import pytest

from omnivision import midi_preview, music_studio, ops, theory
from omnivision.bridges import composer
from omnivision.core import OmniError
from omnivision.midi_preview import PEAK, read_midi


@pytest.fixture(autouse=True)
def no_studio(monkeypatch):
    monkeypatch.setattr(music_studio, "available", lambda: False)


def _events(path: Path):
    """Leitor mínimo e independente do de produção: (tpq, pistas de (tick, status, dados))."""
    data = path.read_bytes()
    assert data[:4] == b"MThd" and int.from_bytes(data[8:10], "big") == 1
    count, tpq, pos, tracks = int.from_bytes(data[10:12], "big"), int.from_bytes(data[12:14], "big"), 14, []
    while pos < len(data):
        assert data[pos:pos + 4] == b"MTrk"
        size = int.from_bytes(data[pos + 4:pos + 8], "big")
        body, pos, i, tick, events = data[pos + 8:pos + 8 + size], pos + 8 + size, 0, 0, []
        while i < len(body):
            delta = 0
            while True:
                delta, i = delta << 7 | body[i] & 0x7F, i + 1
                if body[i - 1] < 0x80:
                    break
            tick += delta
            length = 3 + body[i + 2] if body[i] == 0xFF else 3
            events.append((tick, body[i], body[i + 1:i + length]))
            i += length
        assert events[-1][1] == 0xFF and events[-1][2][0] == 0x2F
        tracks.append(events)
    assert len(tracks) == count
    return tpq, tracks


@pytest.mark.parametrize("genre", list(composer.GENRES))
@pytest.mark.parametrize("bars", [4, 16])
def test_every_recipe_writes_sound_midi(genre, bars, tmp_path):
    for humanize in (True, False):
        song = composer.compose({"genre": genre, "bars": bars, "seed": 3, "humanize": humanize}, theory)
        path = tmp_path / "a.mid"
        written = theory.write_midi(song, path)
        first = path.read_bytes()
        theory.write_midi(composer.compose({"genre": genre, "bars": bars, "seed": 3, "humanize": humanize}, theory), path)
        assert path.read_bytes() == first
        tpq, tracks = _events(path)
        assert len(tracks) == len(song["tracks"]) + 1 and tracks[0][0][1] == 0xFF
        assert sum(s["bars"] for s in song["sections"]) == bars
        total = 0
        for (role, notes), events in zip(song["tracks"].items(), tracks[1:]):
            assert events[0][2][2:].decode() == role
            assert events[-1][0] == bars * 4 * tpq
            held, channels = set(), set()
            for _, status, data in events:
                if status == 0xFF:
                    continue
                channels.add(status & 0x0F)
                pitch, velocity = data
                assert pitch < 128 and velocity < 128
                if status & 0xF0 == 0x90:
                    assert velocity > 0 and pitch not in held
                    held.add(pitch)
                    total += 1
                else:
                    held.remove(pitch)
            assert not held and len(channels) == bool(notes)
            assert (channels == {9}) == (role == "bateria") or not notes
        assert total == written == sum(len(n) for n in song["tracks"].values())


def test_midi_is_reproducible_through_the_operations():
    a = ops.run("generate_midi", {"genre": "emo trap", "bars": 8, "seed": 5})
    b = ops.run("generate_midi", {"genre": "emo trap", "bars": 8, "seed": 5})
    c = ops.run("generate_midi", {"genre": "emo trap", "bars": 8, "seed": 6})
    assert a["midi"] != b["midi"] and a["engine"] == "omnivision"
    assert Path(a["midi"]).read_bytes() == Path(b["midi"]).read_bytes() != Path(c["midi"]).read_bytes()
    assert set(ops.run("list_genres", {})["with_recipe"]) == set(composer.GENRES)
    assert ops.run("genre_profile", {"genre": "emo trap"})["recipe"]["bpm"] == 142


def _wav(path: str):
    with wave.open(path) as f:
        assert f.getsampwidth() == 2
        return f.getframerate(), f.getnchannels(), np.frombuffer(f.readframes(f.getnframes()), "<i2").astype(float) / 32767


def test_emo_trap_preview_is_aligned_and_does_not_clip():
    midi = ops.run("generate_midi", {"genre": "emo trap", "bars": 8, "seed": 11})["midi"]
    out = ops.run("preview_midi", {"midi": midi, "stems": True})
    rate, channels, mix = _wav(out["audio"])
    assert (rate, channels) == (44100, 1) == (out["sample_rate"], out["channels"])
    assert out["preview"] and "não é produção" in out["notice"]
    assert abs(len(mix) / rate - 8 * 4 * 60 / 142) < 0.01
    assert 0.1 < np.abs(mix).max() <= PEAK + 1e-4
    windows = [np.abs(mix[i:i + rate // 2]).max() for i in range(0, len(mix) - rate // 2, rate // 2)]
    assert min(windows) > 0.005  # nenhum meio segundo mudo
    stems = [_wav(p) for p in out["stems"].values()]
    assert set(out["stems"]) == set(out["tracks"])
    assert all(r == rate and len(s) == len(mix) and np.abs(s).max() < 1 for r, _, s in stems)
    assert np.abs(sum(s for _, _, s in stems) - mix).max() < 1e-3
    again = ops.run("preview_midi", {"midi": midi})
    assert again["audio"] != out["audio"] and Path(again["audio"]).read_bytes() == Path(out["audio"]).read_bytes()


@pytest.mark.parametrize("genre", list(composer.GENRES))
def test_every_recipe_has_a_preview(genre):
    midi = ops.run("generate_midi", {"genre": genre, "bars": 4})["midi"]
    out = ops.run("preview_midi", {"midi": midi, "sample_rate": 22050})
    rate, _, mix = _wav(out["audio"])
    tracks, seconds = read_midi(Path(midi))
    assert rate == 22050 and abs(len(mix) / rate - seconds) < 0.001
    assert 0.1 < np.abs(mix).max() <= PEAK + 1e-4


@pytest.mark.parametrize("data", [b"", b"nada", b"MThd\0\0\0\x06\0\1\0\1\x01\xe0MTrk\0\0\0\x09\0\x90",
                                  b"MThd\0\0\0\x06\0\1\0\1\x01\xe0MTrk\0\0\0\x04\0\xff\x2f\0"])
def test_preview_refuses_bad_or_empty_midi(data, tmp_path):
    bad = tmp_path / "x.mid"
    bad.write_bytes(data)
    with pytest.raises(OmniError):
        ops.run("preview_midi", {"midi": str(bad)})


def test_preview_does_not_change_studio_operations():
    assert music_studio.NEEDS["preview_midi"] == () and "preview_midi" not in music_studio.STUDIO_OPS
    assert set(music_studio.STUDIO_OPS) >= {"create_music_project", "render_reaper", "mix_music", "master_music"}


def test_tracks_with_the_same_name_keep_their_own_entry(tmp_path):
    track = b"\x00\xff\x03\x04pads\x00\x90\x3c\x40\x83\x60\x80\x3c\x00\x00\xff\x2f\x00"
    chunk = b"MTrk" + len(track).to_bytes(4, "big") + track
    path = tmp_path / "duas.mid"
    path.write_bytes(b"MThd\x00\x00\x00\x06\x00\x01\x00\x02\x01\xe0" + chunk * 2)
    tracks, _ = midi_preview.read_midi(path)
    assert [name for name, _ in tracks] == ["pads", "pads 2"]
