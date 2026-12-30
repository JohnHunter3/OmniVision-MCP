"""P6.4: defeitos achados pelos casos de benchmarks/product_cases.py."""

import importlib.util
import subprocess
from pathlib import Path

import pytest

from omnivision import models, quality, transcribe


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", *map(str, args)], check=True)


def test_compare_versions_locates_differences_with_frames(tmp_path):
    a, b, same = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "same.mp4"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4", "-c:v", "libx264", "-crf", "18", "-pix_fmt", "yuv420p", a)
    _ffmpeg("-i", a, "-vf", "drawbox=c=black:t=fill:enable='between(t,2,2.999)'", "-c:v", "libx264", "-crf", "18", b)
    _ffmpeg("-i", a, "-c:v", "libx264", "-crf", "26", same)

    found = quality.compare_versions(str(a), str(b))["differences"]
    assert len(found) == 1
    assert abs(found[0]["start"] - 2) <= 0.2 and abs(found[0]["end"] - 3) <= 0.2
    assert Path(found[0]["frame_a"]).is_file() and Path(found[0]["frame_b"]).is_file()
    assert Path(found[0]["frame_a"]).read_bytes() != Path(found[0]["frame_b"]).read_bytes()
    assert quality.compare_versions(str(a), str(same))["differences"] == []


def test_dialogue_marks_overlapping_voices_and_trims_silence(tmp_path, monkeypatch):
    audio = tmp_path / "conversa.wav"
    # som de 1 a 2,8 s e de 4 a 6 s; o resto é silêncio
    _ffmpeg("-f", "lavfi", "-i", "sine=f=300:r=16000:d=8", "-af",
            "volume=0:enable='not(between(t,1,2.8)+between(t,4,6))'", audio)
    line = lambda a, b: {"start": a, "end": b, "text": "fala", "uncertain": False}
    monkeypatch.setattr(transcribe, "transcribe", lambda *a, **k: {"language": "pt", "segments": [line(0, 3), line(3, 8)]})
    voice = lambda a, b, n: {"start": a, "end": b, "speaker": f"Falante {n}"}
    monkeypatch.setattr(transcribe, "detect_speakers",
                        lambda *a, **k: {"segments": [voice(1, 2.8, 1), voice(4, 6, 2), voice(5, 6, 1)]})

    first, second = transcribe.extract_dialogue(str(audio))["lines"]
    assert abs(first["start"] - 1) <= 0.1 and abs(second["start"] - 4) <= 0.1 and abs(second["end"] - 6) <= 0.1
    assert not first["overlap"] and not first["uncertain"]
    assert second["overlap"] and second["uncertain"]


def test_cases_without_speech_pass_end_to_end(tmp_path, isolated):
    """Carrossel e troca de uma legenda, pelos mesmos critérios do benchmark."""
    if not models.path_of("ocr-latin"):
        pytest.skip("modelo de OCR não instalado")
    spec = importlib.util.spec_from_file_location("product_cases", Path(__file__).parent.parent / "benchmarks/product_cases.py")
    cases = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cases)
    results = cases.run(tmp_path, [6, 7])
    assert all(r["passed"] for r in results.values()), results
