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


@pytest.mark.parametrize("name", ["s70", "s92", "s120", "s140"])
def test_offbeat_hats_do_not_take_over_the_pulse(material, name):
    song = material["songs"][name]
    result = music.analyze_music(song["path"])
    assert result["tempo"]["bpm"] == pytest.approx(song["bpm"], rel=truth.TOL["bpm_rel"])
    assert result["key"]["key"] == song["key"]
    assert truth.chord_accuracy(result["chords"], song["chords"]) >= truth.TOL["chords"]


@pytest.fixture(scope="module")
def grooves(tmp_path_factory):
    return {c["name"]: c for c in truth.build_tempo(tmp_path_factory.mktemp("tempo_truth"), "dev")}


# lentos verdadeiros (inclusive com baixo em colcheias) e rápidos que o rastreador lia pela metade
@pytest.mark.parametrize("name", ["back70", "bass870", "sync75", "hat1680", "ballad65", "boombap72",
                                  "back140", "back160", "bass8170", "four120"])
def test_tempo_octave(grooves, name):
    case = grooves[name]
    assert music.analyze_music(case["path"])["tempo"]["bpm"] == pytest.approx(case["bpm"], rel=truth.TOL["bpm_rel"])


def test_indistinguishable_octave_offers_the_other_reading(grooves):
    case = grooves["double78"]  # mesmo som que um rock a 156
    tempo = music.analyze_music(case["path"])["tempo"]
    assert any(v == pytest.approx(case["bpm"], rel=truth.TOL["bpm_rel"]) for v in [tempo["bpm"], tempo["alternative"]])
    assert tempo["octave_confidence"] <= 0.7


def test_relative_keys_are_not_reported_with_high_confidence(material):
    case = material["ambiguous"]
    key = music.analyze_music(case["path"])["key"]
    assert {key["key"], key["alternative"]} == set(case["keys"])
    assert key["confidence"] <= truth.TOL["ambiguous_confidence"]


def test_melody_reaches_midi_with_pitch_and_timing(material):
    case = material["melody"]
    notes = truth.read_midi(music.melody_to_midi(case["path"])["midi"])
    assert truth.f_measure(notes, case["notes"], truth._note) >= truth.TOL["melody_f"]
