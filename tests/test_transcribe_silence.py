"""Silêncio longo nas pontas não chega ao Whisper: ele decidia o idioma no silêncio e inventava frases."""

import json
from pathlib import Path

import pytest

from omnivision import audio, transcribe


@pytest.mark.parametrize("segments,start,end,expected", [
    ([{"start": 11.8, "end": 14.2}], 0.0, None, (11.3, 14.7)),
    ([{"start": 1.0, "end": 9.0}], 0.0, None, (0.0, 9.5)),          # pouco silêncio no começo: nada muda
    ([{"start": 11.8, "end": 14.2}], 10.0, 30.0, (10.0, 14.7)),
    ([{"start": 40.0, "end": 41.0}], 0.0, 20.0, (0.0, 20.0)),        # fala fora do trecho pedido
    ([], 0.0, None, (0.0, None)),
])
def test_span(segments, start, end, expected):
    got = transcribe._speech_span(segments, start, end)
    assert got[0] == pytest.approx(expected[0]) and (got[1] == expected[1] or got[1] == pytest.approx(expected[1]))


def test_times_are_reported_on_the_original_clock(isolated, tmp_path, monkeypatch):
    src = tmp_path / "fala.wav"
    src.write_bytes(b"RIFF-fala")
    commands = []

    class Done:
        returncode, stderr = 0, b""

    def fake_run(cmd, **_):
        commands.append(cmd)
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"wav")
        if "-of" in cmd and "-ojf" in cmd:
            Path(cmd[cmd.index("-of") + 1] + ".json").write_text(json.dumps({"result": {"language": "pt"}, "transcription": [
                {"text": " olá", "offsets": {"from": 500, "to": 1500}, "tokens": [{"text": " olá", "p": 0.9, "offsets": {"from": 500, "to": 1500}}]}]}), encoding="utf-8")
        return Done()

    monkeypatch.setattr(transcribe, "run", fake_run)
    monkeypatch.setattr(transcribe, "tool", lambda name: name)
    monkeypatch.setattr(transcribe, "gpu_usable", lambda: False)
    monkeypatch.setattr(transcribe, "path_of", lambda name: Path("/x"))
    monkeypatch.setattr(transcribe, "find_whisper_model", lambda: Path("modelo.bin"))
    monkeypatch.setattr(transcribe, "get_metadata", lambda _: {"audio_tracks": [{}]})
    monkeypatch.setattr(audio, "detect_speech", lambda _: {"segments": [{"start": 11.8, "end": 14.2}]})
    result = transcribe.transcribe(str(src), "pt")
    ffmpeg = commands[0]
    assert ffmpeg[ffmpeg.index("-ss") + 1] == "11.300" and ffmpeg[ffmpeg.index("-t") + 1] == "3.400"
    assert (result["segments"][0]["start"], result["segments"][0]["words"][0]["start"]) == (11.8, 11.8)
