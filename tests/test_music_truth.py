"""Análise musical contra o gabarito sintetizado de benchmarks/perception_music.py (conjunto dev)."""

import sys
from pathlib import Path

import pytest

pytest.importorskip("librosa")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "benchmarks"))

import perception_music as truth  # noqa: E402

from omnivision import music  # noqa: E402


@pytest.fixture(scope="module")
def material(tmp_path_factory):
    return truth.build(tmp_path_factory.mktemp("music_truth"), "dev")


@pytest.mark.parametrize("name", ["s70", "s92", "s120"])
def test_offbeat_hats_do_not_take_over_the_pulse(material, name):
    song = material["songs"][name]
    result = music.analyze_music(song["path"])
    assert result["tempo"]["bpm"] == pytest.approx(song["bpm"], rel=truth.TOL["bpm_rel"])
    assert result["key"]["key"] == song["key"]
    assert truth.chord_accuracy(result["chords"], song["chords"]) >= truth.TOL["chords"]


def test_half_time_reading_is_offered_as_alternative(material):
    song = material["songs"]["s140"]
    tempo = music.analyze_music(song["path"])["tempo"]
    assert any(v == pytest.approx(song["bpm"], rel=truth.TOL["bpm_rel"]) for v in [tempo["bpm"], *tempo["half_double"]])


def test_relative_keys_are_not_reported_with_high_confidence(material):
    case = material["ambiguous"]
    key = music.analyze_music(case["path"])["key"]
    assert {key["key"], key["alternative"]} == set(case["keys"])
    assert key["confidence"] <= truth.TOL["ambiguous_confidence"]


def test_melody_reaches_midi_with_pitch_and_timing(material):
    case = material["melody"]
    notes = truth.read_midi(music.melody_to_midi(case["path"])["midi"])
    assert truth.f_measure(notes, case["notes"], truth._note) >= truth.TOL["melody_f"]
