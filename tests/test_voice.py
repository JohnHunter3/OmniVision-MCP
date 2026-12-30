"""Narração, limpeza, edição, mixagem e masterização com resultados medidos."""

import re
import unicodedata

import numpy as np
import pytest
import soundfile as sf

from omnivision import audio, transcribe, voice
from omnivision.core import OmniError
from omnivision.models import path_of

SR = 48000
needs_voice = pytest.mark.skipif(path_of("tts-supertonic") is None, reason="voz não instalada")


def words(text):
    plain = unicodedata.normalize("NFD", text.lower()).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9 ]", " ", plain).split()


@pytest.fixture(scope="module")
def spoken(isolated):
    return voice.narrate("Você paga aluguel há muitos anos. Comente a palavra simular e receba uma proposta hoje.", voice="M1")


@needs_voice
def test_narration_is_intelligible_and_timed(spoken):
    assert -17 < spoken["loudness"]["integrated_lufs"] < -15 and spoken["loudness"]["true_peak_dbtp"] <= -1
    heard = words(" ".join(s["text"] for s in transcribe.transcribe(spoken["path"], language="pt")["segments"]))
    want = words(" ".join(b["text"] for b in spoken["blocks"]))
    assert len(set(want) & set(heard)) / len(set(want)) > 0.8
    t = [w["start"] for w in spoken["words"]]
    assert t == sorted(t) and len(spoken["blocks"]) == 2 and spoken["words"][-1]["end"] <= spoken["duration_s"] + 0.1


@needs_voice
def test_narration_rejects_bad_parameters():
    for bad in ({"voice": "X"}, {"language": "xx"}, {"speed": 9}):
        with pytest.raises(OmniError):
            voice.narrate("oi", **bad)
    with pytest.raises(OmniError):
        voice.narrate("  ")
    with pytest.raises(OmniError):
        voice.narrate("oi", style="outro")


@needs_voice
def test_natural_style_picks_understood_takes_and_shortens_pauses(isolated):
    text = "Quer saber o preço? O curso custa R$ 129,90."
    plain = voice.narrate(text)
    natural = voice.narrate(text, style="natural")
    again = voice.narrate(text, style="natural")
    assert natural["path"] != plain["path"] and "take" not in plain["blocks"][0]
    assert [b["take"] for b in natural["blocks"]] == [b["take"] for b in again["blocks"]]
    assert all(0 <= b["take"] < 8 and b["asr_match"] > 0.8 for b in natural["blocks"])
    gap = lambda r: r["blocks"][1]["start"] - r["blocks"][0]["end"]
    assert gap(natural) < gap(plain)


def test_money_and_hours_are_spelled_out():
    s = voice._spoken("Só R$ 1.499,90 ou 50% às 18h30, até 9h. R$ 200,00", "pt")
    assert s == ("Só mil quatrocentos e noventa e nove reais e noventa centavos ou cinquenta por cento "
                 "às dezoito horas e trinta, até nove horas. duzentos reais")


@needs_voice
def test_clean_voice_raises_signal_to_noise(spoken, tmp_path_factory):
    y, sr = sf.read(spoken["path"])
    y = y if y.ndim == 1 else y[:, 0]
    y = np.concatenate([np.zeros(sr), y, np.zeros(sr)])
    hum = 0.02 * np.sin(2 * np.pi * 50 * np.arange(len(y)) / sr)
    noisy = tmp_path_factory.mktemp("ruido") / "fala.wav"
    sf.write(noisy, y * 0.5 + np.random.default_rng(0).normal(0, 0.012, len(y)) + hum, sr)
    before = noisy.read_bytes()
    r = voice.clean_voice(str(noisy))
    assert r["snr_after_db"] > r["snr_before_db"] + 6 and abs(r["loudness"]["integrated_lufs"] + 16) < 1
    assert noisy.read_bytes() == before
    heard, source = (set(words(" ".join(s["text"] for s in transcribe.transcribe(f, language="pt")["segments"]))) for f in (r["path"], spoken["path"]))
    assert len(heard & source) / len(source) > 0.9  # limpar não pode destruir a fala


def test_edit_audio_cuts_speeds_and_transposes(tmp_path_factory):
    f = tmp_path_factory.mktemp("edicao") / "tom.wav"
    t = np.arange(SR * 4) / SR
    sf.write(f, 0.3 * np.sin(2 * np.pi * 440 * t), SR)
    r = voice.edit_audio(str(f), keep=[[0, 1], [2, 3]], pitch=12, speed=2)
    y, sr = sf.read(r["path"])
    y = y[:, 0]
    peak = np.fft.rfftfreq(len(y), 1 / sr)[np.abs(np.fft.rfft(y)).argmax()]
    assert abs(r["duration_s"] - 1) < 0.05 and abs(peak - 880) < 8
    with pytest.raises(OmniError, match="Trecho inválido"):
        voice.edit_audio(str(f), keep=[[3, 9]])


@needs_voice
def test_mix_ducks_music_under_voice(spoken, media):
    r = voice.mix_audio([{"src": spoken["path"], "role": "voice", "at": 3}, {"src": media["music"], "role": "music", "gain_db": -6}],
                        duration=3 + spoken["duration_s"] + 3)
    assert r["ducking"] and abs(r["result"]["integrated_lufs"] + 14) < 1 and r["result"]["true_peak_db"] <= -1
    only = voice.mix_audio([{"src": media["music"], "role": "music", "gain_db": -6}], duration=3)
    assert not only["ducking"]


def test_master_reduces_excess_and_respects_peak(tmp_path_factory):
    f = tmp_path_factory.mktemp("master") / "abafado.wav"
    rng, n = np.random.default_rng(1), SR * 12
    spec = np.fft.rfft(rng.normal(size=n))
    hz = np.fft.rfftfreq(n, 1 / SR)
    spec *= np.where((hz > 200) & (hz < 500), 4, 1) / np.sqrt(np.maximum(hz, 20))
    y = np.fft.irfft(spec)
    sf.write(f, 0.2 * y / np.abs(y).max(), SR)
    r = voice.master_audio(str(f), target_lufs=-14)
    assert any(x.startswith("low_mid") and "-" in x for x in r["applied"])
    excess = [r[k]["low_mid"] - r[k]["mid"] for k in ("bands_before", "bands_after")]  # a fração do total satura quando a faixa domina
    assert excess[1] < excess[0] - 1
    assert abs(r["after"]["integrated_lufs"] + 14) < 1 and r["after"]["true_peak_dbtp"] <= -0.9
    assert audio.loudness(str(f))["integrated_lufs"] < -20  # o original continua como estava


@pytest.mark.parametrize("text,spoken", [
    ("337", "trezentos e trinta e sete"), ("100 e 101", "cem e cento e um"), ("R$ 1,00", "um real"), ("R$ 0,50", "cinquenta centavos"),
    ("R$ 1.299,90", "mil duzentos e noventa e nove reais e noventa centavos"), ("1050 e 1200", "mil e cinquenta e mil e duzentos"),
    ("2.000.000", "dois milhões"), ("às 2h e 1:05", "às duas horas e uma hora e cinco"), ("3,5 km", "três vírgula cinco km"),
    ("ligue 0800", "ligue zero oito zero zero"), ("MP3 em 1280x720 no 1º dia", "MP3 em 1280x720 no 1º dia"), ("dia 25.", "dia vinte e cinco."),
])
def test_numbers_are_written_out_before_synthesis(text, spoken):
    assert voice._spoken(text, "pt") == spoken
